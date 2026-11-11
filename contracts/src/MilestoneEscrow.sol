// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "./interfaces/IArbitrator.sol";
import "@openzeppelin/contracts/utils/ReentrancyGuard.sol";

/// @title MilestoneEscrow
/// @notice Holds a client's ETH per milestone and releases it to the contractor on approval, back to the client on
///         refund, or as an ERC-792 arbitrator rules. One agreement groups any number of milestones, each funded
///         separately, so later milestones can be added to an agreement that is already running.
///
///         Lifecycle of a milestone:
///           Initialized -> Deposited (client funds) -> Submitted (contractor delivers, may re-deliver)
///             -> Approved (client approves, or the review period lapses)
///             -> Disputed (either party) -> Resolved (arbitrator rules)
///             -> Refunded (contractor cancels, or the deadline passes with nothing delivered)
contract MilestoneEscrow is IArbitrable, ReentrancyGuard {
    enum MilestoneState {
        Initialized,
        Deposited,
        Submitted,
        Approved,
        Disputed,
        Resolved,
        Refunded
    }

    struct Milestone {
        uint256 amount;
        uint256 deadline;
        MilestoneState state;
        bytes32 submissionIpfsHash;
        uint256 disputeId;
        uint256 submittedAt;
    }

    struct ContractAgreement {
        address payable client;
        address payable contractor;
        IArbitrator arbitrator;
        bytes arbitratorExtraData;
        uint256 milestoneCount;
        mapping(uint256 => Milestone) milestones;
    }

    struct DisputeRef {
        uint256 agreementId;
        uint256 milestoneId;
    }

    /// Milestone ids are 1..MAX_MILESTONES, which bounds the loop in executeDefaultSettlement.
    uint256 public constant MAX_MILESTONES = 100;
    /// Rulings: 1 = refund the client, 2 = pay the contractor, 3 = split evenly.
    uint256 public constant RULING_OPTIONS = 3;
    /// How long the client has to approve or dispute a delivery before it is released automatically.
    uint256 public immutable reviewPeriod;

    mapping(uint256 => ContractAgreement) public agreements;
    uint256 public agreementCount;
    /// Disputes are numbered by each arbitrator, so they are keyed by (arbitrator, disputeId).
    mapping(address => mapping(uint256 => DisputeRef)) private _disputes;
    /// ETH that could not be pushed to a party during a ruling or default settlement (pull payment fallback).
    mapping(address => uint256) public pendingWithdrawals;

    event AgreementCreated(
        uint256 indexed agreementId,
        address indexed client,
        address indexed contractor,
        address arbitrator
    );
    /// Links an agreement to an off-chain record (the marketplace order). Emitted by openOrder.
    event AgreementReference(uint256 indexed agreementId, bytes32 indexed orderRef);
    event MilestoneFunded(uint256 indexed agreementId, uint256 indexed milestoneId, uint256 amount, uint256 deadline);
    event MilestoneDeadlineExtended(uint256 indexed agreementId, uint256 indexed milestoneId, uint256 deadline);
    // Spec §Smart Contract Component Specifications — consumed by backend/app/indexer/worker.py
    event MilestoneSubmitted(uint256 indexed agreementId, uint256 indexed milestoneId, bytes32 ipfsHash);
    event MilestoneApproved(uint256 indexed agreementId, uint256 indexed milestoneId, uint256 amount);
    event MilestoneRefunded(uint256 indexed agreementId, uint256 indexed milestoneId, uint256 amount);
    event DisputeRaised(uint256 indexed agreementId, uint256 indexed milestoneId, uint256 disputeId);
    event RulingExecuted(uint256 indexed agreementId, uint256 indexed milestoneId, uint256 ruling);
    event PaymentDeferred(address indexed to, uint256 amount);

    // ERC-792 / ERC-1497 standard events
    event Ruling(IArbitrator indexed _arbitrator, uint256 indexed _disputeID, uint256 _ruling);
    event MetaEvidence(uint256 indexed _metaEvidenceID, string _evidence);
    event Evidence(
        IArbitrator indexed _arbitrator,
        uint256 indexed _evidenceGroupID,
        address indexed _party,
        string _evidence
    );
    event Dispute(
        IArbitrator indexed _arbitrator,
        uint256 indexed _disputeID,
        uint256 _metaEvidenceID,
        uint256 _evidenceGroupID
    );

    constructor(uint256 _reviewPeriod) {
        require(_reviewPeriod > 0, "Review period must be positive");
        reviewPeriod = _reviewPeriod;
    }

    // ------------------------------------------------------------------------
    // Agreements and funding
    // ------------------------------------------------------------------------

    function createAgreement(
        address payable _contractor,
        address _arbitrator,
        bytes memory _extraData
    ) public returns (uint256) {
        require(_contractor != address(0), "Invalid contractor");
        require(_contractor != msg.sender, "Client cannot be contractor");

        agreementCount++;
        ContractAgreement storage ag = agreements[agreementCount];
        ag.client = payable(msg.sender);
        ag.contractor = _contractor;
        ag.arbitrator = IArbitrator(_arbitrator);
        ag.arbitratorExtraData = _extraData;

        emit AgreementCreated(agreementCount, msg.sender, _contractor, _arbitrator);
        return agreementCount;
    }

    /// @notice One transaction to start an order: creates the agreement, records the off-chain order reference and
    ///         the ERC-1497 meta-evidence URI, and funds milestone 1 with msg.value.
    function openOrder(
        address payable _contractor,
        address _arbitrator,
        bytes calldata _extraData,
        bytes32 _orderRef,
        string calldata _metaEvidence,
        uint256 _deadline
    ) external payable returns (uint256 agreementId) {
        agreementId = createAgreement(_contractor, _arbitrator, _extraData);
        emit AgreementReference(agreementId, _orderRef);
        if (bytes(_metaEvidence).length > 0) emit MetaEvidence(agreementId, _metaEvidence);
        _fund(agreementId, 1, _deadline);
    }

    function fundMilestone(uint256 _agreementId, uint256 _milestoneId, uint256 _deadline) external payable {
        _fund(_agreementId, _milestoneId, _deadline);
    }

    function _fund(uint256 _agreementId, uint256 _milestoneId, uint256 _deadline) internal {
        ContractAgreement storage ag = agreements[_agreementId];

        require(msg.sender == ag.client, "Only client can deposit");
        require(_milestoneId >= 1 && _milestoneId <= MAX_MILESTONES, "Invalid milestone id");

        Milestone storage m = ag.milestones[_milestoneId];

        require(m.state == MilestoneState.Initialized, "Milestone already active");
        require(msg.value > 0, "Deposit must be greater than 0");
        require(_deadline > block.timestamp, "Deadline must be in the future");

        m.amount = msg.value;
        m.deadline = _deadline;

        m.state = MilestoneState.Deposited;
        if (_milestoneId > ag.milestoneCount) {
            ag.milestoneCount = _milestoneId;
        }

        emit MilestoneFunded(_agreementId, _milestoneId, msg.value, _deadline);
    }

    /// @notice The client may give the contractor more time before the work is delivered.
    function extendDeadline(uint256 _agreementId, uint256 _milestoneId, uint256 _newDeadline) external {
        ContractAgreement storage ag = agreements[_agreementId];
        require(msg.sender == ag.client, "Only client can extend the deadline");

        Milestone storage m = ag.milestones[_milestoneId];
        require(m.state == MilestoneState.Deposited, "Milestone not in Deposited state");
        require(_newDeadline > m.deadline && _newDeadline > block.timestamp, "Deadline can only move later");

        m.deadline = _newDeadline;
        emit MilestoneDeadlineExtended(_agreementId, _milestoneId, _newDeadline);
    }

    // ------------------------------------------------------------------------
    // Delivery, approval, refunds
    // ------------------------------------------------------------------------

    /// @notice Record a delivery. Calling it again before approval replaces the delivery (a revision) and restarts
    ///         the client's review period.
    function submitMilestone(uint256 _agreementId, uint256 _milestoneId, bytes32 _ipfsHash) external {
        ContractAgreement storage ag = agreements[_agreementId];

        require(msg.sender == ag.contractor, "Only contractor can submit");

        Milestone storage m = ag.milestones[_milestoneId];
        require(
            m.state == MilestoneState.Deposited || m.state == MilestoneState.Submitted,
            "Milestone not in Deposited state"
        );
        require(_ipfsHash != bytes32(0), "Empty IPFS hash");

        m.submissionIpfsHash = _ipfsHash;
        m.submittedAt = block.timestamp;
        m.state = MilestoneState.Submitted;

        emit MilestoneSubmitted(_agreementId, _milestoneId, _ipfsHash);
    }

    function approveMilestone(uint256 _agreementId, uint256 _milestoneId) external nonReentrant {
        ContractAgreement storage ag = agreements[_agreementId];
        require(msg.sender == ag.client, "Only client can approve");

        Milestone storage m = ag.milestones[_milestoneId];
        require(m.state == MilestoneState.Submitted, "Milestone not submitted yet");

        m.state = MilestoneState.Approved;
        uint256 payoutAmount = m.amount;

        emit MilestoneApproved(_agreementId, _milestoneId, payoutAmount);

        (bool success, ) = ag.contractor.call{value: payoutAmount}("");
        require(success, "ETH payout to contractor failed");
    }

    /// @notice Refund the client. The contractor may cancel at any time before approval; the client may reclaim the
    ///         deposit only when the deadline passed and nothing was delivered.
    function refundMilestone(uint256 _agreementId, uint256 _milestoneId) external nonReentrant {
        ContractAgreement storage ag = agreements[_agreementId];
        Milestone storage m = ag.milestones[_milestoneId];

        bool isClientTimeout = (msg.sender == ag.client &&
            m.state == MilestoneState.Deposited &&
            block.timestamp > m.deadline);
        bool isContractorCancellation = (msg.sender == ag.contractor);

        require(isClientTimeout || isContractorCancellation, "Unauthorized refund attempt");
        require(m.state == MilestoneState.Deposited || m.state == MilestoneState.Submitted, "Invalid state for refund");

        m.state = MilestoneState.Refunded;
        uint256 refundAmount = m.amount;

        emit MilestoneRefunded(_agreementId, _milestoneId, refundAmount);

        (bool success, ) = ag.client.call{value: refundAmount}("");
        require(success, "ETH refund to client failed");
    }

    // ------------------------------------------------------------------------
    // Default settlement (permissionless; called by the keepers)
    // ------------------------------------------------------------------------

    /// @notice When default settlement becomes possible for a milestone: its deadline while nothing is delivered,
    ///         or the end of the review period after a delivery. 0 when it cannot be settled by default.
    function settlementTime(uint256 _agreementId, uint256 _milestoneId) public view returns (uint256) {
        Milestone storage m = agreements[_agreementId].milestones[_milestoneId];
        if (m.state == MilestoneState.Deposited) return m.deadline;
        if (m.state == MilestoneState.Submitted) return m.submittedAt + reviewPeriod;
        return 0;
    }

    /// @notice Settles every milestone of the agreement whose time has run out: an undelivered milestone past its
    ///         deadline is refunded to the client; a delivery the client neither approved nor disputed within the
    ///         review period is released to the contractor. Reverts when nothing is due.
    function executeDefaultSettlement(uint256 _agreementId) external nonReentrant {
        ContractAgreement storage ag = agreements[_agreementId];
        require(ag.client != address(0), "Unknown agreement");

        uint256 settled;
        for (uint256 id = 1; id <= ag.milestoneCount; id++) {
            uint256 due = settlementTime(_agreementId, id);
            if (due == 0 || block.timestamp <= due) continue;

            Milestone storage m = ag.milestones[id];
            uint256 amount = m.amount;
            if (m.state == MilestoneState.Deposited) {
                m.state = MilestoneState.Refunded;
                emit MilestoneRefunded(_agreementId, id, amount);
                _pay(ag.client, amount);
            } else {
                m.state = MilestoneState.Approved;
                emit MilestoneApproved(_agreementId, id, amount);
                _pay(ag.contractor, amount);
            }
            settled++;
        }
        require(settled > 0, "Nothing to settle");
    }

    // ------------------------------------------------------------------------
    // Disputes (ERC-792 arbitrable, ERC-1497 evidence)
    // ------------------------------------------------------------------------

    /// @notice Either party may dispute a delivered milestone by paying the arbitrator's fee.
    function raiseDispute(uint256 _agreementId, uint256 _milestoneId) external payable nonReentrant {
        ContractAgreement storage ag = agreements[_agreementId];
        require(msg.sender == ag.client || msg.sender == ag.contractor, "Only a party can raise a dispute");

        Milestone storage m = ag.milestones[_milestoneId];
        require(m.state == MilestoneState.Submitted, "Milestone not submitted");

        uint256 fee = ag.arbitrator.arbitrationCost(ag.arbitratorExtraData);
        require(msg.value == fee, "Deposit must equal arbitration cost");

        m.state = MilestoneState.Disputed;
        uint256 disputeId = ag.arbitrator.createDispute{value: fee}(RULING_OPTIONS, ag.arbitratorExtraData);
        m.disputeId = disputeId;
        _disputes[address(ag.arbitrator)][disputeId] = DisputeRef(_agreementId, _milestoneId);

        emit DisputeRaised(_agreementId, _milestoneId, disputeId);
        emit Dispute(ag.arbitrator, disputeId, _agreementId, evidenceGroupId(_agreementId, _milestoneId));
    }

    /// @notice Anchor a piece of evidence (the URI of an ERC-1497 evidence JSON) for a disputed milestone.
    function submitEvidence(uint256 _agreementId, uint256 _milestoneId, string calldata _evidence) external {
        ContractAgreement storage ag = agreements[_agreementId];
        require(msg.sender == ag.client || msg.sender == ag.contractor, "Only a party can submit evidence");
        require(ag.milestones[_milestoneId].state == MilestoneState.Disputed, "Milestone not disputed");
        require(bytes(_evidence).length > 0, "Empty evidence");

        emit Evidence(ag.arbitrator, evidenceGroupId(_agreementId, _milestoneId), msg.sender, _evidence);
    }

    function rule(uint256 _disputeID, uint256 _ruling) external override nonReentrant {
        DisputeRef memory ref = _disputes[msg.sender][_disputeID];
        require(ref.agreementId != 0, "Unknown dispute for this arbitrator");

        ContractAgreement storage ag = agreements[ref.agreementId];
        Milestone storage m = ag.milestones[ref.milestoneId];
        require(m.state == MilestoneState.Disputed, "Milestone not disputed");
        require(_ruling >= 1 && _ruling <= RULING_OPTIONS, "Ruling does not fall into the three valid choices");

        m.state = MilestoneState.Resolved;

        uint256 payoutAmount = m.amount;
        if (_ruling == 1) {
            // client wins
            _pay(ag.client, payoutAmount);
        } else if (_ruling == 2) {
            // contractor wins
            _pay(ag.contractor, payoutAmount);
        } else {
            // payout is split
            _pay(ag.client, payoutAmount / 2);
            _pay(ag.contractor, payoutAmount - payoutAmount / 2);
        }

        emit RulingExecuted(ref.agreementId, ref.milestoneId, _ruling);
        emit Ruling(IArbitrator(msg.sender), _disputeID, _ruling);
    }

    /// @notice Collect ETH that could not be delivered during a ruling or default settlement.
    function withdrawPending() external nonReentrant {
        uint256 amount = pendingWithdrawals[msg.sender];
        require(amount > 0, "Nothing to withdraw");
        pendingWithdrawals[msg.sender] = 0;

        (bool success, ) = payable(msg.sender).call{value: amount}("");
        require(success, "ETH withdrawal failed");
    }

    /// A ruling or a keeper-triggered settlement must never be blockable by a recipient that rejects ETH.
    function _pay(address payable _to, uint256 _amount) internal {
        if (_amount == 0) return;
        (bool success, ) = _to.call{value: _amount}("");
        if (!success) {
            pendingWithdrawals[_to] += _amount;
            emit PaymentDeferred(_to, _amount);
        }
    }

    // ------------------------------------------------------------------------
    // Views
    // ------------------------------------------------------------------------

    function evidenceGroupId(uint256 _agreementId, uint256 _milestoneId) public pure returns (uint256) {
        return (_agreementId << 128) | _milestoneId;
    }

    function disputeOf(address _arbitrator, uint256 _disputeID)
        external
        view
        returns (uint256 agreementId, uint256 milestoneId)
    {
        DisputeRef storage ref = _disputes[_arbitrator][_disputeID];
        return (ref.agreementId, ref.milestoneId);
    }

    /// @notice Read a milestone (the public `agreements` getter cannot return the nested mapping).
    function getMilestone(uint256 _agreementId, uint256 _milestoneId)
        external
        view
        returns (
            uint256 amount,
            uint256 deadline,
            MilestoneState state,
            bytes32 submissionIpfsHash,
            uint256 disputeId
        )
    {
        Milestone storage m = agreements[_agreementId].milestones[_milestoneId];
        return (m.amount, m.deadline, m.state, m.submissionIpfsHash, m.disputeId);
    }

    function getMilestoneTiming(uint256 _agreementId, uint256 _milestoneId)
        external
        view
        returns (uint256 deadline, uint256 submittedAt, uint256 settleAt)
    {
        Milestone storage m = agreements[_agreementId].milestones[_milestoneId];
        return (m.deadline, m.submittedAt, settlementTime(_agreementId, _milestoneId));
    }
}
