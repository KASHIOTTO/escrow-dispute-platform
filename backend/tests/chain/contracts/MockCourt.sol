// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IArbitrator, IArbitrable} from "escrow-src/interfaces/IArbitrator.sol";

/// @notice Built by backend/tests/chain/build.py (remaps escrow-src/ to contracts/src/).
/// Backend test double for the Arbitrator: implements the surface the indexer and keepers rely on
/// (docs/court-integration.md) with a fixed juror pool instead of stake-weighted sortition and no token economics.
/// Phases: Waiting(evidence) -> Commit -> Reveal -> Appeal -> Resolved, each ended by executePhaseTransition()
/// once its deadline has passed (the keepers call it). Appeals start a new round.
contract MockCourt is IArbitrator {
    enum Phase { Waiting, Commit, Reveal, Appeal, Resolved }

    struct DisputeData {
        IArbitrable arbitrable;
        Phase phase;
        uint256 round;
        uint256 deadline;
        uint256 ruling;
    }

    event PhaseChanged(uint256 indexed disputeId, uint256 indexed round, uint8 phase, uint256 deadline);
    event RoundStarted(uint256 indexed disputeId, uint256 indexed round, uint256 jurorCount,
                       uint256 commitDeadline, uint256 revealDeadline);
    event JurorDrawn(uint256 indexed disputeId, uint256 indexed round, address indexed juror, uint256 votes);
    event VoteCommitted(uint256 indexed disputeId, uint256 indexed round, address indexed juror);
    event VoteRevealed(uint256 indexed disputeId, uint256 indexed round, address indexed juror, uint256 choice);
    event JurorSlashed(uint256 indexed disputeId, uint256 indexed round, address indexed juror, uint256 amount);

    uint256 public immutable fee;
    uint256 public immutable evidencePeriod;
    uint256 public immutable commitPeriod;
    uint256 public immutable revealPeriod;
    uint256 public immutable appealPeriod;
    uint256 public disputeCount;
    uint256 public transitionCalls;

    address[] internal pool;
    uint256[] internal poolVotes;
    mapping(uint256 => DisputeData) public disputes;
    mapping(uint256 => mapping(uint256 => address[])) internal jurorsOf;
    mapping(uint256 => mapping(uint256 => mapping(address => uint256))) public votesOf;
    mapping(uint256 => mapping(uint256 => mapping(address => bytes32))) public commitOf;
    mapping(uint256 => mapping(uint256 => mapping(address => bool))) public revealedOf;
    mapping(uint256 => mapping(uint256 => mapping(address => bool))) public slashedOf;
    mapping(uint256 => mapping(uint256 => mapping(uint256 => uint256))) public tally;
    mapping(uint256 => mapping(uint256 => uint256)) public revealDeadlineOf;

    constructor(uint256 _fee, uint256 _evidence, uint256 _commit, uint256 _reveal, uint256 _appeal) {
        fee = _fee;
        evidencePeriod = _evidence;
        commitPeriod = _commit;
        revealPeriod = _reveal;
        appealPeriod = _appeal;
    }

    function setJurorPool(address[] calldata jurors, uint256[] calldata votes) external {
        require(jurors.length == votes.length && jurors.length > 0, "Bad pool");
        pool = jurors;
        poolVotes = votes;
    }

    function arbitrationCost(bytes calldata) external view override returns (uint256) {
        return fee;
    }

    function createDispute(uint256, bytes calldata) external payable override returns (uint256 disputeId) {
        require(msg.value >= fee, "Fee too low");
        disputeId = ++disputeCount;
        DisputeData storage d = disputes[disputeId];
        d.arbitrable = IArbitrable(msg.sender);
        _enter(disputeId, d, Phase.Waiting, block.timestamp + evidencePeriod);
    }

    function currentPhase(uint256 disputeId) external view returns (uint8 phase, uint256 round, uint256 deadline) {
        DisputeData storage d = disputes[disputeId];
        return (uint8(d.phase), d.round, d.deadline);
    }

    function executePhaseTransition(uint256 disputeId) external {
        DisputeData storage d = disputes[disputeId];
        require(address(d.arbitrable) != address(0), "Unknown dispute");
        require(d.phase != Phase.Resolved, "Already resolved");
        require(block.timestamp >= d.deadline, "Phase not over");
        transitionCalls++;
        uint256 r = d.round;
        if (d.phase == Phase.Waiting) {
            uint256 total;
            for (uint256 i = 0; i < pool.length; i++) {
                jurorsOf[disputeId][r].push(pool[i]);
                votesOf[disputeId][r][pool[i]] = poolVotes[i];
                total += poolVotes[i];
                emit JurorDrawn(disputeId, r, pool[i], poolVotes[i]);
            }
            uint256 commitDeadline = block.timestamp + commitPeriod;
            revealDeadlineOf[disputeId][r] = commitDeadline + revealPeriod;
            emit RoundStarted(disputeId, r, total, commitDeadline, commitDeadline + revealPeriod);
            _enter(disputeId, d, Phase.Commit, commitDeadline);
        } else if (d.phase == Phase.Commit) {
            _enter(disputeId, d, Phase.Reveal, revealDeadlineOf[disputeId][r]);
        } else if (d.phase == Phase.Reveal) {
            uint256 best = 3; // no votes or a tie: split
            uint256 bestVotes;
            bool tie;
            for (uint256 choice = 1; choice <= 3; choice++) {
                uint256 v = tally[disputeId][r][choice];
                if (v > bestVotes) { best = choice; bestVotes = v; tie = false; }
                else if (v == bestVotes && v > 0) { tie = true; }
            }
            d.ruling = tie ? 3 : best;
            _enter(disputeId, d, Phase.Appeal, block.timestamp + appealPeriod);
        } else {
            _enter(disputeId, d, Phase.Resolved, 0);
            d.arbitrable.rule(disputeId, d.ruling);
        }
    }

    function commitVote(uint256 disputeId, bytes32 commitment) external {
        DisputeData storage d = disputes[disputeId];
        require(d.phase == Phase.Commit && block.timestamp < d.deadline, "Not in commit phase");
        require(votesOf[disputeId][d.round][msg.sender] > 0, "Not drawn");
        require(commitOf[disputeId][d.round][msg.sender] == bytes32(0), "Already committed");
        commitOf[disputeId][d.round][msg.sender] = commitment;
        emit VoteCommitted(disputeId, d.round, msg.sender);
    }

    function revealVote(uint256 disputeId, uint256 choice, bytes32 salt) external {
        DisputeData storage d = disputes[disputeId];
        uint256 r = d.round;
        require(d.phase == Phase.Reveal && block.timestamp < d.deadline, "Not in reveal phase");
        require(!revealedOf[disputeId][r][msg.sender], "Already revealed");
        require(keccak256(abi.encodePacked(choice, salt)) == commitOf[disputeId][r][msg.sender], "Commit mismatch");
        revealedOf[disputeId][r][msg.sender] = true;
        tally[disputeId][r][choice] += votesOf[disputeId][r][msg.sender];
        emit VoteRevealed(disputeId, r, msg.sender, choice);
    }

    /// Slashes every juror of the latest round whose reveal window closed without a reveal (keeper target).
    function slashUnrevealedJurors(uint256 disputeId) external {
        DisputeData storage d = disputes[disputeId];
        uint256 r = d.round;
        require(revealDeadlineOf[disputeId][r] != 0 && block.timestamp >= revealDeadlineOf[disputeId][r],
                "Reveal phase not over");
        uint256 slashed;
        address[] storage jurors = jurorsOf[disputeId][r];
        for (uint256 i = 0; i < jurors.length; i++) {
            address j = jurors[i];
            if (!revealedOf[disputeId][r][j] && !slashedOf[disputeId][r][j]) {
                slashedOf[disputeId][r][j] = true;
                slashed++;
                emit JurorSlashed(disputeId, r, j, votesOf[disputeId][r][j] * 1 ether);
            }
        }
        require(slashed > 0, "Nothing to slash");
    }

    function appeal(uint256 disputeId, bytes calldata) external payable override {
        DisputeData storage d = disputes[disputeId];
        require(d.phase == Phase.Appeal && block.timestamp < d.deadline, "Not appealable");
        require(msg.value >= fee * (2 ** (d.round + 1)), "Appeal fee too low");
        d.round += 1;
        _enter(disputeId, d, Phase.Waiting, block.timestamp + evidencePeriod);
    }

    function _enter(uint256 disputeId, DisputeData storage d, Phase phase, uint256 deadline) internal {
        d.phase = phase;
        d.deadline = deadline;
        emit PhaseChanged(disputeId, d.round, uint8(phase), deadline);
    }
}