// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "forge-std/Script.sol";
import "../src/MilestoneEscrow.sol";

/// @notice Deploys MilestoneEscrow.
/// Usage: forge script script/Deploy.s.sol:Deploy --rpc-url $RPC_URL --private-key $DEPLOYER_PRIVATE_KEY --broadcast
/// On a fresh Anvil node, the first deployment from Anvil account #0 lands at
/// 0x5FbDB2315678afecb367f032d93F642f64180aa3 (the default in .env.example).
contract Deploy is Script {
    function run() external returns (MilestoneEscrow escrow) {
        vm.startBroadcast();
        escrow = new MilestoneEscrow();
        vm.stopBroadcast();
        console.log("MilestoneEscrow deployed at:", address(escrow));
    }
}
