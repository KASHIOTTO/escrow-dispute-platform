// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

interface IArbitrator {
    enum DisputeStatus { Waiting, Commit, Reveal, Resolved }

    function createDispute(
        uint256 _choices,
        bytes calldata _extraData
    ) external payable returns (uint256 disputeID);

    function arbitrationCost(
        bytes calldata _extraData
    ) external view returns (uint256 fee);

    function appeal(
        uint256 _disputeID,
        bytes calldata _extraData
    ) external payable;
}

interface IArbitrable {
    function rule(
        uint256 _disputeID,
        uint256 _ruling
    ) external;
}