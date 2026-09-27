// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "./interfaces/IArbitrator.sol";

contract MilestoneEscrow is IArbitrable {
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

    event DisputeRaised(uint256 indexed agreementId, uint256 indexed milestoneId, uint256 disputeId);
    event RulingExecuted(uint256 indexed agreementId, uint256 indexed milestoneId, uint256 ruling);

    function createAgreement(
        address payable _contractor,
        address _arbitrator,
        bytes memory _extraData
    ) external returns (uint256) {
        agreementCount++;
        ContractAgreement storage ag = agreements[agreementCount];
        ag.client = payable(msg.sender);
        ag.contractor = _contractor;
        ag.arbitrator = IArbitrator(_arbitrator);
        ag.arbitratorExtraData = _extraData;
        return agreementCount;
    }

    function depositMilestone(uint256 _agreementId, uint256 _milestoneId, uint256 _deadline) external payable {
        ContractAgreement storage ag = agreements[_agreementId];
        
        require(msg.sender == ag.client, "Only client can deposit");

        Milestone storage m = ag.milestones[_milestoneId];

        require(m.state == MilestoneState.Initialized, "Milestone already active");
        require(msg.value > 0, "Deposit must be greater than 0");

        m.amount = msg.value;
        m.deadline = _deadline;

        m.state = MilestoneState.Deposited;
    }

    function submitMilestone(uint256 _agreementId, uint256 _milestoneId, bytes32 _ipfsHash) external {
        ContractAgreement storage ag = agreements[_agreementId];

        require(msg.sender == ag.contractor, "Only contractor can submit");

        Milestone storage m = ag.milestones[_milestoneId];
        require(m.state == MilestoneState.Deposited, "Milestone not in Deposited state");

        m.submissionIpfsHash = _ipfsHash; 

        m.state = MilestoneState.Submitted;
    }

    function approveMilestone(uint256 _agreementId, uint256 _milestoneId) external {
        ContractAgreement storage ag = agreements[_agreementId];
        require(msg.sender == ag.client, "Only client can approve");

        Milestone storage m = ag.milestones[_milestoneId];
        require(m.state == MilestoneState.Submitted, "Milestone not submitted yet");

        m.state = MilestoneState.Approved;
        uint256 payoutAmount = m.amount;

        (bool success, ) = ag.contractor.call{value: payoutAmount}("");
        require(success, "ETH payout to contractor failed");
    }

    function refundMilestone(uint256 _agreementId, uint256 _milestoneId) external {
        ContractAgreement storage ag = agreements[_agreementId];
        Milestone storage m = ag.milestones[_milestoneId];

        bool isClientTimeout = (msg.sender == ag.client && block.timestamp > m.deadline);
        bool isContractorCancellation = (msg.sender == ag.contractor);

        require(isClientTimeout || isContractorCancellation, "Unauthorized refund attempt");
        require(m.state == MilestoneState.Deposited || m.state == MilestoneState.Submitted, "Invalid state for refund");

        m.state = MilestoneState.Refunded;
        uint256 refundAmount = m.amount;

        (bool success, ) = ag.client.call{value: refundAmount}("");
        require(success, "ETH refund to client failed");
    }

    function rule(uint256 _disputeID, uint256 _ruling) external override {
        uint256 agId = disputeIdToAgreementId[_disputeID];
        uint256 mId = disputeIdToMilestoneId[_disputeID];
        ContractAgreement storage ag = agreements[agId];
        Milestone storage m = ag.milestones[mId];

        require(msg.sender == address(ag.arbitrator), "Only arbitrator can rule");
        require(m.state == MilestoneState.Disputed, "Milestone not disputed");

        m.state = MilestoneState.Resolved;
        emit RulingExecuted(agId, mId, _ruling);
    }
}