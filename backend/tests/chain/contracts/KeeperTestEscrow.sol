// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {MilestoneEscrow} from "escrow-src/MilestoneEscrow.sol";

/// @notice Backend test double: the real MilestoneEscrow plus the keeper hook the spec names
/// (MilestoneEscrow.executeDefaultSettlement). Reference behaviour: every milestone of the agreement that is still
/// Deposited after its deadline (the contractor never delivered) is refunded to the client. Anyone may call it.
contract KeeperTestEscrow is MilestoneEscrow {
    function executeDefaultSettlement(uint256 _agreementId) external nonReentrant {
        ContractAgreement storage ag = agreements[_agreementId];
        uint256 settled;
        for (uint256 i = 1; i <= ag.milestoneCount; i++) {
            Milestone storage m = ag.milestones[i];
            if (m.state == MilestoneState.Deposited && block.timestamp > m.deadline) {
                m.state = MilestoneState.Refunded;
                settled++;
                emit MilestoneRefunded(_agreementId, i, m.amount);
                (bool ok, ) = ag.client.call{value: m.amount}("");
                require(ok, "Refund failed");
            }
        }
        require(settled > 0, "Nothing to settle");
    }
}