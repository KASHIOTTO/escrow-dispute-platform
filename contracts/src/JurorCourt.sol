// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "./interfaces/IArbitrator.sol";
import "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import "@openzeppelin/contracts/token/ERC20/ERC20.sol";
import "@openzeppelin/contracts/access/Ownable.sol";

// ERC-20 token for juror staking with owner-only minting
contract JuryToken is ERC20, Ownable {
    constructor() ERC20("Jury Staking Token", "JURY") Ownable(msg.sender) {
        _mint(msg.sender, 1_000_000 * 10**18);
    }

    function mint(address to, uint256 amount) external onlyOwner {
        _mint(to, amount);
    }
}

// Multi tier commit-reveal arbitrator with doubling fees & stake-weighted drawing
contract JurorCourt is IArbitrator, ReentrancyGuard {
    enum Phase { Commit, Reveal, Appeal, Execution, Closed }

    struct Round {
        uint256 roundIndex;
        uint256 jurorCount;
        uint256 fee;
        uint256 commitDeadline;
        uint256 revealDeadline;
        uint256 appealDeadline;
        Phase phase;
        uint256 tentativeRuling;
        address[] drawnJurors;
        mapping(address => bytes32) commits;
        mapping(address => uint256) votes; // 0 = unrevealed, 1..choices = vote
        mapping(uint256 => uint256) voteCounts;
        bool appealed;
    }

    struct DisputeRecord {
        IArbitrable arbitrable;
        uint256 choices;
        uint256 currentRound;
        uint256 finalRuling;
        bool closed;
        mapping(uint256 => Round) rounds;
    }

    JuryToken public immutable juryToken;
    uint256 public immutable baseArbitrationFee;
    uint256 public immutable commitDuration;
    uint256 public immutable revealDuration;
    uint256 public immutable appealDuration;

    uint256 public constant BASE_JUROR_COUNT = 3;
    uint256 public constant MIN_STAKE = 100 * 10**18;
    uint256 public constant SLASH_AMOUNT = 20 * 10**18;

    uint256 public disputeCount;
    mapping(uint256 => DisputeRecord) private disputes;

    mapping(address => uint256) public stakedBalance;
    mapping(address => uint256) public activeDisputeCount;
    mapping(address => uint256) public ethRewards;

    address[] public jurorPool;
    mapping(address => uint256) private jurorPoolIndex;
    mapping(address => bool) public inPool;

    // Indexer events
    event JurorStaked(address indexed juror, uint256 amount, uint256 totalStaked);
    event JurorUnstaked(address indexed juror, uint256 amount, uint256 remainingStaked);
    event DisputeCreated(uint256 indexed disputeID, address indexed arbitrable, uint256 fee);
    event JurorsDrawn(uint256 indexed disputeID, uint256 indexed roundIndex, address[] drawnJurors, uint256 commitDeadline, uint256 revealDeadline);
    event VoteCommitted(uint256 indexed disputeID, uint256 indexed roundIndex, address indexed juror, bytes32 commitHash);
    event VoteRevealed(uint256 indexed disputeID, uint256 indexed roundIndex, address indexed juror, uint256 ruling);
    event DisputeAppealed(uint256 indexed disputeID, uint256 indexed newRoundIndex, uint256 appealFee);
    event RulingFinalized(uint256 indexed disputeID, uint256 winningRuling, bool tied);
    event EthRewardWithdrawn(address indexed juror, uint256 amount);

    constructor(
        address _juryToken,
        uint256 _baseFee,
        uint256 _commitDuration,
        uint256 _revealDuration,
        uint256 _appealDuration
    ) {
        juryToken = JuryToken(_juryToken);
        baseArbitrationFee = _baseFee;
        commitDuration = _commitDuration;
        revealDuration = _revealDuration;
        appealDuration = _appealDuration;
    }


    // Staking & Rewards


    function stake(uint256 amount) external {
        require(amount > 0, "Cannot stake 0");
        juryToken.transferFrom(msg.sender, address(this), amount);

        stakedBalance[msg.sender] += amount;

        if (stakedBalance[msg.sender] >= MIN_STAKE && !inPool[msg.sender]) {
            _addToPool(msg.sender);
        }

        emit JurorStaked(msg.sender, amount, stakedBalance[msg.sender]);
    }

    function unstake(uint256 amount) external {
        require(stakedBalance[msg.sender] >= amount, "Insufficient stake");
        
        uint256 lockedStake = activeDisputeCount[msg.sender] * MIN_STAKE;
        require(stakedBalance[msg.sender] - amount >= lockedStake, "Stake locked in active dispute");

        stakedBalance[msg.sender] -= amount;

        if (stakedBalance[msg.sender] < MIN_STAKE && inPool[msg.sender]) {
            _removeFromPool(msg.sender);
        }

        juryToken.transfer(msg.sender, amount);
        emit JurorUnstaked(msg.sender, amount, stakedBalance[msg.sender]);
    }

    function withdrawEthRewards() external nonReentrant {
        uint256 reward = ethRewards[msg.sender];
        require(reward > 0, "No ETH rewards to withdraw");
        ethRewards[msg.sender] = 0;

        (bool success, ) = payable(msg.sender).call{value: reward}("");
        require(success, "ETH transfer failed");
        emit EthRewardWithdrawn(msg.sender, reward);
    }


    // IArbitrator Interface 


    function arbitrationCost(bytes calldata) external view override returns (uint256) {
        return baseArbitrationFee;
    }

    function getAppealCost(uint256 disputeID) public view returns (uint256) {
        DisputeRecord storage d = disputes[disputeID];
        require(d.currentRound > 0, "Dispute does not exist");
        // Fee doubles each round: baseFee * 2^(currentRound)
        return baseArbitrationFee * (1 << d.currentRound);
    }

    function createDispute(
        uint256 _choices,
        bytes calldata
    ) external payable override returns (uint256 disputeID) {
        require(msg.value == baseArbitrationFee, "Incorrect arbitration fee");
        require(jurorPool.length >= BASE_JUROR_COUNT, "Not enough staked jurors");

        disputeCount++;
        disputeID = disputeCount;

        DisputeRecord storage d = disputes[disputeID];
        d.arbitrable = IArbitrable(msg.sender);
        d.choices = _choices;
        d.currentRound = 1;

        Round storage r = d.rounds[1];
        r.roundIndex = 1;
        r.jurorCount = BASE_JUROR_COUNT;
        r.fee = msg.value;
        r.commitDeadline = block.timestamp + commitDuration;
        r.revealDeadline = r.commitDeadline + revealDuration;
        r.appealDeadline = r.revealDeadline + appealDuration;
        r.phase = Phase.Commit;

        _drawJurorsWeighted(disputeID, 1, BASE_JUROR_COUNT);

        emit DisputeCreated(disputeID, msg.sender, msg.value);
        emit JurorsDrawn(disputeID, 1, r.drawnJurors, r.commitDeadline, r.revealDeadline);
    }

    // appeal: Doubles fee & jury size for the next round
    function appeal(uint256 disputeID, bytes calldata) external payable override nonReentrant {
        DisputeRecord storage d = disputes[disputeID];
        require(!d.closed, "Dispute already closed");

        uint256 currentRoundIndex = d.currentRound;
        Round storage currentR = d.rounds[currentRoundIndex];

        require(block.timestamp > currentR.revealDeadline, "Reveal phase active");
        require(block.timestamp <= currentR.appealDeadline, "Appeal window expired");
        require(!currentR.appealed, "Round already appealed");

        uint256 requiredFee = getAppealCost(disputeID);
        require(msg.value == requiredFee, "Incorrect appeal fee");

        currentR.appealed = true;
        currentR.phase = Phase.Appeal;

        // Tally tentative ruling for the round being appealed
        currentR.tentativeRuling = _calculateWinner(disputeID, currentRoundIndex);

        // Advance round
        uint256 nextRoundIndex = currentRoundIndex + 1;
        d.currentRound = nextRoundIndex;

        // Next round parameters: jury size doubles, fee doubles
        uint256 nextJurorCount = BASE_JUROR_COUNT * (1 << (nextRoundIndex - 1));
        require(jurorPool.length >= nextJurorCount, "Not enough jurors for expanded jury pool");

        Round storage nextR = d.rounds[nextRoundIndex];
        nextR.roundIndex = nextRoundIndex;
        nextR.jurorCount = nextJurorCount;
        nextR.fee = msg.value;
        nextR.commitDeadline = block.timestamp + commitDuration;
        nextR.revealDeadline = nextR.commitDeadline + revealDuration;
        nextR.appealDeadline = nextR.revealDeadline + appealDuration;
        nextR.phase = Phase.Commit;

        _drawJurorsWeighted(disputeID, nextRoundIndex, nextJurorCount);

        emit DisputeAppealed(disputeID, nextRoundIndex, requiredFee);
        emit JurorsDrawn(disputeID, nextRoundIndex, nextR.drawnJurors, nextR.commitDeadline, nextR.revealDeadline);
    }


    // Commit-Reveal 


    function commitVote(uint256 disputeID, bytes32 commitHash) external {
        DisputeRecord storage d = disputes[disputeID];
        Round storage r = d.rounds[d.currentRound];

        require(block.timestamp <= r.commitDeadline, "Commit phase ended");
        require(_isDrawn(r, msg.sender), "Not a drawn juror");
        require(r.commits[msg.sender] == bytes32(0), "Vote already committed");

        r.commits[msg.sender] = commitHash;
        emit VoteCommitted(disputeID, d.currentRound, msg.sender, commitHash);
    }

    function revealVote(uint256 disputeID, uint256 ruling, bytes32 salt) external {
        DisputeRecord storage d = disputes[disputeID];
        Round storage r = d.rounds[d.currentRound];

        require(block.timestamp > r.commitDeadline, "Commit phase active");
        require(block.timestamp <= r.revealDeadline, "Reveal phase ended");
        require(ruling >= 1 && ruling <= d.choices, "Invalid ruling choice");
        require(r.votes[msg.sender] == 0, "Already revealed");

        bytes32 expected = keccak256(abi.encodePacked(disputeID, r.roundIndex, msg.sender, ruling, salt));
        require(r.commits[msg.sender] == expected, "Commit mismatch");

        r.votes[msg.sender] = ruling;
        r.voteCounts[ruling]++;

        emit VoteRevealed(disputeID, r.roundIndex, msg.sender, ruling);
    }

    function executeRuling(uint256 disputeID) external nonReentrant {
        DisputeRecord storage d = disputes[disputeID];
        require(!d.closed, "Dispute already closed");

        Round storage r = d.rounds[d.currentRound];
        require(block.timestamp > r.revealDeadline, "Reveal phase active");
        require(block.timestamp > r.appealDeadline, "Appeal window active");

        uint256 finalRuling = _calculateWinner(disputeID, d.currentRound);
        bool tied = (finalRuling == 3);

        d.finalRuling = finalRuling;
        d.closed = true;
        r.phase = Phase.Closed;

        // Distribute rewards & penalties across all rounds
        for (uint256 i = 1; i <= d.currentRound; i++) {
            _distributeRoundRewardsAndPenalties(disputeID, i, finalRuling);
        }

        emit RulingFinalized(disputeID, finalRuling, tied);

        d.arbitrable.rule(disputeID, finalRuling);
    }


    // Fee Distribution


    function _distributeRoundRewardsAndPenalties(uint256 disputeID, uint256 roundIndex, uint256 winningRuling) internal {
        Round storage r = disputes[disputeID].rounds[roundIndex];
        address[] storage drawn = r.drawnJurors;

        uint256 coherentCount = 0;
        uint256 totalCoherentStake = 0;
        uint256 totalSlashed = 0;

        // Phase 1: Identify coherent vs incoherent jurors & apply slash penalties
        for (uint256 i = 0; i < drawn.length; i++) {
            address juror = drawn[i];
            activeDisputeCount[juror]--;

            if (r.votes[juror] == winningRuling) {
                coherentCount++;
                totalCoherentStake += stakedBalance[juror];
            } else {
                // Incoherent or non-revealer: Slash stake
                uint256 slash = stakedBalance[juror] >= SLASH_AMOUNT ? SLASH_AMOUNT : stakedBalance[juror];
                stakedBalance[juror] -= slash;
                totalSlashed += slash;

                if (stakedBalance[juror] < MIN_STAKE && inPool[juror]) {
                    _removeFromPool(juror);
                }
            }
        }

        // Phase 2: Distribute fee pool & stake-proportional slashed JURY tokens
        if (coherentCount > 0) {
            uint256 ethFeePerJuror = r.fee / coherentCount;

            for (uint256 i = 0; i < drawn.length; i++) {
                address juror = drawn[i];
                if (r.votes[juror] == winningRuling) {
                    // Equal share of arbitration ETH fee pool
                    ethRewards[juror] += ethFeePerJuror;

                    // Stake-proportional share of slashed JURY tokens
                    if (totalCoherentStake > 0 && totalSlashed > 0) {
                        uint256 slashedShare = (totalSlashed * stakedBalance[juror]) / totalCoherentStake;
                        stakedBalance[juror] += slashedShare;
                    }

                    if (stakedBalance[juror] >= MIN_STAKE && !inPool[juror]) {
                        _addToPool(juror);
                    }
                }
            }
        }
    }


    // Internal Drawing & Helpers


    function _drawJurorsWeighted(uint256 disputeID, uint256 roundIndex, uint256 count) internal {
        Round storage r = disputes[disputeID].rounds[roundIndex];

        address[] memory candidates = jurorPool;
        uint256 candidateCount = candidates.length;

        uint256 totalWeight = 0;
        uint256[] memory weights = new uint256[](candidateCount);
        for (uint256 i = 0; i < candidateCount; i++) {
            weights[i] = stakedBalance[candidates[i]];
            totalWeight += weights[i];
        }

        for (uint256 draw = 0; draw < count; draw++) {
            uint256 seed = uint256(
                keccak256(abi.encodePacked(block.prevrandao, block.timestamp, msg.sender, disputeID, roundIndex, draw))
            );
            uint256 target = seed % totalWeight;

            uint256 cumulative = 0;
            uint256 selectedIndex = 0;

            for (uint256 i = 0; i < candidateCount; i++) {
                if (weights[i] == 0) continue;
                cumulative += weights[i];
                if (cumulative > target) {
                    selectedIndex = i;
                    break;
                }
            }

            address selectedJuror = candidates[selectedIndex];
            r.drawnJurors.push(selectedJuror);
            activeDisputeCount[selectedJuror]++;

            totalWeight -= weights[selectedIndex];
            weights[selectedIndex] = 0;
        }
    }

    function _calculateWinner(uint256 disputeID, uint256 roundIndex) internal view returns (uint256) {
        Round storage r = disputes[disputeID].rounds[roundIndex];
        uint256 winningRuling = 0;
        uint256 maxVotes = 0;
        bool tied = false;

        for (uint256 choice = 1; choice <= disputes[disputeID].choices; choice++) {
            if (r.voteCounts[choice] > maxVotes) {
                maxVotes = r.voteCounts[choice];
                winningRuling = choice;
                tied = false;
            } else if (r.voteCounts[choice] == maxVotes && maxVotes > 0) {
                tied = true;
            }
        }

        return (tied || maxVotes == 0) ? 3 : winningRuling;
    }

    function _isDrawn(Round storage r, address juror) internal view returns (bool) {
        for (uint256 i = 0; i < r.drawnJurors.length; i++) {
            if (r.drawnJurors[i] == juror) return true;
        }
        return false;
    }

    function _addToPool(address juror) internal {
        jurorPoolIndex[juror] = jurorPool.length;
        jurorPool.push(juror);
        inPool[juror] = true;
    }

    function _removeFromPool(address juror) internal {
        uint256 index = jurorPoolIndex[juror];
        uint256 lastIndex = jurorPool.length - 1;
        if (index != lastIndex) {
            address lastJuror = jurorPool[lastIndex];
            jurorPool[index] = lastJuror;
            jurorPoolIndex[lastJuror] = index;
        }
        jurorPool.pop();
        delete jurorPoolIndex[juror];
        inPool[juror] = false;
    }

    function getDispute(uint256 disputeID)
        external
        view
        returns (
            address arbitrable,
            uint256 choices,
            uint256 currentRound,
            uint256 finalRuling,
            bool closed
        )
    {
        DisputeRecord storage d = disputes[disputeID];
        return (address(d.arbitrable), d.choices, d.currentRound, d.finalRuling, d.closed);
    }

    function getRound(uint256 disputeID, uint256 roundIndex)
        external
        view
        returns (
            uint256 jurorCount,
            uint256 fee,
            uint256 commitDeadline,
            uint256 revealDeadline,
            uint256 appealDeadline,
            Phase phase,
            uint256 tentativeRuling,
            address[] memory drawnJurors
        )
    {
        Round storage r = disputes[disputeID].rounds[roundIndex];
        return (
            r.jurorCount,
            r.fee,
            r.commitDeadline,
            r.revealDeadline,
            r.appealDeadline,
            r.phase,
            r.tentativeRuling,
            r.drawnJurors
        );
    }
}