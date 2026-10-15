// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "forge-std/Test.sol";
import "../src/MilestoneEscrow.sol";

contract MilestoneEscrowTest is Test {
    MilestoneEscrow escrow;
    address payable client = payable(address(0x1));
    address payable contractor = payable(address(0x2));
    address arbitrator = address(0x3);

    event AgreementCreated(
        uint256 indexed agreementId, address indexed client, address indexed contractor, address arbitrator
    );
    event MilestoneSubmitted(uint256 indexed agreementId, uint256 indexed milestoneId, bytes32 ipfsHash);

    function setUp() public {
        escrow = new MilestoneEscrow();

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
}
