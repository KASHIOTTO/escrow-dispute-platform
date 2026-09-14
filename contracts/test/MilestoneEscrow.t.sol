// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "forge-std/Test.sol";
import "../src/MilestoneEscrow.sol";

contract MilestoneEscrowTest is Test {
    MilestoneEscrow escrow;

    function setUp() public {
        escrow = new MilestoneEscrow();
    }

    function test_CreateAgreement() public {
        uint256 id = escrow.createAgreement(payable(address(0x1)), address(0x2), "");
        assertEq(id, 1);
    }
}