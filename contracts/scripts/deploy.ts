import { ethers } from "hardhat";
import * as fs from "fs";
import * as path from "path";

const HARDHAT_MNEMONIC = "test test test test test test test test test test test junk";

function deriveHardhatWallet(index: number) {
  return ethers.HDNodeWallet.fromPhrase(HARDHAT_MNEMONIC, null, `m/44'/60'/0'/0/${index}`);
}

async function main() {
  const signers = await ethers.getSigners();
  const deployer = signers[0];
  const agent = signers[1];

  console.log("Deploying LedgerPulse contracts with deployer:", deployer.address);

  const externalToken = process.env.TOKEN_ADDRESS || "";
  const MockUSDC = await ethers.getContractFactory("MockUSDC");
  const usdc = externalToken
    ? await ethers.getContractAt("MockUSDC", externalToken)
    : await MockUSDC.deploy(deployer.address);
  await usdc.waitForDeployment();

  const Vault = await ethers.getContractFactory("LedgerPulseTreasuryVault");
  const vault = await Vault.deploy(await usdc.getAddress(), deployer.address);
  await vault.waitForDeployment();

  // Authorize AI agent operator (gas/relayer signer — never human approval authority)
  const agentAddress = process.env.AGENT_WALLET_ADDRESS || agent?.address || deployer.address;
  await (await vault.setAuthorizedAgent(agentAddress, true)).wait();

  // Seed 120,000 USDC of REAL vault USDC into USDC_VAULT corridor (1:1 token-backed)
  const fundAmount = ethers.parseUnits(process.env.SEED_USDC_AMOUNT || "120000", 6);
  if (!externalToken) {
    await (await usdc.mint(deployer.address, fundAmount)).wait();
  } else {
    const bal = await usdc.balanceOf(deployer.address);
    if (bal < fundAmount) throw new Error(`External token balance too low to seed vault: have ${bal}, need ${fundAmount}`);
  }
  await (await usdc.approve(await vault.getAddress(), fundAmount)).wait();
  await (await vault.fundCorridor(ethers.encodeBytes32String("USDC_VAULT"), fundAmount)).wait();

  // Owner-registered corridor off-ramp custody wallets (distinct from agent EOA — agent cannot self-deal)
  const corridorCustodySeeds: Record<string, string> = {
    UG: "lp-corridor-custody-ug",
    KE: "lp-corridor-custody-ke",
    NG: "lp-corridor-custody-ng",
    XBOUND: "lp-corridor-custody-xbound",
  };
  const corridorDestinations: Record<string, string> = {};
  for (const [code, seedLabel] of Object.entries(corridorCustodySeeds)) {
    const w = new ethers.Wallet(ethers.keccak256(ethers.toUtf8Bytes(seedLabel)));
    corridorDestinations[code] = w.address;
    await (await vault.setCorridorDestination(ethers.encodeBytes32String(code), w.address)).wait();
  }
  await (await vault.setCorridorDestination(ethers.encodeBytes32String("USDC_VAULT"), deployer.address)).wait();

  // Demo controller identities (secp256k1 keys exported ONLY to frontend for browser signing — never backend)
  const controllerSpecs = [
    { index: 3, name: "A. Nakaweesi", role: "TREASURY_CONTROLLER" },
    { index: 4, name: "D. Kiprop", role: "CFO" },
    { index: 5, name: "Intern M. (RBAC Test)", role: "VIEWER" },
  ];
  const publicControllers: Array<{ name: string; role: string; address: string }> = [];
  const frontendControllers: Array<{ name: string; role: string; address: string; privateKey: string }> = [];

  for (const spec of controllerSpecs) {
    const w = deriveHardhatWallet(spec.index);
    await (await vault.setControllerRole(w.address, spec.role, true)).wait();
    publicControllers.push({ name: spec.name, role: spec.role, address: w.address });
    frontendControllers.push({ name: spec.name, role: spec.role, address: w.address, privateKey: w.privateKey });
    console.log(`Enrolled controller: ${spec.name} (${spec.role}) -> ${w.address}`);
  }

  const network = await ethers.provider.getNetwork();
  const deployment = {
    network: network.name,
    chainId: Number(network.chainId),
    deployer: deployer.address,
    agentOperator: agentAddress,
    MockUSDC: await usdc.getAddress(),
    LedgerPulseTreasuryVault: await vault.getAddress(),
    corridorDestinations,
    controllers: publicControllers,
    explorerBaseUrl: Number(network.chainId) === 11155111 ? "https://sepolia.etherscan.io" : null,
    deployedAt: new Date().toISOString(),
  };

  const rootDir = process.env.LP_EXPORT_ROOT || path.resolve(__dirname, "../..");
  const backendDir = path.join(rootDir, "backend", "app", "contracts");
  const frontendDir = path.join(rootDir, "frontend", "src", "lib", "contracts");
  fs.mkdirSync(backendDir, { recursive: true });
  fs.mkdirSync(frontendDir, { recursive: true });

  const vaultArtifact = await ethers.getContractFactory("LedgerPulseTreasuryVault");
  const usdcArtifact = await ethers.getContractFactory("MockUSDC");

  for (const dir of [backendDir, frontendDir]) {
    fs.writeFileSync(path.join(dir, "deployment.json"), JSON.stringify(deployment, null, 2));
    fs.writeFileSync(
      path.join(dir, "LedgerPulseTreasuryVault.json"),
      JSON.stringify({ address: deployment.LedgerPulseTreasuryVault, abi: vaultArtifact.interface.formatJson() }, null, 2)
    );
    fs.writeFileSync(
      path.join(dir, "MockUSDC.json"),
      JSON.stringify({ address: deployment.MockUSDC, abi: usdcArtifact.interface.formatJson() }, null, 2)
    );
  }

  // Public controller directory (NO private keys) for backend role lookup in offline simulator mode
  fs.writeFileSync(path.join(backendDir, "controllers.json"), JSON.stringify(publicControllers, null, 2));
  // Browser-held demo controller keys (ONLY in frontend; never sent to backend)
  fs.writeFileSync(path.join(frontendDir, "demoControllers.json"), JSON.stringify(frontendControllers, null, 2));

  console.log("Deployment complete:", JSON.stringify(deployment, null, 2));
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
