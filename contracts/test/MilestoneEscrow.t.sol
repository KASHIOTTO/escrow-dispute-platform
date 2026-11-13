// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "forge-std/Test.sol";
import "../src/MilestoneEscrow.sol";
import "@openzeppelin/contracts/utils/ReentrancyGuard.sol";

contract MockArbitrator is IArbitrator {
    uint256 public disputeCount = 0;
    uint256 randNonce = 0;
    IArbitrable escrow;
    mapping(uint256 => IArbitrator.DisputeStatus) public disputeIdToDisputeStatus;

    constructor(MilestoneEscrow _escrow) {escrow = _escrow;}

    function createDispute(uint256 _choices, bytes calldata _extraData) external override payable returns (uint256) {
        disputeCount++;
        disputeIdToDisputeStatus[disputeCount] = IArbitrator.DisputeStatus.Waiting;
        return disputeCount;
    }

    function arbitrationCost(bytes calldata _extraData) external override view returns (uint256) {return 1;}
    function appeal(uint256 _disputeID, bytes calldata _extraData) external override payable {}

    // pass a value in the range [1, 3] for _ruling
    function decideRuling(uint256 _disputeID, uint256 _ruling) external {
        disputeIdToDisputeStatus[_disputeID] = IArbitrator.DisputeStatus.Resolved;
        escrow.rule(_disputeID, _ruling);
    }
    // use random number to decide ruling
    function decideRuling(uint256 _disputeID) external {
        randNonce++;
        uint256 ruling = 1 + (uint256(keccak256(abi.encodePacked(block.timestamp,msg.sender,randNonce))) % 3);

        disputeIdToDisputeStatus[_disputeID] = IArbitrator.DisputeStatus.Resolved;
        escrow.rule(_disputeID, ruling);
    }
}

// Contract for trying to call back into the escrow while it is being paid, reentrant test
contract ReentrantContractor {
    MilestoneEscrow public immutable escrow;
    uint256 public agId;
    uint256 public mId;
    uint256 public reentryAttempts;
    bytes public reentryError;

    constructor(MilestoneEscrow _escrow) {
        escrow = _escrow;
    }

    function setTarget(uint256 _agId, uint256 _mId) external {
        agId = _agId;
        mId = _mId;
    }

    function submit(bytes32 ipfsHash) external {
        escrow.submitMilestone(agId, mId, ipfsHash);
    }

    receive() external payable {
        reentryAttempts++;
        // Re-enter during the payout
        try escrow.refundMilestone(agId, mId) {} catch (bytes memory err) {
            reentryError = err;
        }
    }
}

// Client contract trying to call back into the escrow while refunding, reentrant test
contract ReentrantClient {
    MilestoneEscrow public immutable escrow;
    uint256 public agId;
    uint256 public mId;
    uint256 public reentryAttempts;
    bytes public reentryError;

    constructor( MilestoneEscrow _escrow) {
        escrow = _escrow;
    }

    function create(address payable contractor, address arbitrator) external {
        agId = escrow.createAgreement(contractor, arbitrator, "");
    }

    function fund(uint256 _mId, uint256 deadline) external payable {
        mId = _mId;
        escrow.fundMilestone{value: msg.value}(agId, _mId, deadline);
    }

    receive() external payable {
        reentryAttempts++;
        try escrow.approveMilestone(agId, mId) {} catch (bytes memory err) {
            reentryError = err;
        }
    }
}

// Tests 
contract MilestoneEscrowTest is Test {
    MilestoneEscrow escrow;
    address payable client = payable(address(0x1));
    address payable contractor = payable(address(0x2));
    address arbitrator;

    event AgreementCreated(
        uint256 indexed agreementId, address indexed client, address indexed contractor, address arbitrator
    );
    event MilestoneSubmitted(uint256 indexed agreementId, uint256 indexed milestoneId, bytes32 ipfsHash);
    event DisputeRaised(uint256 indexed agreementId, uint256 indexed milestoneId, uint256 disputeId);
    event RulingExecuted(uint256 indexed agreementId, uint256 indexed milestoneId, uint256 ruling);

    function setUp() public {
        escrow = new MilestoneEscrow(3 days);
        arbitrator = address(new MockArbitrator(escrow));

        vm.deal(client, 100 ether);
    }

    function test_CreateAgreement() public {
        vm.expectEmit(true, true, true, true);
        emit AgreementCreated(1, client, contractor, arbitrator);
        vm.prank(client);
        uint256 id = escrow.createAgreement(contractor, arbitrator, "");
        assertEq(id, 1);
    }

    function test_CreateAgreement_RejectsInvalidContractor() public {
        vm.prank(client);
        vm.expectRevert("Invalid contractor");
        escrow.createAgreement(payable(address(0)), arbitrator, "");

        vm.prank(client);
        vm.expectRevert("Client cannot be contractor");
        escrow.createAgreement(client, arbitrator, "");
    }

    function test_FundMilestone_RejectsPastDeadline() public {
        vm.prank(client);
        uint256 agId = escrow.createAgreement(contractor, arbitrator, "");

        vm.prank(client);
        vm.expectRevert("Deadline must be in the future");
        escrow.fundMilestone{value: 1 ether}(agId, 1, block.timestamp);
    }

    function test_HappyPath_DepositToApprove() public {
        vm.prank(client);
        uint256 agId = escrow.createAgreement(contractor, arbitrator, "");

        vm.prank(client);
        escrow.fundMilestone{value: 1 ether}(agId, 1, block.timestamp + 7 days);

        bytes32 mockHash = keccak256("mock_deliverable");
        vm.expectEmit(true, true, false, true);
        emit MilestoneSubmitted(agId, 1, mockHash);
        vm.prank(contractor);
        escrow.submitMilestone(agId, 1, mockHash);

        (uint256 amount,, MilestoneEscrow.MilestoneState state, bytes32 storedHash,) = escrow.getMilestone(agId, 1);
        assertEq(amount, 1 ether);
        assertEq(uint256(state), uint256(MilestoneEscrow.MilestoneState.Submitted));
        assertEq(storedHash, mockHash);

        uint256 contractorBalanceBefore = contractor.balance;

        vm.prank(client);
        escrow.approveMilestone(agId, 1);

        uint256 contractorBalanceAfter = contractor.balance;

        assertEq(contractorBalanceAfter - contractorBalanceBefore, 1 ether);
        (,, state,,) = escrow.getMilestone(agId, 1);
        assertEq(uint256(state), uint256(MilestoneEscrow.MilestoneState.Approved));
        assertEq(address(escrow).balance, 0);
    }

    function test_AccessControl_Reverts() public {
        vm.prank(client);
        uint256 agId = escrow.createAgreement(contractor, arbitrator, "");

        vm.prank(client);
        escrow.fundMilestone{value: 1 ether}(agId, 1, block.timestamp + 7 days);

        vm.prank(client);
        vm.expectRevert("Only contractor can submit");
        escrow.submitMilestone(agId, 1, keccak256("hash"));

        vm.prank(contractor);
        vm.expectRevert("Empty IPFS hash");
        escrow.submitMilestone(agId, 1, bytes32(0));

        vm.prank(contractor);
        escrow.submitMilestone(agId, 1, keccak256("hash"));

        vm.prank(contractor);
        vm.expectRevert("Only client can approve");
        escrow.approveMilestone(agId, 1);
    }

    function testFuzz_DepositPayoutEquality(uint96 depositAmount) public {
        vm.assume(depositAmount > 0 && depositAmount < 100_000 ether);
        vm.deal(client, depositAmount);

        vm.prank(client);
        uint256 agId = escrow.createAgreement(contractor, arbitrator, "");

        vm.prank(client);
        escrow.fundMilestone{value: depositAmount}(agId, 1, block.timestamp + 7 days);

        vm.prank(contractor);
        escrow.submitMilestone(agId, 1, keccak256("fuzz"));

        uint256 contractorBalancePre = contractor.balance;

        vm.prank(client);
        escrow.approveMilestone(agId, 1);

        assertEq(contractor.balance - contractorBalancePre, depositAmount);
    }

    function _reentrancyError() internal pure returns (bytes memory) {
        return abi.encodeWithSelector(ReentrancyGuard.ReentrancyGuardReentrantCall.selector);
    }

    // Contractor contract reenters refundMilestone while approveMilestone is processing
    function test_ApproveMilestoneReentrant() public {
        ReentrantContractor attacker = new ReentrantContractor(escrow);

        vm.prank(client);
        uint256 agId = escrow.createAgreement(payable(address(attacker)), arbitrator, "");
        vm.prank(client);
        escrow.fundMilestone{value: 1 ether}(agId, 1, block.timestamp + 7 days);

        attacker.setTarget(agId, 1);
        attacker.submit(keccak256("work"));

        uint256 clientBefore = client.balance;
        vm.prank(client);
        escrow.approveMilestone(agId, 1);

        // Helper check
        assertEq(attacker.reentryAttempts(), 1, "attack ran");
        assertEq(attacker.reentryError(), _reentrancyError(), "inner call fail");
        assertEq(address(attacker).balance, 1 ether, "contractor paid once");
    }

    // Client contract reenters approvemilestone while refundMilstone is processing
    function test_RefundMilestoneReentrant() public {
        ReentrantClient attacker = new ReentrantClient(escrow);

        attacker.create(contractor, arbitrator);
        attacker.fund{value: 1 ether}(1, block.timestamp + 7 days);

        uint256 agId = attacker.agId();

        // Contractor cancels 
        vm.prank(contractor);
        escrow.refundMilestone(agId, 1);

        // Check
        assertEq(attacker.reentryAttempts(), 1, "attack ran");
        assertEq(attacker.reentryError(), _reentrancyError(), "inner call fail");
        assertEq(address(attacker).balance, 1 ether, "client refunded once");

    }

    function test_RaiseDispute() public {
        vm.prank(client);
        uint256 agId = escrow.createAgreement(contractor, arbitrator, "");
        vm.prank(client);
        escrow.fundMilestone{value: 1 gwei}(agId, 1, block.timestamp + 2 days);

        bytes32 mockHash = keccak256("deliverable");
        vm.prank(contractor);
        escrow.submitMilestone(agId, 1, mockHash);

        // Client raises dispute
        (uint256 clientBalanceBefore, uint256 arbitratorBalanceBefore) = (client.balance, arbitrator.balance);
        uint256 fee = MockArbitrator(arbitrator).arbitrationCost("");
        vm.prank(client);
        vm.expectEmit(true, true, false, true);
        emit DisputeRaised(agId, 1, 1);
        escrow.raiseDispute{value: fee}(agId, 1);
        
        // Check balances
        (uint256 clientBalanceAfter, uint256 arbitratorBalanceAfter) = (client.balance, arbitrator.balance);
        assertEq(clientBalanceBefore - clientBalanceAfter, fee);
        assertEq(arbitratorBalanceAfter - arbitratorBalanceBefore, fee);

        // check milestone's state and disputeId mappings
        (,, MilestoneEscrow.MilestoneState state,, uint256 disputeId) = escrow.getMilestone(agId, 1);
        assertEq(uint256(state), uint256(MilestoneEscrow.MilestoneState.Disputed));
        (uint256 refAgreement, uint256 refMilestone) = escrow.disputeOf(arbitrator, disputeId);
        assertEq(agId, refAgreement);
        assertEq(1, refMilestone);
    }

    function test_RaiseDispute_Reverts() public {
        vm.prank(client);
        uint256 agId = escrow.createAgreement(contractor, arbitrator, "");
        vm.prank(client);
        escrow.fundMilestone{value: 1 gwei}(agId, 1, block.timestamp + 2 days);

        // Check invalid milestone state
        uint256 fee = MockArbitrator(arbitrator).arbitrationCost("");
        vm.prank(client);
        vm.expectRevert("Milestone not submitted");
        escrow.raiseDispute{value: fee}(agId, 1);

        // submit milestone for next tests
        bytes32 mockHash = keccak256("deliverable");
        vm.prank(contractor);
        escrow.submitMilestone(agId, 1, mockHash);

        // Check invalid caller & fee (either party may raise a dispute; strangers may not)
        address stranger = address(0xBEEF);
        vm.deal(stranger, fee);
        vm.prank(stranger);
        vm.expectRevert("Only a party can raise a dispute");
        escrow.raiseDispute{value: fee}(agId, 1);
        vm.prank(client);
        vm.expectRevert("Deposit must equal arbitration cost");
        escrow.raiseDispute{value: 0}(agId, 1);

        // Milestone state should still be "Submitted"
        (,, MilestoneEscrow.MilestoneState state,,) = escrow.getMilestone(agId, 1);
        assertEq(uint256(state), uint256(MilestoneEscrow.MilestoneState.Submitted));
    }

    function test_Rule_ClientWins() public {
        vm.prank(client);
        uint256 agId = escrow.createAgreement(contractor, arbitrator, "");
        vm.prank(client);
        escrow.fundMilestone{value: 1 gwei}(agId, 1, block.timestamp + 2 days);

        bytes32 mockHash = keccak256("deliverable");
        vm.prank(contractor);
        escrow.submitMilestone(agId, 1, mockHash);

        uint256 fee = MockArbitrator(arbitrator).arbitrationCost("");
        vm.prank(client);
        escrow.raiseDispute{value: fee}(agId, 1);

        // Rule
        uint256 ruling = 1;
        (uint256 payout,,,, uint256 disputeId) = escrow.getMilestone(agId, 1);
        vm.expectEmit(true, true, true, true);
        emit RulingExecuted(agId, 1, ruling);
        (uint256 clientBalanceBefore, uint256 contractorBalanceBefore) = (client.balance, contractor.balance);
        MockArbitrator(arbitrator).decideRuling(disputeId, ruling);

        // Check
        (uint256 clientBalanceAfter, uint256 contractorBalanceAfter) = (client.balance, contractor.balance);
        assertEq(clientBalanceAfter - clientBalanceBefore, payout);
        assertEq(contractorBalanceBefore - contractorBalanceAfter, 0);
        (,,MilestoneEscrow.MilestoneState state,,) = escrow.getMilestone(agId, 1);
        assertEq(uint256(state), uint256(MilestoneEscrow.MilestoneState.Resolved));
    }

    function test_Rule_ContractorWins() public {
        vm.prank(client);
        uint256 agId = escrow.createAgreement(contractor, arbitrator, "");
        vm.prank(client);
        escrow.fundMilestone{value: 1 gwei}(agId, 1, block.timestamp + 2 days);

        bytes32 mockHash = keccak256("deliverable");
        vm.prank(contractor);
        escrow.submitMilestone(agId, 1, mockHash);

        uint256 fee = MockArbitrator(arbitrator).arbitrationCost("");
        vm.prank(client);
        escrow.raiseDispute{value: fee}(agId, 1);

        // Rule
        uint256 ruling = 2;
        (uint256 payout,,,, uint256 disputeId) = escrow.getMilestone(agId, 1);
        vm.expectEmit(true, true, true, true);
        emit RulingExecuted(agId, 1, ruling);
        (uint256 clientBalanceBefore, uint256 contractorBalanceBefore) = (client.balance, contractor.balance);
        MockArbitrator(arbitrator).decideRuling(disputeId, ruling);

        // Check
        (uint256 clientBalanceAfter, uint256 contractorBalanceAfter) = (client.balance, contractor.balance);
        assertEq(contractorBalanceAfter - contractorBalanceBefore, payout);
        assertEq(clientBalanceBefore - clientBalanceAfter, 0);
        (,,MilestoneEscrow.MilestoneState state,,) = escrow.getMilestone(agId, 1);
        assertEq(uint256(state), uint256(MilestoneEscrow.MilestoneState.Resolved));
    }

    function test_Rule_ClientContractorDraw() public {
        vm.prank(client);
        uint256 agId = escrow.createAgreement(contractor, arbitrator, "");
        vm.prank(client);
        escrow.fundMilestone{value: 1 gwei}(agId, 1, block.timestamp + 2 days);

        bytes32 mockHash = keccak256("deliverable");
        vm.prank(contractor);
        escrow.submitMilestone(agId, 1, mockHash);

        uint256 fee = MockArbitrator(arbitrator).arbitrationCost("");
        vm.prank(client);
        escrow.raiseDispute{value: fee}(agId, 1);

        // Rule
        uint256 ruling = 3;
        (uint256 payout,,,, uint256 disputeId) = escrow.getMilestone(agId, 1);
        vm.expectEmit(true, true, true, true);
        emit RulingExecuted(agId, 1, ruling);
        (uint256 clientBalanceBefore, uint256 contractorBalanceBefore) = (client.balance, contractor.balance);
        MockArbitrator(arbitrator).decideRuling(disputeId, ruling);

        // Check
        (uint256 clientBalanceAfter, uint256 contractorBalanceAfter) = (client.balance, contractor.balance);
        uint256 expectedContractorPayout = payout - payout/2;
        assertEq(clientBalanceAfter - clientBalanceBefore, payout/2);
        assertEq(contractorBalanceAfter - contractorBalanceBefore, expectedContractorPayout);

        (,,MilestoneEscrow.MilestoneState state,,) = escrow.getMilestone(agId, 1);
        assertEq(uint256(state), uint256(MilestoneEscrow.MilestoneState.Resolved));
    }

    function test_Rule_Reverts() public {
        vm.prank(client);
        uint256 agId = escrow.createAgreement(contractor, arbitrator, "");
        vm.prank(client);
        escrow.fundMilestone{value: 1 gwei}(agId, 1, block.timestamp + 2 days);

        bytes32 mockHash = keccak256("deliverable");
        vm.prank(contractor);
        escrow.submitMilestone(agId, 1, mockHash);

        // Check ruling does not work for random ID
        vm.expectRevert("Unknown dispute for this arbitrator");
        MockArbitrator(arbitrator).decideRuling(9999999);

        // Dispute
        uint256 fee = MockArbitrator(arbitrator).arbitrationCost("");
        vm.prank(client);
        escrow.raiseDispute{value: fee}(agId, 1);
        (,,,, uint256 disputeId) = escrow.getMilestone(agId, 1);

        // Check rule function must be called by correct arbitrator
        vm.expectRevert("Unknown dispute for this arbitrator");
        escrow.rule(disputeId, 1);
        MockArbitrator wrongArbitrator = new MockArbitrator(escrow);
        vm.expectRevert("Unknown dispute for this arbitrator");
        wrongArbitrator.decideRuling(disputeId);

        // Check invalid ruling
        vm.expectRevert("Ruling does not fall into the three valid choices");
        MockArbitrator(arbitrator).decideRuling(disputeId, 4);
        
        // Milestone state should still be "Disputed"
        (,, MilestoneEscrow.MilestoneState state,,) = escrow.getMilestone(agId, 1);
        assertEq(uint256(state), uint256(MilestoneEscrow.MilestoneState.Disputed));

        // Check milestone cannot be ruled again after already ruling
        MockArbitrator(arbitrator).decideRuling(disputeId);
        vm.expectRevert("Milestone not disputed");
        MockArbitrator(arbitrator).decideRuling(disputeId);
    }

}
