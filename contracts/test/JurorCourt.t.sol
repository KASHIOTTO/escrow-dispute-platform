// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;
 
import "forge-std/Test.sol";
import "../src/JurorCourt.sol";
 
/// Stand-in for MilestoneEscrow: opens disputes and records the ruling the court delivers.
contract MockArbitrable is IArbitrable {
    uint256 public ruleCalls;
    uint256 public lastDisputeId;
    uint256 public lastRuling;
 
    function raise(JurorCourt court, uint256 choices) external payable returns (uint256) {
        return court.createDispute{value: msg.value}(choices, "");
    }
 
    function rule(uint256 id, uint256 ruling) external override {
        ruleCalls++;
        lastDisputeId = id;
        lastRuling = ruling;
    }
}
 
/// A juror that is a contract and refuses to accept ETH.
contract RevertingJuror {
    receive() external payable {
        revert("no thanks");
    }
 
    function stake(JuryToken t, JurorCourt c, uint256 amount) external {
        t.approve(address(c), amount);
        c.stake(amount);
    }
 
    function commit(JurorCourt c, uint256 id, bytes32 h) external {
        c.commitVote(id, h);
    }
 
    function reveal(JurorCourt c, uint256 id, uint256 ruling, bytes32 salt) external {
        c.revealVote(id, ruling, salt);
    }
}
 
/// Each test states the behaviour a safe court SHOULD have. A passing test means the contract
/// already behaves that way; a FAILING test means the problem is real.
contract JurorCourtTest is Test {
    JuryToken token;
    JurorCourt court;
    MockArbitrable arb;
 
    uint256 constant FEE = 0.3 ether;
    uint256 constant COMMIT = 1 hours;
    uint256 constant REVEAL = 1 hours;
    uint256 constant APPEAL = 1 hours;
    uint256 constant STAKE = 100 ether; // equals MIN_STAKE
    bytes32 constant SALT = keccak256("salt");
 
    address a = address(0xA1);
    address b = address(0xA2);
    address c = address(0xA3);
    address d = address(0xA4);
    address e = address(0xA5);
 
    function setUp() public {
        token = new JuryToken();
        court = new JurorCourt(address(token), FEE, COMMIT, REVEAL, APPEAL);
        arb = new MockArbitrable();
    }
 
    // ---- helpers -----------------------------------------------------------------------------
    function _stake(address who, uint256 amount) internal {
        token.transfer(who, amount);
        vm.startPrank(who);
        token.approve(address(court), amount);
        court.stake(amount);
        vm.stopPrank();
    }
 
    function _threeJurors() internal {
        _stake(a, STAKE);
        _stake(b, STAKE);
        _stake(c, STAKE);
    }
 
    function _newDispute() internal returns (uint256) {
        return arb.raise{value: FEE}(court, 2);
    }
 
    function _drawn(uint256 id) internal view returns (address[] memory jurors) {
        (, , , , , , , jurors) = court.getRound(id, 0);
    }
 
    function _distinct(address[] memory list) internal pure returns (address[] memory out) {
        address[] memory tmp = new address[](list.length);
        uint256 n;
        for (uint256 i; i < list.length; i++) {
            bool seen;
            for (uint256 j; j < n; j++) if (tmp[j] == list[i]) seen = true;
            if (!seen) tmp[n++] = list[i];
        }
        out = new address[](n);
        for (uint256 i; i < n; i++) out[i] = tmp[i];
    }
 
    /// The commit formula the court uses today. If the court starts binding the hash to the dispute
    /// and juror (recommended), change ONLY this function and the tests keep working.
    function _hash(uint256 id, address juror, uint256 ruling, bytes32 salt) internal pure returns (bytes32) {
        return keccak256(abi.encodePacked(id, uint256(0), juror, ruling, salt)); // round 0
    }
 
    /// Opens disputes until one has at least `minDistinct` different jurors, so tests that need
    /// several voters are never vacuous. Returns the dispute id and its distinct jurors.
    function _disputeWithJurors(uint256 minDistinct) internal returns (uint256 id, address[] memory js) {
        for (uint256 i; i < 15; i++) {
            id = _newDispute();
            js = _distinct(_drawn(id));
            if (js.length >= minDistinct) return (id, js);
        }
        revert("could not draw enough distinct jurors");
    }
 
    function _commit(uint256 id, address juror, uint256 ruling) internal {
        vm.prank(juror);
        court.commitVote(id, _hash(id, juror, ruling, SALT));
    }
 
    function _reveal(uint256 id, address juror, uint256 ruling) internal {
        vm.prank(juror);
        court.revealVote(id, ruling, SALT);
    }
 
    function _toRevealPhase(uint256 id) internal {
        (, , uint256 commitDeadline, , , , , ) = court.getRound(id, 0);
        vm.warp(commitDeadline + 1);
    }
 
    function _toExecutionPhase(uint256 id) internal {
        (, , , , uint256 appealDeadline, , , ) = court.getRound(id, 0);
        vm.warp(appealDeadline + 1);
    }
 
    // ===========================================================================================
    // Baseline: behaviour that should already work
    // ===========================================================================================
 
    function test_MajorityRulingIsDeliveredToTheArbitrable() public {
        _threeJurors();
        uint256 id = _newDispute();
        address juror = _drawn(id)[0];
 
        _commit(id, juror, 1);
        _toRevealPhase(id);
        _reveal(id, juror, 1);
        _toExecutionPhase(id);
        court.executeRuling(id);
 
        assertEq(arb.ruleCalls(), 1);
        assertEq(arb.lastRuling(), 1);
    }
 
    function test_NoRevealsDefaultsToRuling3() public {
        _threeJurors();
        uint256 id = _newDispute();
        _toExecutionPhase(id);
 
        court.executeRuling(id);
 
        // NOTE for the escrow: the court sends 3 here. MilestoneEscrow.rule() must handle 3.
        assertEq(arb.lastRuling(), 3);
    }
 
    function test_ExecuteRulingTwiceReverts() public {
        _threeJurors();
        uint256 id = _newDispute();
        _toExecutionPhase(id);
        court.executeRuling(id);
 
        vm.expectRevert("Dispute already closed");
        court.executeRuling(id);
        assertEq(arb.ruleCalls(), 1);
    }
 
    function test_OnlyDrawnJurorsCanCommit() public {
        _threeJurors();
        _stake(d, STAKE);
        uint256 id = _newDispute();
        address outsider = address(0xBEEF);
 
        vm.prank(outsider);
        vm.expectRevert("Not a drawn juror");
        court.commitVote(id, bytes32(uint256(1)));
    }
 
    function test_PhaseDeadlinesAreEnforced() public {
        _threeJurors();
        uint256 id = _newDispute();
        address juror = _drawn(id)[0];
        _commit(id, juror, 1);
 
        vm.expectRevert("Commit phase active");           // cannot reveal during commit
        _reveal(id, juror, 1);
 
        _toRevealPhase(id);
        vm.expectRevert("Commit phase ended");            // cannot commit during reveal
        _commit(id, juror, 1);
 
        vm.expectRevert("Reveal phase active");           // cannot execute before reveal ends
        court.executeRuling(id);
    }
 
    // ===========================================================================================
    // Suspected problems: each test asserts what a safe court should do
    // ===========================================================================================
 
    /// Anyone can mint unlimited JURY, so anyone can buy a jury.
    function test_OnlyAuthorisedAccountsCanMintJuryTokens() public {
        vm.prank(address(0xBAD));
        vm.expectRevert();
        token.mint(address(0xBAD), 1_000_000_000 ether);
    }
 
    /// stake(1) should not make you eligible for jury duty.
    function test_TinyStakeCannotJoinThePool() public {
        _threeJurors();
        _stake(d, 1); // far below MIN_STAKE
 
        vm.expectRevert(); // pool should still hold only a, b, c
        court.jurorPool(3);
    }
 
    /// Dropping below the minimum removes you from the pool; topping back up should restore you.
    function test_JurorBelowMinimumCanRejoinByRestaking() public {
        _threeJurors();
        _stake(d, STAKE);
        vm.prank(d);
        court.unstake(50 ether);      // 50 < MIN_STAKE: removed from the pool
        _stake(d, 100 ether);         // now 150 >= MIN_STAKE
 
        assertEq(court.jurorPool(3), d, "d should be back in the pool");
    }
 
    /// One juror must not sit twice on the same case.
    function test_DrawNeverPicksTheSameJurorTwice() public {
        _threeJurors(); // pool of exactly 3, so a fair draw must pick all three
        for (uint256 i; i < 20; i++) {
            uint256 id = _newDispute();
            assertEq(_distinct(_drawn(id)).length, 3, "same juror drawn more than once");
        }
    }
 
    /// 'Stake-weighted': a juror holding ~70% of the stake should sit on most cases.
    function test_DrawFavoursLargerStakes() public {
        address heavy = address(0xFEED);
        _stake(heavy, 1000 ether);
        _stake(a, STAKE);
        _stake(b, STAKE);
        _stake(c, STAKE);
        _stake(d, STAKE);
 
        uint256 hits;
        for (uint256 i; i < 60; i++) {
            address[] memory js = _drawn(_newDispute());
            for (uint256 j; j < js.length; j++) {
                if (js[j] == heavy) {
                    hits++;
                    break;
                }
            }
        }
        // Uniform drawing gives about 36 of 60; stake-weighted drawing gives about 59 of 60.
        assertGe(hits, 50, "heavy staker is not drawn noticeably more often");
    }
 
    /// Hashes are public during the commit phase, so a copied hash must be useless.
    function test_CopiedCommitHashCannotBeRevealed() public {
        _threeJurors();
        (uint256 id, address[] memory js) = _disputeWithJurors(2);
        address original = js[0];
        address copycat = js[1];
 
        _commit(id, original, 1);
        vm.prank(copycat);
        court.commitVote(id, _hash(id, original, 1, SALT)); // copies the other juror's hash
 
        _toRevealPhase(id);
        _reveal(id, original, 1);                           // original reveals ruling + salt
        vm.expectRevert();                                  // the copycat must not be able to reuse them
        _reveal(id, copycat, 1);
    }
 
    /// A juror must not be able to withdraw the stake that is meant to be at risk.
    function test_DrawnJurorCannotUnstakeBeforeVoting() public {
        _threeJurors();
        uint256 id = _newDispute();
        address juror = _drawn(id)[0];
 
        vm.prank(juror);
        vm.expectRevert();
        court.unstake(STAKE);
    }
 
    /// A juror who rejects ETH must not be able to freeze the ruling (and the escrowed funds).
    function test_RevertingJurorCannotBlockTheRuling() public {
        RevertingJuror[3] memory js;
        for (uint256 i; i < 3; i++) {
            js[i] = new RevertingJuror();
            token.transfer(address(js[i]), STAKE);
            js[i].stake(token, court, STAKE);
        }
        uint256 id = _newDispute();
        RevertingJuror winner = RevertingJuror(payable(_drawn(id)[0]));
 
        winner.commit(court, id, _hash(id, address(winner), 1, SALT));
        _toRevealPhase(id);
        winner.reveal(court, id, 1, SALT);
        _toExecutionPhase(id);
 
        court.executeRuling(id); // must not revert
        assertEq(arb.lastRuling(), 1);
    }
 
    /// Wins and losses: tokens slashed from non-revealers should reach the jurors who voted with
    /// the majority. (If you credit rewards through a separate pending-balance mapping instead of
    /// stakedBalance, adapt the assertion below.)
    function test_SlashedStakeIsPaidToTheMajority() public {
        _threeJurors();
        (uint256 id, address[] memory js) = _disputeWithJurors(2);
        address winner = js[0]; // votes; every other drawn juror stays silent and is slashed
 
        _commit(id, winner, 1);
        _toRevealPhase(id);
        _reveal(id, winner, 1);
        uint256 before = court.stakedBalance(winner);
        _toExecutionPhase(id);
        court.executeRuling(id);
 
        assertGt(court.stakedBalance(winner), before, "slashed tokens were not redistributed");
    }
 
    // ===========================================================================================
    // Fixes added in the second pass
    // ===========================================================================================
 
    function _hashR(uint256 id, uint256 round, address juror, uint256 ruling) internal pure returns (bytes32) {
        return keccak256(abi.encodePacked(id, round, juror, ruling, SALT));
    }
 
    function _roundJurors(uint256 id, uint256 round) internal view returns (address[] memory js) {
        (, , , , , , , js) = court.getRound(id, round);
    }
 
    function _stakeMany(uint160 n) internal {
        for (uint160 i = 1; i <= n; i++) _stake(address(uint160(0x1000) + i), STAKE);
    }
 
    /// Everyone drawn in `round` commits+reveals `ruling`; leaves the clock inside that round's appeal window.
    function _voteAll(uint256 id, uint256 round, uint256 ruling) internal {
        address[] memory js = _roundJurors(id, round);
        for (uint256 i; i < js.length; i++) {
            vm.prank(js[i]);
            court.commitVote(id, _hashR(id, round, js[i], ruling));
        }
        (, , uint256 cd, uint256 rd, , , , ) = court.getRound(id, round);
        vm.warp(cd + 1);
        for (uint256 i; i < js.length; i++) {
            vm.prank(js[i]);
            court.revealVote(id, ruling, SALT);
        }
        vm.warp(rd + 1);
    }
 
    function _appeal(uint256 id, uint256 value) internal {
        court.appeal{value: value}(id, "");
    }
 
    function _sumRewards(uint256 from, uint256 to) internal view returns (uint256 total) {
        for (uint256 i = from; i <= to; i++) total += court.ethRewards(address(uint160(0x1000) + uint160(i)));
    }
 
    function test_NoRevealsSendsFeeAndSlashedTokensToTreasury() public {
        _threeJurors();
        uint256 id = _newDispute();
        _toExecutionPhase(id);
        court.executeRuling(id);
 
        assertEq(court.treasuryEth(), FEE, "fee must not be stranded");
        assertEq(court.treasuryTokens(), 3 * 20 ether, "slashed tokens must not be stranded");
        uint256 beforeBal = address(this).balance;
        court.withdrawTreasury(payable(address(this)));
        assertEq(address(this).balance - beforeBal, FEE);
        assertEq(address(court).balance, 0);
    }
 
    function test_TieDoesNotSlashRevealers() public {
        _threeJurors();
        uint256 id = _newDispute();
        address[] memory js = _drawn(id);
        vm.prank(js[0]); court.commitVote(id, _hash(id, js[0], 1, SALT));
        vm.prank(js[1]); court.commitVote(id, _hash(id, js[1], 2, SALT));
        _toRevealPhase(id);
        _reveal(id, js[0], 1);
        _reveal(id, js[1], 2);
        _toExecutionPhase(id);
        court.executeRuling(id);
 
        assertEq(arb.lastRuling(), 3);
        assertEq(court.stakedBalance(js[0]) >= STAKE, true, "revealer slashed for voting inside a tie");
        assertEq(court.stakedBalance(js[1]) >= STAKE, true, "revealer slashed for voting inside a tie");
        assertEq(court.stakedBalance(js[2]), STAKE - 20 ether, "non-revealer must be slashed");
        assertEq(court.ethRewards(js[0]) + court.ethRewards(js[1]), FEE - (FEE % 2), "fee split between the two revealers");
    }
 
    function test_UnanimousVoteForThreeIsNotReportedAsTied() public {
        _threeJurors();
        uint256 id = arb.raise{value: FEE}(court, 3);
        _voteAll(id, 0, 3);
        vm.warp(block.timestamp + APPEAL + 1);
        vm.expectEmit(true, false, false, true);
        emit JurorCourt.RulingFinalized(id, 3, false);
        court.executeRuling(id);
    }
 
    function test_MinorityAndNonRevealersAreSlashedAndMajorityIsPaid() public {
        _threeJurors();
        uint256 id = arb.raise{value: FEE}(court, 3);
        address[] memory js = _drawn(id);
        vm.prank(js[0]); court.commitVote(id, _hash(id, js[0], 1, SALT));
        vm.prank(js[1]); court.commitVote(id, _hash(id, js[1], 1, SALT));
        vm.prank(js[2]); court.commitVote(id, _hash(id, js[2], 2, SALT));
        _toRevealPhase(id);
        _reveal(id, js[0], 1); _reveal(id, js[1], 1); _reveal(id, js[2], 2);
        _toExecutionPhase(id);
        court.executeRuling(id);
 
        assertEq(arb.lastRuling(), 1);
        assertEq(court.stakedBalance(js[2]), STAKE - 20 ether, "minority voter slashed");
        assertEq(court.stakedBalance(js[0]), STAKE + 10 ether, "slashed tokens shared by the majority");
        assertEq(court.ethRewards(js[0]), FEE / 2);
        // the slashed juror dropped below MIN_STAKE and left the pool
        assertFalse(court.inPool(js[2]));
    }
 
    function test_AppealDoublesFeeAndJury_OneSidedDeposit() public {
        _stakeMany(8);
        uint256 id = _newDispute();
        _voteAll(id, 0, 1);
 
        assertEq(court.getAppealCost(id), 2 * FEE);
        vm.expectRevert("Incorrect appeal fee");
        _appeal(id, FEE);
 
        _appeal(id, 2 * FEE);
 
        (uint256 jurorCount, uint256 fee, , , , , , address[] memory js) = court.getRound(id, 1);
        assertEq(jurorCount, 7, "jury grows 3 -> 7");
        assertEq(js.length, 7);
        assertEq(_distinct(js).length, 7, "no juror twice in a round");
        assertEq(fee, 2 * FEE, "round fee doubles");
        (, , uint256 cur, , bool closed) = court.getDispute(id);
        assertEq(cur, 1);
        assertFalse(closed);
        assertEq(arb.ruleCalls(), 0, "ruling is not delivered while an appeal is running");
    }
 
    function test_AppealOnlyInsideTheWindow() public {
        _stakeMany(8);
        uint256 id = _newDispute();
        vm.expectRevert("Reveal phase active");
        _appeal(id, 2 * FEE);
 
        _voteAll(id, 0, 1);
        vm.warp(block.timestamp + APPEAL + 1);
        vm.expectRevert("Appeal window expired");
        _appeal(id, 2 * FEE);
    }
 
    function test_AppealedRoundSettlesAgainstTheFinalRulingAndConservesFunds() public {
        _stakeMany(8);
        uint256 totalTokensStaked = 8 * STAKE;
        uint256 id = _newDispute();
        _voteAll(id, 0, 1);                 // round 0 says 1
        _appeal(id, 2 * FEE);
        _voteAll(id, 1, 2);                 // round 1 overturns to 2
        vm.warp(block.timestamp + APPEAL + 1);
        court.executeRuling(id);
 
        assertEq(arb.lastRuling(), 2);
        // Round 0 jurors were incoherent with the final ruling -> slashed; round 1 jurors are coherent.
        // Round 0 had no coherent juror: its fee and slashed tokens go to the treasury, not into the void.
        assertGe(court.treasuryEth(), FEE);
        assertLt(court.treasuryEth(), FEE + 7, "only rounding dust on top of round 0's fee");
        assertEq(address(court).balance, court.treasuryEth() + _sumRewards(1, 8), "ETH conserved");
        uint256 staked;
        for (uint256 i = 1; i <= 8; i++) staked += court.stakedBalance(address(uint160(0x1000) + uint160(i)));
        assertEq(staked + court.treasuryTokens(), totalTokensStaked, "JURY conserved");
        assertEq(_sumRewards(1, 8) + court.treasuryEth(), 3 * FEE, "every wei of both rounds' fees is accounted for");
    }
 
    function test_NoAppealsAfterTheLastRound() public {
        _stakeMany(31);
        uint256 id = _newDispute();
        for (uint256 r; r < 3; r++) {
            _voteAll(id, r, 1);
            _appeal(id, FEE << (r + 1));
        }
        (uint256 jurorCount, , , , , , , ) = court.getRound(id, 3);
        assertEq(jurorCount, 31);
        _voteAll(id, 3, 1);
        vm.expectRevert("Final round: no further appeals");
        _appeal(id, FEE << 4);
        court.executeRuling(id);                 // no appeal window on the last round
        assertEq(arb.lastRuling(), 1);
    }
 
    function test_PhaseKeeperEmitsAndSlashesUnrevealed() public {
        _threeJurors();
        uint256 id = _newDispute();
        (, , uint256 cd, uint256 rd, , , , ) = court.getRound(id, 0);
 
        vm.expectRevert("No phase change");
        court.executePhaseTransition(id);
 
        vm.warp(cd + 1);
        vm.expectEmit(true, true, false, true);
        emit JurorCourt.PhaseChanged(id, 0, JurorCourt.Phase.Reveal, rd);
        court.executePhaseTransition(id);
 
        vm.warp(rd + 1);
        address juror = _drawn(id)[0];
        vm.expectEmit(true, true, true, true);
        emit JurorCourt.JurorSlashed(id, 0, juror, 20 ether);
        court.executePhaseTransition(id);          // Reveal -> Appeal slashes non-revealers
        assertEq(court.stakedBalance(juror), STAKE - 20 ether);
 
        court.slashUnrevealedJurors(id);           // idempotent
        assertEq(court.stakedBalance(juror), STAKE - 20 ether);
    }
 
    function test_UnknownDisputeReverts() public {
        vm.warp(block.timestamp + 10 days);
        vm.expectRevert("Dispute does not exist");
        court.executeRuling(42);
    }
 
    receive() external payable {}
}
 