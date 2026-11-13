// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "forge-std/Script.sol";
import "../src/MilestoneEscrow.sol";
import "../src/JurorCourt.sol";

/// @notice Deploys the whole on-chain system in a fixed order, so addresses on a fresh Anvil node are deterministic:
///         nonce 0  MilestoneEscrow   0x5FbDB2315678afecb367f032d93F642f64180aa3
///         nonce 1  JuryToken         0xe7f1725E7734CE288F8367e1Bb143E90bb3F0512
///         nonce 2+ JurorCourt x N    (one court per category group; see backend/app/marketplace/courts.py)
/// Usage: forge script script/Deploy.s.sol:Deploy --rpc-url $RPC_URL --private-key $DEPLOYER_PRIVATE_KEY --broadcast
/// Tunables (env): ESCROW_REVIEW_PERIOD_SECONDS, COURT_COUNT, COURT_FEE_WEI, COURT_COMMIT_SECONDS,
///                 COURT_REVEAL_SECONDS, COURT_APPEAL_SECONDS
contract Deploy is Script {
    function run() external returns (MilestoneEscrow escrow, JuryToken token, JurorCourt[] memory courts) {
        uint256 reviewPeriod = vm.envOr("ESCROW_REVIEW_PERIOD_SECONDS", uint256(3 days));
        uint256 courtCount = vm.envOr("COURT_COUNT", uint256(5));
        uint256 fee = vm.envOr("COURT_FEE_WEI", uint256(0.01 ether));
        uint256 commitSeconds = vm.envOr("COURT_COMMIT_SECONDS", uint256(180));
        uint256 revealSeconds = vm.envOr("COURT_REVEAL_SECONDS", uint256(180));
        uint256 appealSeconds = vm.envOr("COURT_APPEAL_SECONDS", uint256(120));

        vm.startBroadcast();
        escrow = new MilestoneEscrow(reviewPeriod);
        token = new JuryToken();
        courts = new JurorCourt[](courtCount);
        for (uint256 i = 0; i < courtCount; i++) {
            courts[i] = new JurorCourt(address(token), fee, commitSeconds, revealSeconds, appealSeconds);
        }
        vm.stopBroadcast();

        console.log("MilestoneEscrow deployed at:", address(escrow));
        console.log("JuryToken deployed at:", address(token));
        for (uint256 i = 0; i < courtCount; i++) {
            console.log("JurorCourt deployed at:", address(courts[i]));
        }
    }
}
