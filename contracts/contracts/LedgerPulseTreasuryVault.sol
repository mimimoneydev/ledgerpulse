// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";
import "@openzeppelin/contracts/access/Ownable.sol";
import "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import "@openzeppelin/contracts/utils/Pausable.sol";
import "@openzeppelin/contracts/utils/cryptography/ECDSA.sol";
import "@openzeppelin/contracts/utils/cryptography/MessageHashUtils.sol";

/**
 * @title LedgerPulseTreasuryVault
 * @notice Policy-enforced multi-corridor USDC treasury vault.
 *         - Agent RBAC via authorizedAgents mapping (plus owner).
 *         - Controller RBAC via controllerRoleOf + authorizedControllers (enforced ON-CHAIN on ECDSA recovery).
 *         - Human approvals are asymmetric ECDSA signatures from enrolled controllers — NO server-held owner key required.
 *         - On-chain autonomous sweep cap (maxAutonomousSweepUSDC = 5,000 USDC default) and rolling daily limit (dailyLimitUSDC).
 *         - Human-signed batches carry an exact USDC allowance that can fund multiple legs without exceeding approved total.
 *         - Payout destinations restricted to owner-registered corridor custody wallets (corridorDestination) — agents can never self-deal.
 *         - corridorLiquidity tracks vault-held USDC allocations backed 1:1 by tokens in the vault (totalAllocatedUSDC == usdc.balanceOf(vault)).
 *         - Replay protection via processedBatches, usedIdempotencyHashes, usedApprovalNonces and approval expiry deadlines.
 */
contract LedgerPulseTreasuryVault is Ownable, ReentrancyGuard, Pausable {
    using SafeERC20 for IERC20;

    bytes32 private constant APPROVAL_DOMAIN = keccak256("LP_BATCH_APPROVAL_V1");
    bytes32 private constant ROLE_TREASURY_CONTROLLER = keccak256("TREASURY_CONTROLLER");
    bytes32 private constant ROLE_CFO = keccak256("CFO");
    bytes32 private constant ROLE_ADMIN = keccak256("ADMIN");

    IERC20 public immutable usdc;

    mapping(address => bool) public authorizedAgents;
    uint256 public maxAutonomousSweepUSDC;
    uint256 public dailyLimitUSDC;
    mapping(uint256 => uint256) public dailyVolumeUSDC; // key: block.timestamp / 1 days

    mapping(address => bool) public authorizedControllers;
    mapping(address => string) public controllerRoleOf;

    mapping(bytes32 => address) public corridorDestination;
    mapping(bytes32 => uint256) public corridorLiquidity; // vault-held USDC by corridor (1:1 backed)
    uint256 public totalAllocatedUSDC;                   // sum of corridorLiquidity == usdc.balanceOf(vault)
    mapping(bytes32 => uint256) public offRampDisbursedUSDC; // cumulative USDC paid out to each corridor custody wallet

    mapping(bytes32 => bool) public processedBatches;
    mapping(bytes32 => bool) public approvedBatchIds;
    mapping(bytes32 => bool) public usedAdminApprovals;
    mapping(bytes32 => uint256) public approvedBatchAllowanceUSDC;
    mapping(bytes32 => uint256) public usedBatchAllowanceUSDC;
    mapping(bytes32 => bool) public singleUseBatchIds; // true only for legacy owner setBatchApproval
    mapping(bytes32 => bool) public usedIdempotencyHashes;
    mapping(bytes32 => bool) public usedApprovalNonces;

    event AgentAuthorizationUpdated(address indexed agent, bool authorized);
    event ControllerRoleUpdated(address indexed controller, string role, bool active);
    event CorridorDestinationUpdated(bytes32 indexed corridorId, address destination);
    event MaxSweepUpdated(uint256 oldLimit, uint256 newLimit);
    event DailyLimitUpdated(uint256 oldLimit, uint256 newLimit);
    event BatchApprovalUpdated(bytes32 indexed batchId, bool approved);
    event BatchAllowanceAuthorized(
        bytes32 indexed batchId,
        address indexed controller,
        uint256 allowanceUSDC,
        uint256 expiresAt
    );
    event CorridorFunded(bytes32 indexed corridorId, uint256 amountUSDC);
    event LiquidityRebalanced(
        bytes32 indexed batchId,
        string fromRail,
        string toCorridor,
        uint256 amountUSDC,
        bytes32 idempotencyHash
    );
    event PolicyViolationBlocked(
        address indexed caller,
        uint256 attemptedAmount,
        string reason
    );
    event UnauthorizedDestinationBlocked(
        address indexed attackerWallet,
        uint256 attemptedAmountUSDC,
        bytes32 corridorId
    );

    modifier onlyAgentOrOwner() {
        require(
            authorizedAgents[msg.sender] || msg.sender == owner(),
            "LP: caller is not an authorized agent"
        );
        _;
    }

    constructor(IERC20 _usdc, address initialOwner) Ownable(initialOwner) {
        require(address(_usdc) != address(0), "LP: zero USDC address");
        usdc = _usdc;
        maxAutonomousSweepUSDC = 5000 * 10 ** 6;
        dailyLimitUSDC = 100_000 * 10 ** 6;
    }

    // ---------------------------------------------------------------------
    // Admin controls
    // ---------------------------------------------------------------------

    function setAuthorizedAgent(address agent, bool authorized) external onlyOwner {
        require(agent != address(0), "LP: zero agent address");
        authorizedAgents[agent] = authorized;
        emit AgentAuthorizationUpdated(agent, authorized);
    }

    function setControllerRole(address controller, string calldata role, bool active) external onlyOwner {
        require(controller != address(0), "LP: zero controller address");
        authorizedControllers[controller] = active;
        controllerRoleOf[controller] = role;
        emit ControllerRoleUpdated(controller, role, active);
    }

    function setCorridorDestination(bytes32 corridorId, address destination) external onlyOwner {
        require(corridorId != bytes32(0), "LP: zero corridor id");
        require(destination != address(0), "LP: zero corridor destination");
        corridorDestination[corridorId] = destination;
        emit CorridorDestinationUpdated(corridorId, destination);
    }

    function setMaxAutonomousSweep(uint256 newLimit) external onlyOwner {
        uint256 old = maxAutonomousSweepUSDC;
        maxAutonomousSweepUSDC = newLimit;
        emit MaxSweepUpdated(old, newLimit);
    }

    function setDailyLimitUSDC(uint256 newLimit) external onlyOwner {
        require(newLimit > 0, "LP: daily limit must be > 0");
        uint256 old = dailyLimitUSDC;
        dailyLimitUSDC = newLimit;
        emit DailyLimitUpdated(old, newLimit);
    }

    /**
     * @notice Legacy direct owner batch approval (single-use, for admin operations). Never called by backend for HITL.
     */
    function setBatchApproval(bytes32 batchId, bool approved) external onlyOwner {
        approvedBatchIds[batchId] = approved;
        singleUseBatchIds[batchId] = approved;
        emit BatchApprovalUpdated(batchId, approved);
    }

    function pause() external onlyOwner {
        _pause();
    }

    function unpause() external onlyOwner {
        _unpause();
    }

    // ---------------------------------------------------------------------
    // Controller ECDSA signature authorization
    // ---------------------------------------------------------------------

    function isAuthorizedController(address controller) public view returns (bool) {
        if (!authorizedControllers[controller]) return false;
        bytes32 roleHash = keccak256(bytes(controllerRoleOf[controller]));
        return roleHash == ROLE_TREASURY_CONTROLLER || roleHash == ROLE_CFO || roleHash == ROLE_ADMIN;
    }

    /**
     * @notice Pre-image digest binding chainId, vault contract, batchId, exact USDC allowance, expiry and nonce.
     */
    function computeBatchApprovalDigest(
        bytes32 batchId,
        uint256 allowanceUSDC,
        uint256 expiresAt,
        bytes32 nonce
    ) public view returns (bytes32) {
        return keccak256(
            abi.encode(APPROVAL_DOMAIN, block.chainid, address(this), batchId, allowanceUSDC, expiresAt, nonce)
        );
    }

    /**
     * @notice Authorize a batch allowance with a human controller's ECDSA signature. Callable by any relayer:
     *         authority comes solely from the recovered controller signature and on-chain role, never msg.sender.
     */
    function submitBatchApprovalWithSignature(
        bytes32 batchId,
        uint256 allowanceUSDC,
        uint256 expiresAt,
        bytes32 nonce,
        bytes calldata signature
    ) external nonReentrant whenNotPaused returns (bool) {
        require(batchId != bytes32(0), "LP: zero batch id");
        require(allowanceUSDC > 0, "LP: zero allowance");
        require(block.timestamp <= expiresAt, "LP: approval signature expired");
        require(!usedApprovalNonces[nonce], "LP: approval nonce already used");
        require(!usedAdminApprovals[batchId], "LP: batch allowance already fully consumed");

        bytes32 digest = MessageHashUtils.toEthSignedMessageHash(
            computeBatchApprovalDigest(batchId, allowanceUSDC, expiresAt, nonce)
        );
        address signer = ECDSA.recover(digest, signature);
        require(isAuthorizedController(signer), "LP: controller role unauthorized");

        usedApprovalNonces[nonce] = true;
        singleUseBatchIds[batchId] = false;
        approvedBatchIds[batchId] = true;
        approvedBatchAllowanceUSDC[batchId] += allowanceUSDC;

        emit BatchApprovalUpdated(batchId, true);
        emit BatchAllowanceAuthorized(batchId, signer, allowanceUSDC, expiresAt);
        return true;
    }

    // ---------------------------------------------------------------------
    // Corridor funding & policy inspection
    // ---------------------------------------------------------------------

    function fundCorridor(bytes32 corridorId, uint256 amountUSDC) external onlyOwner nonReentrant {
        require(amountUSDC > 0, "LP: amount must be > 0");
        usdc.safeTransferFrom(msg.sender, address(this), amountUSDC);
        corridorLiquidity[corridorId] += amountUSDC;
        totalAllocatedUSDC += amountUSDC;
        emit CorridorFunded(corridorId, amountUSDC);
    }

    function _remainingBatchAllowance(bytes32 batchId) internal view returns (uint256) {
        uint256 cap = approvedBatchAllowanceUSDC[batchId];
        uint256 used = usedBatchAllowanceUSDC[batchId];
        return cap > used ? cap - used : 0;
    }

    function _checkDestination(bytes32 toCorridorId, address destination) internal view returns (string memory) {
        if (destination == address(0)) return "LP: zero destination";
        address registered = corridorDestination[toCorridorId];
        if (registered == address(0)) return "DESTINATION_CORRIDOR_NOT_REGISTERED";
        if (registered != destination) return "DESTINATION_NOT_REGISTERED_CORRIDOR_WALLET";
        return "";
    }

    function checkSweepPolicy(address caller, uint256 amountUSDC, bytes32 adminApprovedBatchId)
        public
        view
        returns (bool allowed, string memory reason)
    {
        if (!authorizedAgents[caller] && caller != owner()) {
            return (false, "UNAUTHORIZED_AGENT");
        }
        if (amountUSDC == 0) {
            return (false, "ZERO_AMOUNT");
        }
        if (dailyVolumeUSDC[block.timestamp / 1 days] + amountUSDC > dailyLimitUSDC) {
            return (false, "EXCEEDS_DAILY_LIMIT_USDC");
        }
        if (amountUSDC > maxAutonomousSweepUSDC) {
            if (adminApprovedBatchId == bytes32(0)) {
                return (false, "EXCEEDS_AUTONOMOUS_LIMIT_NO_ADMIN_APPROVAL");
            }
            if (!approvedBatchIds[adminApprovedBatchId]) {
                return (false, "ADMIN_APPROVAL_BATCH_NOT_VERIFIED");
            }
            if (singleUseBatchIds[adminApprovedBatchId]) {
                if (usedAdminApprovals[adminApprovedBatchId]) {
                    return (false, "ADMIN_APPROVAL_ALREADY_CONSUMED");
                }
            } else if (_remainingBatchAllowance(adminApprovedBatchId) < amountUSDC) {
                return (false, "ADMIN_APPROVAL_ALLOWANCE_EXCEEDED_OR_CONSUMED");
            }
        }
        return (true, "OK");
    }

    // ---------------------------------------------------------------------
    // Core sweep / rebalance execution
    // ---------------------------------------------------------------------

    function rebalanceLiquidity(
        bytes32 batchId,
        string calldata fromRail,
        bytes32 fromCorridorId,
        string calldata toCorridor,
        bytes32 toCorridorId,
        uint256 amountUSDC,
        address destination,
        bytes32 idempotencyHash,
        bytes32 adminApprovedBatchId
    ) external nonReentrant whenNotPaused onlyAgentOrOwner {
        (bool allowed, string memory reason) =
            checkSweepPolicy(msg.sender, amountUSDC, adminApprovedBatchId);
        require(allowed, reason);
        string memory destReason = _checkDestination(toCorridorId, destination);
        require(bytes(destReason).length == 0, destReason);
        require(!processedBatches[batchId], "LP: batch already processed");
        require(!usedIdempotencyHashes[idempotencyHash], "LP: duplicate idempotency hash");
        require(corridorLiquidity[fromCorridorId] >= amountUSDC, "LP: insufficient source corridor allocation");
        require(usdc.balanceOf(address(this)) >= amountUSDC, "LP: insufficient vault USDC balance");

        _recordAndSettle(batchId, adminApprovedBatchId, fromCorridorId, toCorridorId, amountUSDC, destination, idempotencyHash);

        emit LiquidityRebalanced(batchId, fromRail, toCorridor, amountUSDC, idempotencyHash);
    }

    /**
     * @notice Non-reverting policy-guarded wrapper for autonomous agents.
     *         Emits PolicyViolationBlocked (and UnauthorizedDestinationBlocked for invalid destinations)
     *         so security rejections are permanently auditable on-chain without reverting receipts.
     */
    function attemptRebalance(
        bytes32 batchId,
        string calldata fromRail,
        bytes32 fromCorridorId,
        string calldata toCorridor,
        bytes32 toCorridorId,
        uint256 amountUSDC,
        address destination,
        bytes32 idempotencyHash,
        bytes32 adminApprovedBatchId
    ) external nonReentrant whenNotPaused returns (bool success) {
        string memory destReason = _checkDestination(toCorridorId, destination);
        if (bytes(destReason).length > 0) {
            emit PolicyViolationBlocked(msg.sender, amountUSDC, destReason);
            emit UnauthorizedDestinationBlocked(destination, amountUSDC, toCorridorId);
            return false;
        }

        (bool policyOk, string memory reason) =
            checkSweepPolicy(msg.sender, amountUSDC, adminApprovedBatchId);

        if (!policyOk) {
            emit PolicyViolationBlocked(msg.sender, amountUSDC, reason);
            return false;
        }
        if (processedBatches[batchId] || usedIdempotencyHashes[idempotencyHash]) {
            emit PolicyViolationBlocked(msg.sender, amountUSDC, "DUPLICATE_BATCH_OR_IDEMPOTENCY_HASH");
            return false;
        }
        if (
            corridorLiquidity[fromCorridorId] < amountUSDC ||
            usdc.balanceOf(address(this)) < amountUSDC
        ) {
            emit PolicyViolationBlocked(msg.sender, amountUSDC, "INSUFFICIENT_LIQUIDITY_OR_ALLOCATION");
            return false;
        }

        _recordAndSettle(batchId, adminApprovedBatchId, fromCorridorId, toCorridorId, amountUSDC, destination, idempotencyHash);

        emit LiquidityRebalanced(batchId, fromRail, toCorridor, amountUSDC, idempotencyHash);
        return true;
    }

    function _recordAndSettle(
        bytes32 batchId,
        bytes32 adminApprovedBatchId,
        bytes32 fromCorridorId,
        bytes32 toCorridorId,
        uint256 amountUSDC,
        address destination,
        bytes32 idempotencyHash
    ) internal {
        if (amountUSDC > maxAutonomousSweepUSDC) {
            if (singleUseBatchIds[adminApprovedBatchId]) {
                usedAdminApprovals[adminApprovedBatchId] = true;
            } else {
                usedBatchAllowanceUSDC[adminApprovedBatchId] += amountUSDC;
                if (_remainingBatchAllowance(adminApprovedBatchId) == 0) {
                    usedAdminApprovals[adminApprovedBatchId] = true;
                    approvedBatchIds[adminApprovedBatchId] = false;
                }
            }
        }

        dailyVolumeUSDC[block.timestamp / 1 days] += amountUSDC;
        processedBatches[batchId] = true;
        usedIdempotencyHashes[idempotencyHash] = true;
        corridorLiquidity[fromCorridorId] -= amountUSDC;
        totalAllocatedUSDC -= amountUSDC;
        offRampDisbursedUSDC[toCorridorId] += amountUSDC;

        usdc.safeTransfer(destination, amountUSDC);
    }
}
