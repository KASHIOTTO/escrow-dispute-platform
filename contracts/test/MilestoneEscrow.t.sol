// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "forge-std/Test.sol";
import "../src/MilestoneEscrow.sol";

contract MilestoneEscrowTest is Test {
    MilestoneEscrow escrow;
    address payable client = payable(address(0x1));
    address payable contractor = payable(address(0x2));
    address arbitrator = address(0x3);

    function setUp() public {
        escrow = new MilestoneEscrow();

        vm.deal(client, 100 ether);
    }

    function test_CreateAgreement() public {
        vm.prank(client);
        uint256 id = escrow.createAgreement(contractor, arbitrator, "");
        assertEq(id, 1);
    }

    function test_HappyPath_DepositToApprove() public {
        vm.prank(client);
        uint256 agId = escrow.createAgreement(contractor, arbitrator, "");

        vm.prank(client);
        escrow.depositMilestone{value: 1 ether}(agId, 1, block.timestamp + 7 days);

        bytes32 mockHash = keccak256("mock_deliverable");
        vm.prank(contractor);
        escrow.submitMilestone(agId, 1, mockHash);

        uint256 contractorBalanceBefore = contractor.balance;

        vm.prank(client);
        escrow.approveMilestone(agId, 1);

        uint256 contractorBalanceAfter = contractor.balance;

        assertEq(contractorBalanceAfter - contractorBalanceBefore, 1 ether);
    }

    function test_AccessControl_Reverts() public {
        vm.prank(client);
        uint256 agId = escrow.createAgreement(contractor, arbitrator, "");

        vm.prank(client);
        escrow.depositMilestone{value: 1 ether}(agId, 1, block.timestamp + 7 days);

        vm.prank(client);
        vm.expectRevert("Only contractor can submit");
        escrow.submitMilestone(agId, 1, keccak256("hash"));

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
        escrow.depositMilestone{value: depositAmount}(agId, 1, block.timestamp + 7 days);

        vm.prank(contractor);
        escrow.submitMilestone(agId, 1, keccak256("fuzz"));

        uint256 contractorBalancePre = contractor.balance;

        vm.prank(client);
        escrow.approveMilestone(agId, 1);

        assertEq(contractor.balance - contractorBalancePre, depositAmount);
    }
}