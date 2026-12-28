#!/usr/bin/env bash
# Deploy LedgerPulseTreasuryVault + MockUSDC (or external TOKEN_ADDRESS) to Sepolia and verify on Etherscan.
# Required env in contracts/.env or shell:
#   SEPOLIA_RPC_URL, DEPLOYER_PRIVATE_KEY, ETHERSCAN_API_KEY
# Optional env:
#   AGENT_WALLET_ADDRESS, TOKEN_ADDRESS (existing ERC20 USDC — skip MockUSDC deploy), SEED_USDC_AMOUNT
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT/contracts"

: "${SEPOLIA_RPC_URL:?Set SEPOLIA_RPC_URL first}"
: "${DEPLOYER_PRIVATE_KEY:?Set DEPLOYER_PRIVATE_KEY first}"
: "${ETHERSCAN_API_KEY:?Set ETHERSCAN_API_KEY first}"

export NODE_OPTIONS="${NODE_OPTIONS:-}"
echo "==> Deploying to Sepolia (chainId 11155111)…"
npx hardhat run --network sepolia scripts/deploy.ts

echo "==> Verifying contracts on Etherscan Sepolia…"
npx hardhat run --network sepolia scripts/verify.ts

echo "==> Done. deployment.json exported with Etherscan explorer URLs to backend & frontend."
