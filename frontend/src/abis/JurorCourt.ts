import { parseAbi } from 'viem'

// Hand-written from contracts/src/JurorCourt.sol (only what the frontend calls).
export const jurorCourtAbi = parseAbi([
  'function MIN_STAKE() view returns (uint256)',
  'function disputeCount() view returns (uint256)',
  'function stakedBalance(address) view returns (uint256)',
  'function activeDisputeCount(address) view returns (uint256)',
  'function ethRewards(address) view returns (uint256)',
  'function inPool(address) view returns (bool)',
  'function getDispute(uint256 disputeID) view returns (address arbitrable, uint256 choices, uint256 currentRound, uint256 finalRuling, bool closed)',
  'function getRound(uint256 disputeID, uint256 roundIndex) view returns (uint256 jurorCount, uint256 fee, uint256 commitDeadline, uint256 revealDeadline, uint256 appealDeadline, uint8 phase, uint256 tentativeRuling, address[] drawnJurors)',
  'function hashVote(uint256 disputeID, uint256 roundIndex, address juror, uint256 ruling, bytes32 salt) pure returns (bytes32)',
  'function stake(uint256 amount)',
  'function unstake(uint256 amount)',
  'function withdrawEthRewards()',
  'function commitVote(uint256 disputeID, bytes32 commitHash)',
  'function revealVote(uint256 disputeID, uint256 ruling, bytes32 salt)',
  'function executePhaseTransition(uint256 disputeID)',
  'function slashUnrevealedJurors(uint256 disputeID)',
  'function executeRuling(uint256 disputeID)',
  'event VoteCommitted(uint256 indexed disputeID, uint256 indexed roundIndex, address indexed juror, bytes32 commitHash)',
  'event VoteRevealed(uint256 indexed disputeID, uint256 indexed roundIndex, address indexed juror, uint256 ruling)',
])