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

    // helpers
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
        (, , uint256 roundIndex, , ) = court.getDispute(id);
        (, , , , , , , jurors) = court.getRound(id, roundIndex);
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

    function _hash(uint256 id, uint256 roundIndex, address juror, uint256 ruling, bytes32 salt) internal pure returns (bytes32) {
        return keccak256(abi.encodePacked(id, roundIndex, juror, ruling, salt));
    }

    function _disputeWithJurors(uint256 minDistinct) internal returns (uint256 id, address[] memory js) {
        for (uint256 i; i < 15; i++) {
            id = _newDispute();
            js = _distinct(_drawn(id));
            if (js.length >= minDistinct) return (id, js);
        }
        revert("could not draw enough distinct jurors");
    }

    function _commit(uint256 id, address juror, uint256 ruling) internal {
        (, , uint256 roundIndex, , ) = court.getDispute(id);
        vm.prank(juror);
        court.commitVote(id, _hash(id, roundIndex, juror, ruling, SALT));
    }

    function _reveal(uint256 id, address juror, uint256 ruling) internal {
        vm.prank(juror);
        court.revealVote(id, ruling, SALT);
    }

    function _toRevealPhase(uint256 id) internal {
        (, , uint256 roundIndex, , ) = court.getDispute(id);
        (, , uint256 commitDeadline, , , , , ) = court.getRound(id, roundIndex);
        vm.warp(commitDeadline + 1);
    }

    function _toAppealPhase(uint256 id) internal {
        (, , uint256 roundIndex, , ) = court.getDispute(id);
        (, , , uint256 revealDeadline, , , , ) = court.getRound(id, roundIndex);
        vm.warp(revealDeadline + 1);
    }

    function _toExecutionPhase(uint256 id) internal {
        (, , uint256 roundIndex, , ) = court.getDispute(id);
        (, , , , uint256 appealDeadline, , , ) = court.getRound(id, roundIndex);
        vm.warp(appealDeadline + 1);
    }

    // Baseline

    function test_Majority_Ruling_To_Arbitrable() public {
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

    function test_No_Reveals_Defaults() public {
        _threeJurors();
        uint256 id = _newDispute();
        _toExecutionPhase(id);

        court.executeRuling(id);

        assertEq(arb.lastRuling(), 3);
    }

    function test_Execute_Ruling_Twice() public {
        _threeJurors();
        uint256 id = _newDispute();
        _toExecutionPhase(id);
        court.executeRuling(id);

        vm.expectRevert("Dispute already closed");
        court.executeRuling(id);
        assertEq(arb.ruleCalls(), 1);
    }

    function test_Only_Drawn_Jurors_Commit() public {
        _threeJurors();
        _stake(d, STAKE);
        uint256 id = _newDispute();
        address outsider = address(0xBEEF);

        vm.prank(outsider);
        vm.expectRevert("Not a drawn juror");
        court.commitVote(id, bytes32(uint256(1)));
    }

    function test_Deadlines_Enforced() public {
        _threeJurors();
        uint256 id = _newDispute();
        address juror = _drawn(id)[0];
        _commit(id, juror, 1);

        vm.expectRevert("Commit phase active"); // cannot reveal during commit
        _reveal(id, juror, 1);

        _toRevealPhase(id);

        // Prepare commit hash beforehand
        bytes32 h = _hash(id, 1, juror, 1, SALT);
        vm.prank(juror);
        vm.expectRevert("Commit phase ended"); // cannot commit during reveal
        court.commitVote(id, h);

        vm.expectRevert("Reveal phase active"); // cannot execute before reveal ends
        court.executeRuling(id);
    }


    // Suspected problems

    // Test jury mint limit, so who can be a jury
    function test_Only_Authorized_Mint_JuryTokens() public {
        vm.prank(address(0xBAD));
        vm.expectRevert();
        token.mint(address(0xBAD), 1_000_000_000 ether);
    }

    // stake(1) should not make you eligible for jury duty
    function test_Tiny_Stake_Cannot_Join() public {
        _threeJurors();
        _stake(d, 1);

        vm.expectRevert();
        court.jurorPool(3);
    }

    // Dropping below the minimum removes you from the pool. topping back up should restore you
    function test_Rejoin_By_Restaking() public {
        _threeJurors();
        _stake(d, STAKE);
        vm.prank(d);
        court.unstake(50 ether); // 50 < : removed from the pool
        _stake(d, 100 ether); // then 150 >= MIN_STAKE

        assertEq(court.jurorPool(3), d, "d should be back in the pool");
    }

    // One juror must not sit twice on the same case
    function test_Never_Pick_Juror_Twice() public {
        _threeJurors();
        for (uint256 i; i < 20; i++) {
            uint256 id = _newDispute();
            assertEq(_distinct(_drawn(id)).length, 3, "same juror drawn more than once");
        }
    }

    // Juror sitting should be stake weighted
    function test_Draw_Favours_Larger() public {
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
        // Uniform drawing gives about 36 of 60. stake-weighted drawing gives about 59 of 60.
        assertGe(hits, 50, "heavy staker is not drawn noticeably more often");
    }

    // Hashes are public during the commit phase, so a copied hash must be useless.
    function test_Copied_Hash_Cannot_Reveal() public {
        _threeJurors();
        (uint256 id, address[] memory js) = _disputeWithJurors(2);
        address original = js[0];
        address copycat = js[1];

        _commit(id, original, 1);
        vm.prank(copycat);
        court.commitVote(id, _hash(id, 1, original, 1, SALT)); // copies the other juror's hash

        _toRevealPhase(id);
        _reveal(id, original, 1); // original reveals ruling + salt
        vm.expectRevert("Commit mismatch"); // the copycat must not be able to reuse them
        _reveal(id, copycat, 1);
    }

    // A juror must not be able to withdraw the stake that is meant to be at risk
    function test_Juror_Unstaking_Before_Voting() public {
        _threeJurors();
        uint256 id = _newDispute();
        address juror = _drawn(id)[0];

        vm.prank(juror);
        vm.expectRevert("Stake locked in active dispute");
        court.unstake(STAKE);
    }

    // A juror who rejects ETH must not be able to freeze the ruling
    function test_Reverting_Juror_Blocking() public {
        RevertingJuror[3] memory js;
        for (uint256 i; i < 3; i++) {
            js[i] = new RevertingJuror();
            token.transfer(address(js[i]), STAKE);
            js[i].stake(token, court, STAKE);
        }
        uint256 id = _newDispute();
        RevertingJuror winner = RevertingJuror(payable(_drawn(id)[0]));

        winner.commit(court, id, _hash(id, 1, address(winner), 1, SALT));
        _toRevealPhase(id);
        winner.reveal(court, id, 1, SALT);
        _toExecutionPhase(id);

        court.executeRuling(id);
        assertEq(arb.lastRuling(), 1);
    }

    // Tokens slashed from non-revealers should reach the jurors who voted with the majority.
    function test_Slashed_Stake_Paid() public {
        _threeJurors();
        (uint256 id, address[] memory js) = _disputeWithJurors(2);
        address winner = js[0];

        _commit(id, winner, 1);
        _toRevealPhase(id);
        _reveal(id, winner, 1);
        uint256 before = court.stakedBalance(winner);
        _toExecutionPhase(id);
        court.executeRuling(id);

        assertGt(court.stakedBalance(winner), before, "slashed tokens were not redistributed");
    }

    // Multi-tier appeal doubles jury size and fee
    function test_Appeal_Doubles() public {
        _threeJurors();
        _stake(d, STAKE);
        _stake(e, STAKE);
        _stake(address(0xA6), STAKE); // total jurors in pool

        uint256 id = _newDispute();
        _toAppealPhase(id); // Warps to revealDeadline + 1

        uint256 appealCost = court.getAppealCost(id);
        assertEq(appealCost, FEE * 2, "Appeal cost should double");

        court.appeal{value: appealCost}(id, "");

        (, , uint256 currentRound, , ) = court.getDispute(id);
        assertEq(currentRound, 2, "Dispute should advance to round 2");

        (uint256 jurorCount, , , , , , , address[] memory drawnRound2) = court.getRound(id, 2);
        assertEq(jurorCount, 6, "Jury size should double to 6");
        assertEq(drawnRound2.length, 6);
    }
}