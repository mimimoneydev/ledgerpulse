# Runtime Evidence — LedgerPulse P1 (live LLM + Sepolia)

Captured on **2026-12-31** (EAT, UTC+3) from the actual running stack: FastAPI backend (`uvicorn app.main:app` on `:8000`) + Next.js Command Center (`next dev` on `:3000`) + Sepolia RPC (`https://ethereum-sepolia-rpc.publicnode.com`) + a real LLM provider (`openai/gpt-4o-mini` through the OpenAI-compatible OpenRouter gateway). No mocks are involved in the live files below.

| File | What it proves |
|---|---|
| `api_health_live.json` | `GET /api/health` from the running backend: `status=ok`, `evm_mode=LIVE_SEPOLIA_EVM`, `evm_connected=true`, `llm.mode_label=OPENAI (openai/gpt-4o-mini)`, live EAT clock. |
| `api_supervisor_tools_live.json` | `GET /api/supervisor/tools`: LLM active + the 5 read-only tool JSON schemas. |
| `supervisor_plan_live.json` | `POST /api/supervisor/plan` (`auto_execute=false`) executed live: `planner_mode=llm_tool_calling:openai:openai/gpt-4o-mini`, 5 real tool calls (`get_balances`, `get_fx_rates` from `LIVE_OPEN_ER_API`, `get_burn_forecast`, `list_rails_health` showing `EVM=LIVE_SEPOLIA_EVM`, `get_open_timeouts`), validated `TreasuryDirective` for `MTN_UG $2,500`. |
| `supervisor_execute_PLAN-436B2121_response.json` | Raw response of `POST /api/supervisor/plan` with `auto_execute=true, run_sync=true` — the full agentic run: tool calls → directive → `execution.status=COMPLETED`, `plan_id=PLAN-436B2121`. |
| `plan_PLAN-436B2121.json`, `plan_PLAN-E533EBDF.json` | `GET /api/plans/{id}` for the two LLM-Supervisor-driven plans: full trace (`Supervisor · Native Tool-Calling` → 5 × `Tool Call · <name>` → Forecast → Routing → Policy Guard → Execution → Reconciliation), `settled_usd == total_usd`, `all_planned_funds_accounted=true`, on-chain tx hashes. `PLAN-E533EBDF` was triggered from the UI **Tool-Calling Supervisor** button. |
| `executed_plans_summary.json` | Compact summary extracted from `backend/ledgerpulse.db` for the three completed on-chain plans (`PLAN-436B2121` $3,000, `PLAN-5034F886` $1,200, `PLAN-E533EBDF` $800). |
| `sepolia_onchain_receipts.json` | Independent re-check against Sepolia RPC: chainId `11155111`, vault `0x2D32a4b5C11F9bEAb55057b80567BDFe54889FBA`, MockUSDC balance `114,999`, and receipts for all three settlement txs — `status=1`, gas `338,679` each, each containing an ERC20 `Transfer` of exactly 3,000 / 1,200 / 800 USDC from the vault to the UG corridor custody wallet `0xd0C132fddB09f4a34867999C10C162733C33e8ba`. |
| `eval_live_run.log` | Console output of `scripts/eval_agents.py --live --write-doc`: offline deterministic suite + live provider run, `EVAL_RESULT: PASS` (11/11 checks), live Investigator `MATCH` → suspense released via `llm:openai:openai/gpt-4o-mini`. Regenerates `docs/EVALUATION.md` + `docs/eval_report.json`. |
| `pytest_run.log` | `./.venv/bin/python -m pytest -q` → `37 passed`. |
| `live_transactions.json` | **Master record of all real transactions** (31 Dec 2026): MTN MoMo sandbox disbursement `660512578` (EUR 500, SUCCESSFUL), Paystack test transfer `TRF_8jlukiozq35wjket` (KES 100, success), and the three Sepolia settlements — each with independent verification result. |
| `mtn_sandbox_transaction.json` | Latest MTN MoMo sandbox disbursement proof + independent provider check: `GET /disbursement/v1_0/transfer/db023aaf-5add-4080-ac9e-726f7d623d9f` → `{"status":"SUCCESSFUL","financialTransactionId":"660512578","amount":"500","currency":"EUR","payee":{"partyId":"256770000001"}}`. |
| `etherscan_verification.json` | Live fetch of all three `sepolia.etherscan.io/tx/...` pages: HTTP 200 and status **Success** for `0x835ba737…`, `0x764a2bfb…`, `0x8b67e0b3…`. |
| `live_proofs_run.log` | Console output of `scripts/live_proofs.py --all`: **sepolia PASS**, **mtn_sandbox PASS** (`SETTLED`, latest `financialTransactionId 660512578`, 500 EUR, `simulated=false`), **paystack PASS** (`SETTLED`, latest `TRF_8jlukiozq35wjket`, KES 100, `simulated=false`). |
| `paystack_account_diagnosis.json` | Paystack debugging trail and resolution: test key valid; account is Kenya (KES-only); initial `400 You cannot initiate third party payouts` → after enabling Transfers → `insufficient_balance` → funded test-mode KES balance with simulated test card → `status=otp` (transfer OTP) → OTP disabled → `status=success`. |
| `paystack_transfer_success.json` | Verified Paystack test transfer fetched from `GET /transfer/{code}`: latest `TRF_8jlukiozq35wjket`, `status=success`, KES 100 (10000 subunit), fee KES 20, M-Pesa recipient `0708993090` (`RCP_fhl55pwjqgtwvea`), reference `PS-LP-PS-1798705235-f9033c`, plus full transfer history (3 successful, 1 expired OTP attempt). |
| `sepolia_deploy.log` | `npx hardhat run --network sepolia scripts/deploy.ts` output: deployed addresses, agent operator, corridor custody wallets, controller enrollment, `explorerBaseUrl`. |
| `backend_runtime_uvicorn.log`, `frontend_runtime_next.log` | Server logs of the backend/frontend processes used for the live run and screenshots. |
| `supervisor_execute_before_gas_fix_failed.json` | The earlier failed execution (`PARTIALLY_COMPLETED`, 6 failed tranches, no tx) kept as evidence of the gas-limit bug found during the live run and fixed in `web3_vault._send_tx_sync`. |

## On-chain links (Sepolia, chainId 11155111)

- Vault: https://sepolia.etherscan.io/address/0x2D32a4b5C11F9bEAb55057b80567BDFe54889FBA
- MockUSDC: https://sepolia.etherscan.io/address/0x32BC3202d410d4aE76C1f973517B13986Ac967cF
- Settlement $3,000 (LLM Supervisor, `PLAN-436B2121`): https://sepolia.etherscan.io/tx/0x835ba7370d6a98d9daea346b20a53730283c8746adfb8e146c2b10482fb64f36
- Settlement $1,200 (`PLAN-5034F886`): https://sepolia.etherscan.io/tx/0x764a2bfb36be34d4d2406fba43481a53ec8cc4fff79bfad762d98f50f0b4e7b0
- Settlement $800 (UI Tool-Calling Supervisor, `PLAN-E533EBDF`): https://sepolia.etherscan.io/tx/0x8b67e0b370e5fa06e05e2a1ca531953829f64a405abccd980dbf71df6398ae2b
- MTN MoMo sandbox disbursement: `financialTransactionId 817042917`, X-Reference-Id `9a30dec7…` (sandbox, 500 EUR, `SETTLED`) — see `live_proofs_run.log`
- Paystack test transfer: `TRF_va1iffd8ordzgnh1` — `status=success`, KES 100 to M-Pesa test recipient `0708993090` (test mode; `paystack_transfer_success.json`)

Video evidence addendum: [`video_evidence_addendum.md`](video_evidence_addendum.md) (transcript + timestamps of the chapter appended to `LedgerPulse_Hackathon_Demo.mp4`, 2:46 → 4:12).

Screenshots of the running UI: [`../screenshot-supervisor-toolcalling.png`](../screenshot-supervisor-toolcalling.png), [`../screenshot-supervisor-dag.png`](../screenshot-supervisor-dag.png).

## Reproduce

```bash
# 1. Backend with live LLM + Sepolia (needs backend/.env, gitignored)
cd backend && ./.venv/bin/python -B -m uvicorn app.main:app --host 127.0.0.1 --port 8000
curl -s http://127.0.0.1:8000/api/health
curl -s http://127.0.0.1:8000/api/supervisor/tools
curl -s -X POST http://127.0.0.1:8000/api/supervisor/plan -H 'Content-Type: application/json' \
  -d '{"text":"Top up MTN Uganda with $2,500 from the USDC vault, avoiding banks, budget cap $3,000","auto_execute":false}'

# 2. Frontend
cd frontend && npm run dev    # http://127.0.0.1:3000

# 3. Evals and proofs
cd backend
./.venv/bin/python -B scripts/eval_agents.py --live --write-doc
SEPOLIA_SETTLEMENT_TX=0x835ba7370d6a98d9daea346b20a53730283c8746adfb8e146c2b10482fb64f36 \
  ./.venv/bin/python -B scripts/live_proofs.py --sepolia --out ../docs/live_proofs.json
./.venv/bin/python -B -m pytest -q
```

> No credentials are stored in this folder: `backend/.env` and `contracts/.env` are gitignored and were excluded from the commit.
