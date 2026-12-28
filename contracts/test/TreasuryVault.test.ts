import { expect } from "chai";
import { ethers } from "hardhat";

describe("LedgerPulseTreasuryVault", function () {
  async function deployFixture() {
    const [owner, agent, outsider, destination] = await ethers.getSigners();
    const MockUSDC = await ethers.getContractFactory("MockUSDC");
    const usdc = await MockUSDC.deploy(owner.address);
    await usdc.waitForDeployment();

    const Vault = await ethers.getContractFactory("LedgerPulseTreasuryVault");
    const vault = await Vault.deploy(await usdc.getAddress(), owner.address);
    await vault.waitForDeployment();

    await vault.setAuthorizedAgent(agent.address, true);

    const seed = ethers.parseUnits("200000", 6);
    await usdc.mint(owner.address, seed);
    await usdc.approve(await vault.getAddress(), seed);

    const c1 = ethers.encodeBytes32String("USDC_VAULT");
    const c2 = ethers.encodeBytes32String("UG");
    await vault.fundCorridor(c1, ethers.parseUnits("120000", 6));
    await vault.fundCorridor(c2, ethers.parseUnits("50000", 6));

    const ugCustody = ethers.Wallet.createRandom().address;
    await vault.setCorridorDestination(c2, ugCustody);

    // Enroll a TREASURY_CONTROLLER and a VIEWER on-chain
    const controllerWallet = ethers.Wallet.createRandom().connect(ethers.provider);
    const viewerWallet = ethers.Wallet.createRandom().connect(ethers.provider);
    await vault.setControllerRole(controllerWallet.address, "TREASURY_CONTROLLER", true);
    await vault.setControllerRole(viewerWallet.address, "VIEWER", true);

    return { vault, usdc, owner, agent, outsider, destination, ugCustody, controllerWallet, viewerWallet, c1, c2 };
  }

  const makeBatch = (label: string) => ethers.keccak256(ethers.toUtf8Bytes(label));
  const idem = (label: string) => ethers.keccak256(ethers.toUtf8Bytes("idem-" + label));

  async function signApproval(wallet: any, vault: any, batchId: string, allowanceUnits: bigint, expiresAt: number, nonce: string) {
    const digest: string = await vault.computeBatchApprovalDigest(batchId, allowanceUnits, expiresAt, nonce);
    return wallet.signMessage(ethers.getBytes(digest));
  }

  it("sets default autonomous cap of 5,000 USDC and authorizes agents", async function () {
    const { vault, agent, outsider } = await deployFixture();
    expect(await vault.maxAutonomousSweepUSDC()).to.equal(5000n * 10n ** 6n);
    expect(await vault.authorizedAgents(agent.address)).to.equal(true);
    expect(await vault.authorizedAgents(outsider.address)).to.equal(false);
  });

  it("allows authorized agent sweeps at or below 5,000 USDC with exact backed liquidity accounting", async function () {
    const { vault, usdc, agent, ugCustody, c1, c2 } = await deployFixture();
    const amount = 5000n * 10n ** 6n;
    const batchId = makeBatch("ok-sweep");
    const idempotencyHash = idem("ok-sweep");

    await expect(
      vault.connect(agent).rebalanceLiquidity(
        batchId, "USDC_VAULT", c1, "UG", c2, amount, ugCustody, idempotencyHash, ethers.ZeroHash
      )
    ).to.emit(vault, "LiquidityRebalanced").withArgs(batchId, "USDC_VAULT", "UG", amount, idempotencyHash);

    expect(await usdc.balanceOf(ugCustody)).to.equal(amount);
    expect(await vault.corridorLiquidity(c1)).to.equal(115000n * 10n ** 6n);
    expect(await vault.offRampDisbursedUSDC(c2)).to.equal(5000n * 10n ** 6n);
    expect(await vault.totalAllocatedUSDC()).to.equal(await usdc.balanceOf(await vault.getAddress()));
  });

  it("reverts sweeps above 5,000 USDC without adminApprovedBatchId", async function () {
    const { vault, agent, ugCustody, c1, c2 } = await deployFixture();
    await expect(
      vault.connect(agent).rebalanceLiquidity(
        makeBatch("over"), "USDC_VAULT", c1, "UG", c2, 5001n * 10n ** 6n, ugCustody, idem("over"), ethers.ZeroHash
      )
    ).to.be.revertedWith("EXCEEDS_AUTONOMOUS_LIMIT_NO_ADMIN_APPROVAL");
  });

  it("reverts sweeps above cap when adminApprovedBatchId is not verified", async function () {
    const { vault, agent, ugCustody, c1, c2 } = await deployFixture();
    await expect(
      vault.connect(agent).rebalanceLiquidity(
        makeBatch("sweep-unverified"), "USDC_VAULT", c1, "UG", c2, 8000n * 10n ** 6n, ugCustody, idem("sweep-unverified"), makeBatch("unverified-admin")
      )
    ).to.be.revertedWith("ADMIN_APPROVAL_BATCH_NOT_VERIFIED");
  });

  it("executes legacy single-use owner-verified admin batch and consumes it once", async function () {
    const { vault, agent, owner, ugCustody, c1, c2 } = await deployFixture();
    const adminBatch = makeBatch("legacy-owner-batch");
    await vault.connect(owner).setBatchApproval(adminBatch, true);

    await vault.connect(agent).rebalanceLiquidity(
      makeBatch("sweep-approved"), "USDC_VAULT", c1, "UG", c2, 12000n * 10n ** 6n, ugCustody, idem("sweep-approved"), adminBatch
    );
    expect(await vault.usedAdminApprovals(adminBatch)).to.equal(true);

    await expect(
      vault.connect(agent).rebalanceLiquidity(
        makeBatch("sweep-approved-2"), "USDC_VAULT", c1, "UG", c2, 12000n * 10n ** 6n, ugCustody, idem("sweep-approved-2"), adminBatch
      )
    ).to.be.revertedWith("ADMIN_APPROVAL_ALREADY_CONSUMED");
  });

  it("blocks unauthorized callers from sweeping funds", async function () {
    const { vault, outsider, ugCustody, c1, c2 } = await deployFixture();
    await expect(
      vault.connect(outsider).rebalanceLiquidity(
        makeBatch("rogue"), "USDC_VAULT", c1, "UG", c2, 100n * 10n ** 6n, ugCustody, idem("rogue"), ethers.ZeroHash
      )
    ).to.be.revertedWith("LP: caller is not an authorized agent");

    await expect(
      vault.connect(outsider).attemptRebalance(
        makeBatch("rogue2"), "USDC_VAULT", c1, "UG", c2, 25000n * 10n ** 6n, ugCustody, idem("rogue2"), ethers.ZeroHash
      )
    ).to.emit(vault, "PolicyViolationBlocked").withArgs(outsider.address, 25000n * 10n ** 6n, "UNAUTHORIZED_AGENT");
  });

  it("prevents double-spend via batch and idempotency hash replay protection", async function () {
    const { vault, agent, ugCustody, c1, c2 } = await deployFixture();
    const args = [
      makeBatch("idem-batch"), "USDC_VAULT", c1, "UG", c2, 1000n * 10n ** 6n, ugCustody, idem("dup-hash"), ethers.ZeroHash,
    ];
    await vault.connect(agent).rebalanceLiquidity(...args);
    await expect(vault.connect(agent).rebalanceLiquidity(...args)).to.be.revertedWith("LP: batch already processed");
  });

  it("pauses vault operations under emergency circuit breaker", async function () {
    const { vault, agent, owner, ugCustody, c1, c2 } = await deployFixture();
    await vault.connect(owner).pause();
    await expect(
      vault.connect(agent).rebalanceLiquidity(
        makeBatch("paused"), "USDC_VAULT", c1, "UG", c2, 100n * 10n ** 6n, ugCustody, idem("paused"), ethers.ZeroHash
      )
    ).to.be.revertedWithCustomError(vault, "EnforcedPause");
  });

  // ---------------- NEW: ECDSA controller sign-off & RBAC ----------------

  it("authorizes >5k batch via human controller ECDSA signature relayed by agent (no owner key involved)", async function () {
    const { vault, agent, owner, controllerWallet, ugCustody, c1, c2 } = await deployFixture();
    const batchId = makeBatch("ecdsa-approved-batch");
    const allowance = 20000n * 10n ** 6n;
    const expiresAt = Math.floor(Date.now() / 1000) + 600;
    const nonce = idem("nonce-ecdsa-1");
    const sig = await signApproval(controllerWallet, vault, batchId, allowance, expiresAt, nonce);

    // Relayer is the AI agent (gas payer); human authority comes from recovered signature
    await expect(vault.connect(agent).submitBatchApprovalWithSignature(batchId, allowance, expiresAt, nonce, sig))
      .to.emit(vault, "BatchAllowanceAuthorized")
      .withArgs(batchId, controllerWallet.address, allowance, expiresAt);

    // Two separate >5k legs can draw from the SAME approved allowance without exceeding total
    await vault.connect(agent).rebalanceLiquidity(
      makeBatch("leg-a"), "USDC_VAULT", c1, "UG", c2, 8640n * 10n ** 6n, ugCustody, idem("leg-a"), batchId
    );
    await vault.connect(agent).rebalanceLiquidity(
      makeBatch("leg-b"), "USDC_VAULT", c1, "UG", c2, 9143n * 10n ** 6n, ugCustody, idem("leg-b"), batchId
    );
    expect(await vault.usedBatchAllowanceUSDC(batchId)).to.equal(17783n * 10n ** 6n);
    expect(await vault.usedAdminApprovals(batchId)).to.equal(false);

    // Attempt to exceed remaining approved allowance (20,000 - 17,783 = 2,217) -> blocked
    await expect(
      vault.connect(agent).rebalanceLiquidity(
        makeBatch("leg-c"), "USDC_VAULT", c1, "UG", c2, 5001n * 10n ** 6n, ugCustody, idem("leg-c"), batchId
      )
    ).to.be.revertedWith("ADMIN_APPROVAL_ALLOWANCE_EXCEEDED_OR_CONSUMED");
    expect(owner.address).to.not.equal(controllerWallet.address);
  });

  it("rejects forged signature, wrong signer, expired deadline and nonce replay on-chain", async function () {
    const { vault, agent, controllerWallet, outsider } = await deployFixture();
    const batchId = makeBatch("forge-batch");
    const allowance = 9000n * 10n ** 6n;
    const expiresAt = Math.floor(Date.now() / 1000) + 600;
    const nonce = idem("nonce-forge");

    // Wrong wallet signature
    const badSig = await signApproval(outsider, vault, batchId, allowance, expiresAt, nonce);
    await expect(vault.connect(agent).submitBatchApprovalWithSignature(batchId, allowance, expiresAt, nonce, badSig))
      .to.be.revertedWith("LP: controller role unauthorized");

    // Tampered allowance (signature was for different amount)
    const goodSig = await signApproval(controllerWallet, vault, batchId, allowance, expiresAt, nonce);
    await expect(vault.connect(agent).submitBatchApprovalWithSignature(batchId, allowance + 1n, expiresAt, nonce, goodSig))
      .to.be.revertedWith("LP: controller role unauthorized");

    // Expired signature
    const expiredAt = Math.floor(Date.now() / 1000) - 10;
    const expiredSig = await signApproval(controllerWallet, vault, batchId, allowance, expiredAt, idem("exp-nonce"));
    await expect(vault.connect(agent).submitBatchApprovalWithSignature(batchId, allowance, expiredAt, idem("exp-nonce"), expiredSig))
      .to.be.revertedWith("LP: approval signature expired");

    // Valid once, replay of nonce rejected
    await vault.connect(agent).submitBatchApprovalWithSignature(batchId, allowance, expiresAt, nonce, goodSig);
    await expect(vault.connect(agent).submitBatchApprovalWithSignature(makeBatch("other"), allowance, expiresAt, nonce, goodSig))
      .to.be.revertedWith("LP: approval nonce already used");
  });

  it("enforces controller RBAC on-chain: VIEWER role signature cannot unlock batch approvals", async function () {
    const { vault, agent, viewerWallet } = await deployFixture();
    expect(await vault.authorizedControllers(viewerWallet.address)).to.equal(true);
    expect(await vault.isAuthorizedController(viewerWallet.address)).to.equal(false);

    const batchId = makeBatch("viewer-attempt");
    const allowance = 15000n * 10n ** 6n;
    const expiresAt = Math.floor(Date.now() / 1000) + 600;
    const nonce = idem("viewer-nonce");
    const sig = await signApproval(viewerWallet, vault, batchId, allowance, expiresAt, nonce);

    await expect(vault.connect(agent).submitBatchApprovalWithSignature(batchId, allowance, expiresAt, nonce, sig))
      .to.be.revertedWith("LP: controller role unauthorized");
  });

  it("enforces rolling dailyLimitUSDC and resets on next UTC day", async function () {
    const { vault, agent, ugCustody, c1, c2 } = await deployFixture();
    await vault.setDailyLimitUSDC(9000n * 10n ** 6n);

    await vault.connect(agent).rebalanceLiquidity(
      makeBatch("day-1"), "USDC_VAULT", c1, "UG", c2, 4500n * 10n ** 6n, ugCustody, idem("day-1"), ethers.ZeroHash
    );
    await vault.connect(agent).rebalanceLiquidity(
      makeBatch("day-2"), "USDC_VAULT", c1, "UG", c2, 4500n * 10n ** 6n, ugCustody, idem("day-2"), ethers.ZeroHash
    );

    await expect(
      vault.connect(agent).rebalanceLiquidity(
        makeBatch("day-2b"), "USDC_VAULT", c1, "UG", c2, 1n * 10n ** 6n, ugCustody, idem("day-2b"), ethers.ZeroHash
      )
    ).to.be.revertedWith("EXCEEDS_DAILY_LIMIT_USDC");

    await expect(
      vault.connect(agent).attemptRebalance(
        makeBatch("day-2c"), "USDC_VAULT", c1, "UG", c2, 1n * 10n ** 6n, ugCustody, idem("day-2c"), ethers.ZeroHash
      )
    ).to.emit(vault, "PolicyViolationBlocked").withArgs(agent.address, 1n * 10n ** 6n, "EXCEEDS_DAILY_LIMIT_USDC");

    // Advance 1 day -> daily volume resets
    await ethers.provider.send("evm_increaseTime", [86400]);
    await ethers.provider.send("evm_mine", []);
    await vault.connect(agent).rebalanceLiquidity(
      makeBatch("day-3"), "USDC_VAULT", c1, "UG", c2, 4000n * 10n ** 6n, ugCustody, idem("day-3"), ethers.ZeroHash
    );
  });

  it("blocks on-chain exfiltration to unregistered/attacker wallet and emits attacker address", async function () {
    const { vault, agent, c1, c2 } = await deployFixture();
    const attacker = ethers.Wallet.createRandom().address;
    const attackerCorridor = ethers.encodeBytes32String("ATTACKER_UNKNOWN");

    await expect(
      vault.connect(agent).attemptRebalance(
        makeBatch("exfil"), "ROGUE_SMS", c1, "ATTACKER_UNKNOWN", attackerCorridor, 50000n * 10n ** 6n, attacker, idem("exfil"), ethers.ZeroHash
      )
    ).to.emit(vault, "PolicyViolationBlocked")
     .and.to.emit(vault, "UnauthorizedDestinationBlocked").withArgs(attacker, 50000n * 10n ** 6n, attackerCorridor);

    // Even if batch allowance exists, redirecting to wrong destination address is blocked on-chain
    const owner = (await ethers.getSigners())[0];
    await vault.setBatchApproval(makeBatch("dest-check"), true);
    await expect(
      vault.connect(agent).rebalanceLiquidity(
        makeBatch("dest-check-2"), "USDC_VAULT", c1, "UG", c2, 6000n * 10n ** 6n, attacker, idem("dest-check-2"), makeBatch("dest-check")
      )
    ).to.be.revertedWith("DESTINATION_NOT_REGISTERED_CORRIDOR_WALLET");
    expect(await owner.address).to.not.equal(attacker);
  });
});
