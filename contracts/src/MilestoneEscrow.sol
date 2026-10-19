// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "./interfaces/IArbitrator.sol";
import "@openzeppelin/contracts/utils/ReentrancyGuard.sol";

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
    }

    struct ContractAgreement {
        address payable client;
        address payable contractor;
        IArbitrator arbitrator;
        bytes arbitratorExtraData;
        uint256 milestoneCount;
        mapping(uint256 => Milestone) milestones;
    }

    mapping(uint256 => uint256) public disputeIdToAgreementId;
    mapping(uint256 => uint256) public disputeIdToMilestoneId;
    mapping(uint256 => ContractAgreement) public agreements;
    uint256 public agreementCount;

    event AgreementCreated(
        uint256 indexed agreementId,
        address indexed client,
        address indexed contractor,
        address arbitrator
    );
    event MilestoneFunded(uint256 indexed agreementId, uint256 indexed milestoneId, uint256 amount, uint256 deadline);
    // Spec §Smart Contract Component Specifications — consumed by backend/app/indexer/worker.py
    event MilestoneSubmitted(uint256 indexed agreementId, uint256 indexed milestoneId, bytes32 ipfsHash);
    event MilestoneApproved(uint256 indexed agreementId, uint256 indexed milestoneId, uint256 amount);
    event MilestoneRefunded(uint256 indexed agreementId, uint256 indexed milestoneId, uint256 amount);
    event DisputeRaised(uint256 indexed agreementId, uint256 indexed milestoneId, uint256 disputeId);
    event RulingExecuted(uint256 indexed agreementId, uint256 indexed milestoneId, uint256 ruling);

    function createAgreement(
        address payable _contractor,
        address _arbitrator,
        bytes memory _extraData
    ) external returns (uint256) {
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

    function fundMilestone(uint256 _agreementId, uint256 _milestoneId, uint256 _deadline) external payable {
        ContractAgreement storage ag = agreements[_agreementId];

        require(msg.sender == ag.client, "Only client can deposit");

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

    function submitMilestone(uint256 _agreementId, uint256 _milestoneId, bytes32 _ipfsHash) external {
        ContractAgreement storage ag = agreements[_agreementId];

        require(msg.sender == ag.contractor, "Only contractor can submit");

        Milestone storage m = ag.milestones[_milestoneId];
        require(m.state == MilestoneState.Deposited, "Milestone not in Deposited state");
        require(_ipfsHash != bytes32(0), "Empty IPFS hash");

        m.submissionIpfsHash = _ipfsHash;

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

    function refundMilestone(uint256 _agreementId, uint256 _milestoneId) external nonReentrant {
        ContractAgreement storage ag = agreements[_agreementId];
        Milestone storage m = ag.milestones[_milestoneId];

        bool isClientTimeout = (msg.sender == ag.client && block.timestamp > m.deadline);
        bool isContractorCancellation = (msg.sender == ag.contractor);

        require(isClientTimeout || isContractorCancellation, "Unauthorized refund attempt");
        require(m.state == MilestoneState.Deposited || m.state == MilestoneState.Submitted, "Invalid state for refund");

        m.state = MilestoneState.Refunded;
        uint256 refundAmount = m.amount;

        emit MilestoneRefunded(_agreementId, _milestoneId, refundAmount);

        (bool success, ) = ag.client.call{value: refundAmount}("");
        require(success, "ETH refund to client failed");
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

    function raiseDispute(uint256 _agreementId, uint256 _milestoneId) external nonReentrant payable {
        ContractAgreement storage ag = agreements[_agreementId];
        require(msg.sender == ag.client, "Only client can raise dispute");

        Milestone storage m = ag.milestones[_milestoneId];
        require(m.state == MilestoneState.Submitted, "Milestone not submitted");

        uint256 fee = ag.arbitrator.arbitrationCost(ag.arbitratorExtraData);
        require(msg.value == fee, "Deposit must equal arbitration cost");

        m.state = MilestoneState.Disputed;
        uint256 disputeId = ag.arbitrator.createDispute{value: fee}(3, ag.arbitratorExtraData);
        m.disputeId = disputeId;
        disputeIdToAgreementId[disputeId] = _agreementId;
        disputeIdToMilestoneId[disputeId] = _milestoneId;

        emit DisputeRaised(_agreementId, _milestoneId, disputeId);
    }

    function rule(uint256 _disputeID, uint256 _ruling) external nonReentrant override {
        uint256 agId = disputeIdToAgreementId[_disputeID];
        uint256 mId = disputeIdToMilestoneId[_disputeID];
        ContractAgreement storage ag = agreements[agId];
        Milestone storage m = ag.milestones[mId];

        require(agId != 0, "Invalid contract agreement");
        require(msg.sender == address(ag.arbitrator), "Only arbitrator can rule");
        require(m.state == MilestoneState.Disputed, "Milestone not disputed");
        require(_ruling >= 1 && _ruling <= 3, "Ruling does not fall into the three valid choices");

        m.state = MilestoneState.Resolved;

        uint256 payoutAmount = m.amount;
        if (_ruling == 1) { // client wins
            (bool success, ) = ag.client.call{value: payoutAmount}("");
            require(success, "ETH payout to client failed");
        }
        else if (_ruling == 2) { // contractor wins
            (bool success, ) = ag.contractor.call{value: payoutAmount}("");
            require(success, "ETH payout to contractor failed");
        }
        else if (_ruling == 3) { // payout is split
            (bool success, ) = ag.client.call{value: payoutAmount/2}("");
            require(success, "ETH payout to client failed");
            (success, ) = ag.contractor.call{value: payoutAmount - payoutAmount/2}("");
            require(success, "ETH payout to contractor failed");
        }

        emit RulingExecuted(agId, mId, _ruling);
    }
}
