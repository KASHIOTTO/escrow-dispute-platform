// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "forge-std/Test.sol";
import "../src/MilestoneEscrow.sol";
import "../src/JurorCourt.sol";

/// A party that refuses plain ETH transfers (to prove rulings and settlements cannot be blocked).
contract RejectingClient {
    MilestoneEscrow public immutable escrow;
    bool public acceptEth;

    constructor(MilestoneEscrow _escrow) {
        escrow = _escrow;
    }

    function open(address payable contractor, address arbitrator, uint256 deadline) external payable returns (uint256) {
        return escrow.openOrder{value: msg.value}(contractor, arbitrator, "", bytes32(uint256(7)), "", deadline);
    }

    function dispute(uint256 agId, uint256 mId) external payable {
        escrow.raiseDispute{value: msg.value}(agId, mId);
    }

    function setAcceptEth(bool value) external {
        acceptEth = value;
    }

    function withdraw() external {
        escrow.withdrawPending();
    }

    receive() external payable {
        require(acceptEth, "no ETH please");
    }
}

/// Marketplace order flow on MilestoneEscrow, including the real JurorCourt as arbitrator.
contract OrderLifecycleTest is Test {
    uint256 constant REVIEW = 3 days;
    uint256 constant FEE = 0.01 ether;
    uint256 constant COMMIT = 1 hours;
    uint256 constant REVEAL = 1 hours;
    uint256 constant APPEAL = 30 minutes;

    MilestoneEscrow escrow;
    JuryToken token;
    JurorCourt court;
    JurorCourt otherCourt;

    address payable client = payable(address(0xC11E));
    address payable contractor = payable(address(0xC0DE));
    address keeper = address(0xBEEF);
    address[] jurors;

    event AgreementReference(uint256 indexed agreementId, bytes32 indexed orderRef);
    event MetaEvidence(uint256 indexed _metaEvidenceID, string _evidence);
    event MilestoneFunded(uint256 indexed agreementId, uint256 indexed milestoneId, uint256 amount, uint256 deadline);
    event MilestoneDeadlineExtended(uint256 indexed agreementId, uint256 indexed milestoneId, uint256 deadline);
    event MilestoneApproved(uint256 indexed agreementId, uint256 indexed milestoneId, uint256 amount);
    event MilestoneRefunded(uint256 indexed agreementId, uint256 indexed milestoneId, uint256 amount);
    event Evidence(IArbitrator indexed _arbitrator, uint256 indexed _evidenceGroupID, address indexed _party, string _evidence);
    event PaymentDeferred(address indexed to, uint256 amount);

    function setUp() public {
        escrow = new MilestoneEscrow(REVIEW);
        token = new JuryToken();
        court = new JurorCourt(address(token), FEE, COMMIT, REVEAL, APPEAL);
        otherCourt = new JurorCourt(address(token), FEE, COMMIT, REVEAL, APPEAL);

        for (uint256 i = 0; i < 7; i++) {
            address juror = address(uint160(0xA000 + i));
            jurors.push(juror);
            token.transfer(juror, 1_000 ether);
            vm.startPrank(juror);
            token.approve(address(court), 200 ether);
            court.stake(200 ether);
            token.approve(address(otherCourt), 200 ether);
            otherCourt.stake(200 ether);
            vm.stopPrank();
        }
        vm.deal(client, 100 ether);
        vm.deal(contractor, 1 ether);
    }

    // ------------------------------------------------------------------ helpers
    function _open(uint256 amount, uint256 deadline) internal returns (uint256 agId) {
        vm.prank(client);
        agId = escrow.openOrder{value: amount}(contractor, address(court), "", bytes32(uint256(42)), "ipfs://meta", deadline);
    }

    function _state(uint256 agId, uint256 mId) internal view returns (MilestoneEscrow.MilestoneState state) {
        (,, state,,) = escrow.getMilestone(agId, mId);
    }

    function _voteAll(uint256 disputeId, uint256 round, uint256 ruling) internal {
        (,,,,,,, address[] memory drawn) = court.getRound(disputeId, round);
        for (uint256 i = 0; i < drawn.length; i++) {
            bytes32 commitment = court.hashVote(disputeId, round, drawn[i], ruling, bytes32(i + 1));
            vm.prank(drawn[i]);
            court.commitVote(disputeId, commitment);
        }
        vm.warp(block.timestamp + COMMIT + 1);
        for (uint256 i = 0; i < drawn.length; i++) {
            vm.prank(drawn[i]);
            court.revealVote(disputeId, ruling, bytes32(i + 1));
        }
        vm.warp(block.timestamp + REVEAL + 1);
    }

    // ------------------------------------------------------------------ opening and funding
    function test_OpenOrder_CreatesReferencesAndFundsMilestoneOne() public {
        uint256 deadline = block.timestamp + 5 days;
        vm.expectEmit(true, true, false, true);
        emit AgreementReference(1, bytes32(uint256(42)));
        vm.expectEmit(true, false, false, true);
        emit MetaEvidence(1, "ipfs://meta");
        vm.expectEmit(true, true, false, true);
        emit MilestoneFunded(1, 1, 1 ether, deadline);
        uint256 agId = _open(1 ether, deadline);

        (address c, address k, IArbitrator arb,, uint256 count) = escrow.agreements(agId);
        assertEq(c, client);
        assertEq(k, contractor);
        assertEq(address(arb), address(court));
        assertEq(count, 1);
        assertEq(address(escrow).balance, 1 ether);
        assertEq(uint256(_state(agId, 1)), uint256(MilestoneEscrow.MilestoneState.Deposited));
    }

    function test_LaterMilestonesJoinTheSameAgreement() public {
        uint256 agId = _open(1 ether, block.timestamp + 5 days);
        vm.startPrank(client);
        escrow.fundMilestone{value: 2 ether}(agId, 2, block.timestamp + 10 days);
        escrow.fundMilestone{value: 3 ether}(agId, 3, block.timestamp + 20 days);
        vm.stopPrank();
        (,,,, uint256 count) = escrow.agreements(agId);
        assertEq(count, 3);
        assertEq(address(escrow).balance, 6 ether);
    }

    function test_Fund_RejectsMilestoneIdsOutsideRange() public {
        uint256 agId = _open(1 ether, block.timestamp + 5 days);
        vm.startPrank(client);
        vm.expectRevert("Invalid milestone id");
        escrow.fundMilestone{value: 1 ether}(agId, 0, block.timestamp + 1 days);
        vm.expectRevert("Invalid milestone id");
        escrow.fundMilestone{value: 1 ether}(agId, 101, block.timestamp + 1 days);
        vm.stopPrank();
    }

    function test_ExtendDeadline() public {
        uint256 deadline = block.timestamp + 5 days;
        uint256 agId = _open(1 ether, deadline);

        vm.prank(contractor);
        vm.expectRevert("Only client can extend the deadline");
        escrow.extendDeadline(agId, 1, deadline + 1 days);

        vm.prank(client);
        vm.expectRevert("Deadline can only move later");
        escrow.extendDeadline(agId, 1, deadline);

        vm.expectEmit(true, true, false, true);
        emit MilestoneDeadlineExtended(agId, 1, deadline + 2 days);
        vm.prank(client);
        escrow.extendDeadline(agId, 1, deadline + 2 days);
        (uint256 stored,, uint256 settleAt) = escrow.getMilestoneTiming(agId, 1);
        assertEq(stored, deadline + 2 days);
        assertEq(settleAt, deadline + 2 days);

        vm.prank(contractor);
        escrow.submitMilestone(agId, 1, keccak256("work"));
        vm.prank(client);
        vm.expectRevert("Milestone not in Deposited state");
        escrow.extendDeadline(agId, 1, deadline + 9 days);
    }

    // ------------------------------------------------------------------ delivery and refunds
    function test_Resubmission_ReplacesDeliveryAndRestartsReview() public {
        uint256 agId = _open(1 ether, block.timestamp + 5 days);
        vm.prank(contractor);
        escrow.submitMilestone(agId, 1, keccak256("v1"));
        vm.warp(block.timestamp + 2 days);
        vm.prank(contractor);
        escrow.submitMilestone(agId, 1, keccak256("v2"));

        (,,, bytes32 hash,) = escrow.getMilestone(agId, 1);
        assertEq(hash, keccak256("v2"));
        assertEq(escrow.settlementTime(agId, 1), block.timestamp + REVIEW);
    }

    function test_Refund_ClientCannotReclaimDeliveredWork() public {
        uint256 deadline = block.timestamp + 5 days;
        uint256 agId = _open(1 ether, deadline);
        vm.prank(contractor);
        escrow.submitMilestone(agId, 1, keccak256("work"));

        vm.warp(deadline + 1);
        vm.prank(client);
        vm.expectRevert("Unauthorized refund attempt");
        escrow.refundMilestone(agId, 1);
    }

    function test_Refund_ClientAfterMissedDeadline_ContractorAnytime() public {
        uint256 deadline = block.timestamp + 5 days;
        uint256 agId = _open(1 ether, deadline);
        vm.prank(client);
        escrow.fundMilestone{value: 1 ether}(agId, 2, deadline);

        vm.prank(client);
        vm.expectRevert("Unauthorized refund attempt");
        escrow.refundMilestone(agId, 1);

        uint256 before = client.balance;
        vm.prank(contractor);
        escrow.refundMilestone(agId, 1); // contractor cancels before the deadline
        vm.warp(deadline + 1);
        vm.prank(client);
        escrow.refundMilestone(agId, 2); // client reclaims after the deadline
        assertEq(client.balance, before + 2 ether);
    }

    // ------------------------------------------------------------------ default settlement
    function test_DefaultSettlement_RefundsUndeliveredAndReleasesUnreviewed() public {
        uint256 start = block.timestamp;
        uint256 agId = _open(1 ether, start + 1 days);
        vm.startPrank(client);
        escrow.fundMilestone{value: 2 ether}(agId, 2, start + 1 days);
        escrow.fundMilestone{value: 4 ether}(agId, 3, start + 30 days);
        vm.stopPrank();
        vm.prank(contractor);
        escrow.submitMilestone(agId, 2, keccak256("work")); // delivered at `start`

        vm.prank(keeper);
        vm.expectRevert("Nothing to settle");
        escrow.executeDefaultSettlement(agId);

        // Day 1 passes: milestone 1 was never delivered.
        vm.warp(start + 1 days + 1);
        uint256 clientBefore = client.balance;
        vm.expectEmit(true, true, false, true);
        emit MilestoneRefunded(agId, 1, 1 ether);
        vm.prank(keeper);
        escrow.executeDefaultSettlement(agId);
        assertEq(client.balance, clientBefore + 1 ether);
        assertEq(uint256(_state(agId, 1)), uint256(MilestoneEscrow.MilestoneState.Refunded));
        assertEq(uint256(_state(agId, 2)), uint256(MilestoneEscrow.MilestoneState.Submitted));

        // The review period passes: milestone 2 is released to the contractor.
        vm.warp(start + REVIEW + 1);
        uint256 contractorBefore = contractor.balance;
        vm.expectEmit(true, true, false, true);
        emit MilestoneApproved(agId, 2, 2 ether);
        vm.prank(keeper);
        escrow.executeDefaultSettlement(agId);
        assertEq(contractor.balance, contractorBefore + 2 ether);
        assertEq(uint256(_state(agId, 3)), uint256(MilestoneEscrow.MilestoneState.Deposited));
        assertEq(address(escrow).balance, 4 ether);

        vm.expectRevert("Unknown agreement");
        escrow.executeDefaultSettlement(999);
    }

    function test_DefaultSettlement_CannotBeBlockedByARejectingClient() public {
        RejectingClient bad = new RejectingClient(escrow);
        vm.deal(address(bad), 10 ether);
        uint256 agId = bad.open{value: 1 ether}(contractor, address(court), block.timestamp + 1 days);

        vm.warp(block.timestamp + 1 days + 1);
        vm.expectEmit(true, false, false, true);
        emit PaymentDeferred(address(bad), 1 ether);
        escrow.executeDefaultSettlement(agId);
        assertEq(escrow.pendingWithdrawals(address(bad)), 1 ether);

        bad.setAcceptEth(true);
        bad.withdraw();
        assertEq(escrow.pendingWithdrawals(address(bad)), 0);
        assertEq(address(escrow).balance, 0);
        vm.expectRevert("Nothing to withdraw");
        bad.withdraw();
    }

    // ------------------------------------------------------------------ disputes
    function test_ContractorCanRaiseDispute_AndEvidenceIsAnchored() public {
        uint256 agId = _open(1 ether, block.timestamp + 5 days);
        vm.prank(contractor);
        escrow.submitMilestone(agId, 1, keccak256("work"));

        vm.prank(contractor);
        escrow.raiseDispute{value: FEE}(agId, 1);
        assertEq(uint256(_state(agId, 1)), uint256(MilestoneEscrow.MilestoneState.Disputed));
        (uint256 refAg, uint256 refMs) = escrow.disputeOf(address(court), 1);
        assertEq(refAg, agId);
        assertEq(refMs, 1);

        vm.expectEmit(true, true, true, true);
        emit Evidence(IArbitrator(address(court)), escrow.evidenceGroupId(agId, 1), client, "ipfs://evidence.json");
        vm.prank(client);
        escrow.submitEvidence(agId, 1, "ipfs://evidence.json");

        vm.prank(keeper);
        vm.expectRevert("Only a party can submit evidence");
        escrow.submitEvidence(agId, 1, "ipfs://x");
        vm.prank(client);
        vm.expectRevert("Empty evidence");
        escrow.submitEvidence(agId, 1, "");
    }

    function test_DisputeIdsOfDifferentArbitratorsDoNotCollide() public {
        // Both courts number their first dispute 1.
        uint256 a = _open(1 ether, block.timestamp + 5 days);
        vm.prank(client);
        uint256 b = escrow.openOrder{value: 2 ether}(contractor, address(otherCourt), "", bytes32(uint256(43)), "", block.timestamp + 5 days);
        vm.startPrank(contractor);
        escrow.submitMilestone(a, 1, keccak256("a"));
        escrow.submitMilestone(b, 1, keccak256("b"));
        vm.stopPrank();
        vm.startPrank(client);
        escrow.raiseDispute{value: FEE}(a, 1);
        escrow.raiseDispute{value: FEE}(b, 1);
        vm.stopPrank();

        (uint256 agA,) = escrow.disputeOf(address(court), 1);
        (uint256 agB,) = escrow.disputeOf(address(otherCourt), 1);
        assertEq(agA, a);
        assertEq(agB, b);

        // The second court rules for the client; only its own agreement is affected.
        _voteAllOn(otherCourt, 1, 0, 1);
        vm.warp(block.timestamp + APPEAL + 1);
        otherCourt.executeRuling(1);
        assertEq(uint256(_state(b, 1)), uint256(MilestoneEscrow.MilestoneState.Resolved));
        assertEq(uint256(_state(a, 1)), uint256(MilestoneEscrow.MilestoneState.Disputed));
    }

    function _voteAllOn(JurorCourt c, uint256 disputeId, uint256 round, uint256 ruling) internal {
        (,,,,,,, address[] memory drawn) = c.getRound(disputeId, round);
        for (uint256 i = 0; i < drawn.length; i++) {
            bytes32 commitment = c.hashVote(disputeId, round, drawn[i], ruling, bytes32(i + 1));
            vm.prank(drawn[i]);
            c.commitVote(disputeId, commitment);
        }
        vm.warp(block.timestamp + COMMIT + 1);
        for (uint256 i = 0; i < drawn.length; i++) {
            vm.prank(drawn[i]);
            c.revealVote(disputeId, ruling, bytes32(i + 1));
        }
        vm.warp(block.timestamp + REVEAL + 1);
    }

    function test_FullDispute_AppealOverturnsAndPaysContractor() public {
        uint256 agId = _open(1 ether, block.timestamp + 5 days);
        vm.prank(contractor);
        escrow.submitMilestone(agId, 1, keccak256("work"));
        vm.prank(client);
        escrow.raiseDispute{value: FEE}(agId, 1);

        _voteAll(1, 0, 1); // round 0: three jurors side with the client
        vm.prank(contractor);
        court.appeal{value: court.getAppealCost(1)}(1, ""); // contractor appeals to seven jurors
        _voteAll(1, 1, 2); // round 1: seven jurors side with the contractor
        vm.warp(block.timestamp + APPEAL + 1);

        uint256 before = contractor.balance;
        vm.prank(keeper);
        court.executeRuling(1);
        assertEq(contractor.balance, before + 1 ether);
        assertEq(uint256(_state(agId, 1)), uint256(MilestoneEscrow.MilestoneState.Resolved));
        assertEq(address(escrow).balance, 0);
    }

    function test_Ruling_CannotBeBlockedByARejectingParty() public {
        RejectingClient bad = new RejectingClient(escrow);
        vm.deal(address(bad), 10 ether);
        uint256 agId = bad.open{value: 1 ether}(contractor, address(court), block.timestamp + 5 days);
        vm.prank(contractor);
        escrow.submitMilestone(agId, 1, keccak256("work"));
        bad.dispute{value: FEE}(agId, 1);

        _voteAll(1, 0, 1); // jurors refund the client, who rejects ETH
        vm.warp(block.timestamp + APPEAL + 1);
        court.executeRuling(1); // must not revert

        assertEq(uint256(_state(agId, 1)), uint256(MilestoneEscrow.MilestoneState.Resolved));
        assertEq(escrow.pendingWithdrawals(address(bad)), 1 ether);
    }

    // ------------------------------------------------------------------ token faucet
    function test_Faucet_OncePerAddress() public {
        address newcomer = address(0xF00D);
        vm.startPrank(newcomer);
        token.faucet();
        assertEq(token.balanceOf(newcomer), token.FAUCET_AMOUNT());
        vm.expectRevert("Faucet already claimed");
        token.faucet();
        vm.stopPrank();
        assertEq(court.jurorPoolSize(), 7);
    }
}
