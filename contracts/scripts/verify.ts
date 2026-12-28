import { run } from "hardhat";
import * as fs from "fs";
import * as path from "path";

async function main() {
  const depPath = path.join(process.env.LP_EXPORT_ROOT || path.resolve(__dirname, "../.."), "backend", "app", "contracts", "deployment.json");
  const dep = JSON.parse(fs.readFileSync(depPath, "utf8"));
  console.log("Verifying MockUSDC at", dep.MockUSDC);
  try {
    await run("verify:verify", { address: dep.MockUSDC, constructorArguments: [dep.deployer] });
  } catch (e: any) {
    console.log("MockUSDC verify note:", e?.message || e);
  }
  console.log("Verifying LedgerPulseTreasuryVault at", dep.LedgerPulseTreasuryVault);
  await run("verify:verify", { address: dep.LedgerPulseTreasuryVault, constructorArguments: [dep.MockUSDC, dep.deployer] });
  console.log("Verification complete. Vault explorer:", (dep.explorerBaseUrl || "") + "/address/" + dep.LedgerPulseTreasuryVault);
}

main().catch((e) => { console.error(e); process.exitCode = 1; });
