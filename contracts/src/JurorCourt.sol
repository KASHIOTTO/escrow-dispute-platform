// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;
 
import "./interfaces/IArbitrator.sol";
import "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import "@openzeppelin/contracts/token/ERC20/ERC20.sol";
import "@openzeppelin/contracts/access/Ownable.sol";
 
/// @notice ERC-20 token for juror staking with owner-only minting.
contract JuryToken is ERC20, Ownable {
    constructor() ERC20("Jury Staking Token", "JURY") Ownable(msg.sender) {
        _mint(msg.sender, 1_000_000 * 10**18);
    }
 
    function mint(address to, uint256 amount) external onlyOwner {
        _mint(to, amount);
    }

    /// Test-network faucet: every address may claim FAUCET_AMOUNT once, so anyone can try being a juror.
    /// JURY has no market value here; a production deployment would distribute or sell the token instead.
    uint256 public constant FAUCET_AMOUNT = 1_000 * 10**18;
    mapping(address => bool) public faucetClaimed;

    function faucet() external {
        require(!faucetClaimed[msg.sender], "Faucet already claimed");
        faucetClaimed[msg.sender] = true;
        _mint(msg.sender, FAUCET_AMOUNT);
    }
}
 
/// @notice Multi-tier commit-reveal arbitrator: stake-weighted draw without replacement, doubling fees,
///         one-sided appeal deposits, pull-payment rewards and slashing of incoherent / non-revealing jurors.
///         Rounds are 0-indexed (round 0 is the first jury), matching the backend indexer.
contract JurorCourt is IArbitrator, ReentrancyGuard, Ownable {
    /// Numbering matches backend/app/.../abi.py COURT_PHASES. Phases are derived from time, never stale.
    enum Phase { Waiting, Commit, Reveal, Appeal, Resolved }
 
    struct Round {
        uint256 jurorCount;
        uint256 fee;                 // ETH juror fee pool of this round
        uint256 commitDeadline;
        uint256 revealDeadline;
        uint256 appealDeadline;      // == revealDeadline on the last round (no appeal possible)
        uint256 tentativeRuling;     // set when the round is appealed
        uint256 slashedPool;         // JURY slashed in this round, shared by coherent jurors at settlement
        bool appealed;
        bool unrevealedSlashed;      // non-revealers already slashed (idempotence flag)
        Phase announcedPhase;        // last phase emitted via PhaseChanged
        address[] drawnJurors;
        mapping(address => bytes32) commits;
        mapping(address => uint256) votes;      // 0 = unrevealed, 1..choices = vote
        mapping(uint256 => uint256) voteCounts;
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
    uint256 public constant MAX_ROUNDS = 4;          // juries of 3, 7, 15, 31
    uint256 public constant DEFAULT_RULING = 3;      // split; used when a round ties or nobody reveals
    uint256 public constant MIN_STAKE = 100 * 10**18;
    uint256 public constant SLASH_AMOUNT = 20 * 10**18;
 
    uint256 public disputeCount;
    mapping(uint256 => DisputeRecord) private disputes;
 
    mapping(address => uint256) public stakedBalance;
    mapping(address => uint256) public activeDisputeCount;
    mapping(address => uint256) public ethRewards;
 
    /// Fees / slashed tokens of rounds that had no coherent juror, plus rounding dust.
    uint256 public treasuryEth;
    uint256 public treasuryTokens;
 
    address[] public jurorPool;
    mapping(address => uint256) private jurorPoolIndex;
    mapping(address => bool) public inPool;
 
    // ---- Events indexed by the backend (see abi.py) ----
    event JurorStaked(address indexed juror, uint256 amount, uint256 totalStaked);
    event JurorUnstaked(address indexed juror, uint256 amount, uint256 remainingStaked);
    event DisputeCreated(uint256 indexed disputeID, address indexed arbitrable, uint256 fee);
    event RoundStarted(uint256 indexed disputeId, uint256 indexed round, uint256 jurorCount, uint256 commitDeadline, uint256 revealDeadline);
    event PhaseChanged(uint256 indexed disputeId, uint256 indexed round, Phase phase, uint256 deadline);
    event JurorsDrawn(uint256 indexed disputeID, uint256 indexed roundIndex, address[] drawnJurors, uint256 commitDeadline, uint256 revealDeadline);
    event VoteCommitted(uint256 indexed disputeID, uint256 indexed roundIndex, address indexed juror, bytes32 commitHash);
    event VoteRevealed(uint256 indexed disputeID, uint256 indexed roundIndex, address indexed juror, uint256 ruling);
    event JurorSlashed(uint256 indexed disputeId, uint256 indexed round, address indexed juror, uint256 amount);
    event DisputeAppealed(uint256 indexed disputeID, uint256 indexed newRoundIndex, uint256 appealFee);
    event RulingFinalized(uint256 indexed disputeID, uint256 winningRuling, bool tied);
    event EthRewardWithdrawn(address indexed juror, uint256 amount);
    event TreasuryWithdrawn(address indexed to, uint256 ethAmount, uint256 tokenAmount);
 
    constructor(
        address _juryToken,
        uint256 _baseFee,
        uint256 _commitDuration,
        uint256 _revealDuration,
        uint256 _appealDuration
    ) Ownable(msg.sender) {
        juryToken = JuryToken(_juryToken);
        baseArbitrationFee = _baseFee;
        commitDuration = _commitDuration;
        revealDuration = _revealDuration;
        appealDuration = _appealDuration;
    }
 
    // ------------------------------------------------------------------------
    // Staking & rewards
    // ------------------------------------------------------------------------
 
    function stake(uint256 amount) external nonReentrant {
        require(amount > 0, "Cannot stake 0");
        require(juryToken.transferFrom(msg.sender, address(this), amount), "Token transfer failed");
 
        stakedBalance[msg.sender] += amount;
        if (stakedBalance[msg.sender] >= MIN_STAKE && !inPool[msg.sender]) {
            _addToPool(msg.sender);
        }
        emit JurorStaked(msg.sender, amount, stakedBalance[msg.sender]);
    }
 
    function unstake(uint256 amount) external nonReentrant {
        require(stakedBalance[msg.sender] >= amount, "Insufficient stake");
 
        uint256 lockedStake = activeDisputeCount[msg.sender] * MIN_STAKE;
        require(stakedBalance[msg.sender] - amount >= lockedStake, "Stake locked in active dispute");
 
        stakedBalance[msg.sender] -= amount;
        if (stakedBalance[msg.sender] < MIN_STAKE && inPool[msg.sender]) {
            _removeFromPool(msg.sender);
        }
 
        require(juryToken.transfer(msg.sender, amount), "Token transfer failed");
        emit JurorUnstaked(msg.sender, amount, stakedBalance[msg.sender]);
    }
 
    /// Pull payment: jurors withdraw their own ETH, so a juror that rejects ETH can never block a ruling.
    function withdrawEthRewards() external nonReentrant {
        uint256 reward = ethRewards[msg.sender];
        require(reward > 0, "No ETH rewards to withdraw");
        ethRewards[msg.sender] = 0;
 
        (bool success, ) = payable(msg.sender).call{value: reward}("");
        require(success, "ETH transfer failed");
        emit EthRewardWithdrawn(msg.sender, reward);
    }
 
    /// Fees and slashed tokens that no coherent juror could claim (e.g. nobody revealed) plus dust.
    function withdrawTreasury(address payable to) external onlyOwner nonReentrant {
        uint256 ethAmount = treasuryEth;
        uint256 tokenAmount = treasuryTokens;
        treasuryEth = 0;
        treasuryTokens = 0;
 
        if (tokenAmount > 0) require(juryToken.transfer(to, tokenAmount), "Token transfer failed");
        if (ethAmount > 0) {
            (bool success, ) = to.call{value: ethAmount}("");
            require(success, "ETH transfer failed");
        }
        emit TreasuryWithdrawn(to, ethAmount, tokenAmount);
    }
 
    // ------------------------------------------------------------------------
    // IArbitrator
    // ------------------------------------------------------------------------
 
    function arbitrationCost(bytes calldata) external view override returns (uint256) {
        return baseArbitrationFee;
    }
 
    /// Cost of appealing the current round: the NEXT round's fee, i.e. base * 2^(currentRound + 1).
    function getAppealCost(uint256 disputeID) public view returns (uint256) {
        DisputeRecord storage d = _get(disputeID);
        return baseArbitrationFee << (d.currentRound + 1);
    }
 
    function createDispute(uint256 _choices, bytes calldata) external payable override returns (uint256 disputeID) {
        require(msg.value == baseArbitrationFee, "Incorrect arbitration fee");
        require(_choices >= 2 && _choices <= 16, "Invalid number of choices");
        require(jurorPool.length >= BASE_JUROR_COUNT, "Not enough staked jurors");
 
        disputeCount++;
        disputeID = disputeCount;
 
        DisputeRecord storage d = disputes[disputeID];
        d.arbitrable = IArbitrable(msg.sender);
        d.choices = _choices;
 
        emit DisputeCreated(disputeID, msg.sender, msg.value);
        _openRound(disputeID, d, 0, msg.value);
    }
 
    /// One-sided appeal: the appellant alone deposits the full next-round fee (double the current one) during the
    /// appeal window. The deposit becomes the next round's juror fee pool; the jury grows to 2n+1.
    function appeal(uint256 disputeID, bytes calldata) external payable override nonReentrant {
        DisputeRecord storage d = _get(disputeID);
        require(!d.closed, "Dispute already closed");
 
        uint256 idx = d.currentRound;
        Round storage r = d.rounds[idx];
 
        require(idx + 1 < MAX_ROUNDS, "Final round: no further appeals");
        require(block.timestamp > r.revealDeadline, "Reveal phase active");
        require(block.timestamp <= r.appealDeadline, "Appeal window expired");
        require(msg.value == baseArbitrationFee << (idx + 1), "Incorrect appeal fee");
        require(jurorPool.length >= _jurorsForRound(idx + 1), "Not enough jurors for expanded jury pool");
 
        (uint256 ruling, , ) = _calculateWinner(d, idx);
        r.tentativeRuling = ruling;
        r.appealed = true;
        _slashUnrevealed(disputeID, idx);   // the appealed round is over: non-revealers are penalised now
 
        d.currentRound = idx + 1;
        emit DisputeAppealed(disputeID, idx + 1, msg.value);
        _openRound(disputeID, d, idx + 1, msg.value);
    }
 
    // ------------------------------------------------------------------------
    // Commit-reveal
    // ------------------------------------------------------------------------
 
    function hashVote(uint256 disputeID, uint256 roundIndex, address juror, uint256 ruling, bytes32 salt)
        public pure returns (bytes32)
    {
        return keccak256(abi.encodePacked(disputeID, roundIndex, juror, ruling, salt));
    }
 
    function commitVote(uint256 disputeID, bytes32 commitHash) external {
        DisputeRecord storage d = _get(disputeID);
        Round storage r = d.rounds[d.currentRound];
 
        require(block.timestamp <= r.commitDeadline, "Commit phase ended");
        require(_isDrawn(r, msg.sender), "Not a drawn juror");
        require(commitHash != bytes32(0), "Empty commit");
        require(r.commits[msg.sender] == bytes32(0), "Vote already committed");
 
        r.commits[msg.sender] = commitHash;
        emit VoteCommitted(disputeID, d.currentRound, msg.sender, commitHash);
    }
 
    function revealVote(uint256 disputeID, uint256 ruling, bytes32 salt) external {
        DisputeRecord storage d = _get(disputeID);
        Round storage r = d.rounds[d.currentRound];
 
        require(block.timestamp > r.commitDeadline, "Commit phase active");
        require(block.timestamp <= r.revealDeadline, "Reveal phase ended");
        require(ruling >= 1 && ruling <= d.choices, "Invalid ruling choice");
        require(r.votes[msg.sender] == 0, "Already revealed");
        require(r.commits[msg.sender] == hashVote(disputeID, d.currentRound, msg.sender, ruling, salt), "Commit mismatch");
 
        r.votes[msg.sender] = ruling;
        r.voteCounts[ruling]++;
        emit VoteRevealed(disputeID, d.currentRound, msg.sender, ruling);
    }
 
    // ------------------------------------------------------------------------
    // Keeper entry points (permissionless)
    // ------------------------------------------------------------------------
 
    /// Announces the current phase of the active round via PhaseChanged (phases themselves are time-derived).
    function executePhaseTransition(uint256 disputeID) external {
        DisputeRecord storage d = _get(disputeID);
        require(!d.closed, "Dispute already closed");
 
        Round storage r = d.rounds[d.currentRound];
        Phase p = _phaseOf(d, d.currentRound);
        require(p != r.announcedPhase, "No phase change");
        r.announcedPhase = p;
 
        if (p == Phase.Appeal) _slashUnrevealed(disputeID, d.currentRound);
        emit PhaseChanged(disputeID, d.currentRound, p, _phaseDeadline(r, p));
    }
 
    /// Slashes jurors of the current round that did not reveal. Idempotent; runs anyway at appeal / execution.
    function slashUnrevealedJurors(uint256 disputeID) external {
        DisputeRecord storage d = _get(disputeID);
        require(block.timestamp > d.rounds[d.currentRound].revealDeadline, "Reveal phase active");
        _slashUnrevealed(disputeID, d.currentRound);
    }
 
    /// Delivers the final ruling once the last round's appeal window has passed, and settles every round.
    function executeRuling(uint256 disputeID) external nonReentrant {
        DisputeRecord storage d = _get(disputeID);
        require(!d.closed, "Dispute already closed");
 
        Round storage r = d.rounds[d.currentRound];
        require(block.timestamp > r.revealDeadline, "Reveal phase active");
        require(block.timestamp > r.appealDeadline, "Appeal window active");
 
        (uint256 finalRuling, bool tied, bool decisive) = _calculateWinner(d, d.currentRound);
 
        d.finalRuling = finalRuling;
        d.closed = true;
 
        for (uint256 i = 0; i <= d.currentRound; i++) {
            _settleRound(disputeID, i, finalRuling, decisive);
        }
 
        emit PhaseChanged(disputeID, d.currentRound, Phase.Resolved, 0);
        emit RulingFinalized(disputeID, finalRuling, tied);
 
        d.arbitrable.rule(disputeID, finalRuling);
    }
 
    // ------------------------------------------------------------------------
    // Settlement
    // ------------------------------------------------------------------------
 
    function _slashUnrevealed(uint256 disputeID, uint256 idx) internal {
        Round storage r = disputes[disputeID].rounds[idx];
        if (r.unrevealedSlashed) return;
        r.unrevealedSlashed = true;
 
        for (uint256 i = 0; i < r.drawnJurors.length; i++) {
            address juror = r.drawnJurors[i];
            if (r.votes[juror] == 0) r.slashedPool += _slash(disputeID, idx, juror);
        }
    }
 
    /// Coherent = revealed AND (voted with the final ruling, or the final ruling was only a tie/no-vote default).
    /// A juror is never punished for voting inside a tie. Non-revealers were already slashed.
    function _settleRound(uint256 disputeID, uint256 idx, uint256 finalRuling, bool decisive) internal {
        Round storage r = disputes[disputeID].rounds[idx];
        _slashUnrevealed(disputeID, idx);
 
        uint256 len = r.drawnJurors.length;
        address[] memory coherent = new address[](len);
        uint256 coherentCount;
        uint256 coherentStake;
 
        for (uint256 i = 0; i < len; i++) {
            address juror = r.drawnJurors[i];
            activeDisputeCount[juror]--;
 
            uint256 v = r.votes[juror];
            if (v == 0) continue;
            if (!decisive || v == finalRuling) {
                coherent[coherentCount++] = juror;
                coherentStake += stakedBalance[juror];
            } else {
                r.slashedPool += _slash(disputeID, idx, juror);
            }
        }
 
        _payCoherent(r, coherent, coherentCount, coherentStake);
    }
 
    function _payCoherent(Round storage r, address[] memory coherent, uint256 count, uint256 totalStake) internal {
        uint256 pool = r.slashedPool;
 
        if (count == 0) {                       // nobody to pay: never leave funds stranded
            treasuryEth += r.fee;
            treasuryTokens += pool;
            return;
        }
 
        uint256 feeShare = r.fee / count;
        treasuryEth += r.fee - feeShare * count;
 
        uint256 distributed;
        for (uint256 i = 0; i < count; i++) {
            address juror = coherent[i];
            ethRewards[juror] += feeShare;
 
            uint256 tokenShare = totalStake > 0 ? (pool * stakedBalance[juror]) / totalStake : 0;
            if (tokenShare > 0) {
                stakedBalance[juror] += tokenShare;
                distributed += tokenShare;
            }
            if (stakedBalance[juror] >= MIN_STAKE && !inPool[juror]) _addToPool(juror);
        }
        treasuryTokens += pool - distributed;
    }
 
    function _slash(uint256 disputeID, uint256 idx, address juror) internal returns (uint256 slash) {
        slash = stakedBalance[juror] >= SLASH_AMOUNT ? SLASH_AMOUNT : stakedBalance[juror];
        stakedBalance[juror] -= slash;
        if (stakedBalance[juror] < MIN_STAKE && inPool[juror]) _removeFromPool(juror);
        emit JurorSlashed(disputeID, idx, juror, slash);
    }
 
    // ------------------------------------------------------------------------
    // Rounds & drawing
    // ------------------------------------------------------------------------
 
    /// 3, 7, 15, 31: the jury doubles (+1 so it is always odd and cannot split evenly).
    function _jurorsForRound(uint256 idx) internal pure returns (uint256) {
        return (BASE_JUROR_COUNT + 1) * (1 << idx) - 1;
    }
 
    function _openRound(uint256 disputeID, DisputeRecord storage d, uint256 idx, uint256 fee) internal {
        Round storage r = d.rounds[idx];
        r.jurorCount = _jurorsForRound(idx);
        r.fee = fee;
        r.commitDeadline = block.timestamp + commitDuration;
        r.revealDeadline = r.commitDeadline + revealDuration;
        r.appealDeadline = idx + 1 < MAX_ROUNDS ? r.revealDeadline + appealDuration : r.revealDeadline;
        r.announcedPhase = Phase.Commit;
 
        _drawJurorsWeighted(disputeID, idx, r.jurorCount);
 
        emit RoundStarted(disputeID, idx, r.jurorCount, r.commitDeadline, r.revealDeadline);
        emit JurorsDrawn(disputeID, idx, r.drawnJurors, r.commitDeadline, r.revealDeadline);
        emit PhaseChanged(disputeID, idx, Phase.Commit, r.commitDeadline);
    }
 
    /// Stake-weighted draw WITHOUT replacement: a selected juror's weight is zeroed for the rest of the draw.
    /// NOTE: block.prevrandao is validator-influenceable; use a VRF / commit-reveal beacon for production.
    function _drawJurorsWeighted(uint256 disputeID, uint256 idx, uint256 count) internal {
        Round storage r = disputes[disputeID].rounds[idx];
 
        address[] memory candidates = jurorPool;
        uint256 candidateCount = candidates.length;
        require(candidateCount >= count, "Not enough staked jurors");
 
        uint256 totalWeight;
        uint256[] memory weights = new uint256[](candidateCount);
        for (uint256 i = 0; i < candidateCount; i++) {
            weights[i] = stakedBalance[candidates[i]];
            totalWeight += weights[i];
        }
 
        for (uint256 n = 0; n < count; n++) {
            uint256 target = uint256(
                keccak256(abi.encodePacked(block.prevrandao, block.timestamp, msg.sender, disputeID, idx, n))
            ) % totalWeight;
 
            uint256 cumulative;
            uint256 selected;
            for (uint256 i = 0; i < candidateCount; i++) {
                if (weights[i] == 0) continue;
                cumulative += weights[i];
                if (cumulative > target) {
                    selected = i;
                    break;
                }
            }
 
            address juror = candidates[selected];
            r.drawnJurors.push(juror);
            activeDisputeCount[juror]++;
 
            totalWeight -= weights[selected];
            weights[selected] = 0;
        }
    }
 
    // ------------------------------------------------------------------------
    // Helpers & views
    // ------------------------------------------------------------------------
 
    function _get(uint256 disputeID) internal view returns (DisputeRecord storage d) {
        d = disputes[disputeID];
        require(address(d.arbitrable) != address(0), "Dispute does not exist");
    }
 
    /// Returns (ruling, tied, decisive). `tied` is true when the DEFAULT ruling was applied (tie or no reveals);
    /// a real unanimous vote for DEFAULT_RULING is NOT a tie.
    function _calculateWinner(DisputeRecord storage d, uint256 idx)
        internal view returns (uint256 ruling, bool tied, bool decisive)
    {
        Round storage r = d.rounds[idx];
        uint256 maxVotes;
        uint256 best;
        bool tie;
 
        for (uint256 c = 1; c <= d.choices; c++) {
            uint256 n = r.voteCounts[c];
            if (n > maxVotes) {
                maxVotes = n;
                best = c;
                tie = false;
            } else if (n == maxVotes && maxVotes > 0) {
                tie = true;
            }
        }
 
        decisive = !tie && maxVotes > 0;
        tied = !decisive;
        ruling = decisive ? best : DEFAULT_RULING;
    }
 
    function _phaseOf(DisputeRecord storage d, uint256 idx) internal view returns (Phase) {
        if (d.arbitrable == IArbitrable(address(0))) return Phase.Waiting;
        if (d.closed || idx < d.currentRound) return Phase.Resolved;
        Round storage r = d.rounds[idx];
        if (block.timestamp <= r.commitDeadline) return Phase.Commit;
        if (block.timestamp <= r.revealDeadline) return Phase.Reveal;
        return Phase.Appeal;
    }
 
    function _phaseDeadline(Round storage r, Phase p) internal view returns (uint256) {
        if (p == Phase.Commit) return r.commitDeadline;
        if (p == Phase.Reveal) return r.revealDeadline;
        if (p == Phase.Appeal) return r.appealDeadline;
        return 0;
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
 
    function jurorPoolSize() external view returns (uint256) {
        return jurorPool.length;
    }

    function currentPhase(uint256 disputeID) external view returns (Phase phase, uint256 round, uint256 deadline) {
        DisputeRecord storage d = _get(disputeID);
        round = d.currentRound;
        phase = _phaseOf(d, round);
        deadline = _phaseDeadline(d.rounds[round], phase);
    }
 
    function getDispute(uint256 disputeID)
        external view
        returns (address arbitrable, uint256 choices, uint256 currentRound, uint256 finalRuling, bool closed)
    {
        DisputeRecord storage d = disputes[disputeID];
        return (address(d.arbitrable), d.choices, d.currentRound, d.finalRuling, d.closed);
    }
 
    function getRound(uint256 disputeID, uint256 roundIndex)
        external view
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
        jurorCount = r.jurorCount;
        fee = r.fee;
        commitDeadline = r.commitDeadline;
        revealDeadline = r.revealDeadline;
        appealDeadline = r.appealDeadline;
        phase = _phaseOf(disputes[disputeID], roundIndex);
        tentativeRuling = r.tentativeRuling;
        drawnJurors = r.drawnJurors;
    }
}
 