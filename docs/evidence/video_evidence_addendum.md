# Video Evidence Addendum — transcript & timestamps

_Appended chapter of `LedgerPulse_Hackathon_Demo.mp4` (release v1.0.0). Original demo (0:00–2:46.6) is untouched; the evidence chapter runs 2:46.6–4:12.1 (85.5 s)._

| Time (video) | Narration / caption |
|---|---|
| 2:47.14 | Now — the proof. Real transactions, executed by LedgerPulse's own adapters. |
| 2:52.29 | MTN MoMo. Paystack. And Sepolia, on-chain. |
| 2:56.84 | First, MTN MoMo. The disbursement adapter called the real MTN sandbox API. |
| 3:02.96 | Five hundred euro settled to the test wallet — provider status: SUCCESSFUL. |
| 3:07.82 | Financial Transaction ID: 660512578. |
| 3:13.72 | Re-queried from MTN, the transfer still reports SUCCESSFUL. |
| 3:18.06 | Next, Paystack — a real test transfer to an M-Pesa recipient in Kenya. |
| 3:23.38 | One hundred shillings moved to M-Pesa test number 0708993090. |
| 3:30.38 | Paystack confirms: status success, fee twenty shillings, not simulated. |
| 3:35.89 | On Sepolia, the vault settled three real transactions — all marked Success on Etherscan. |
| 3:41.64 | Three thousand USDC, proposed by the LLM Supervisor's directive. |
| 3:46.44 | Twelve hundred to Airtel. Eight hundred to MTN, from the Tool-Calling Supervisor button. |
| 3:51.92 | Blocks 12,447,572 · 12,447,581 · 12,447,583 — the vault now holds 114,999 USDC. |
| 4:00.39 | Three rails. Three verified successes. Every receipt saved in the repository. |
| 4:06.22 | Demos show intent. Settled transactions prove the application works. |

## Data shown on screen

- **MTN MoMo sandbox disbursement** — financialTransactionId `660512578`, EUR 500.00, payee MSISDN `256770000001`, X-Reference-Id `db023aaf-5add-4080-ac9e-726f7d623d9f`, reference `LP-LIVE-1798705234`, status `SUCCESSFUL`, re-queried via `GET /disbursement/v1_0/transfer/{x-ref}` → `HTTP 200 OK`; earlier disbursements `1340002249`, `817042917`, `363185865`.
- **Paystack test transfer (Kenya, KES, M-Pesa)** — transfer_code `TRF_8jlukiozq35wjket`, KES 100.00 (fee KES 20.00), recipient `0708993090` (`RCP_fhl55pwjqgtwvea`, `mobile_money`), reference `PS-LP-PS-1798705235-f9033c`, `domain: test`, `simulated: false`, verified via `GET /transfer/{code}` → `status: success`; earlier transfers `TRF_va1iffd8ordzgnh1`, `TRF_e3wf90u88xvyhyqt`.
- **Sepolia on-chain settlements (Etherscan: Success)** — `3,000 USDC` tx `0x835ba7370d6a98d9daea346b20a53730283c8746adfb8e146c2b10482fb64f36` block `12,447,572` (PLAN-436B2121); `1,200 USDC` tx `0x764a2bfb36be34d4d2406fba43481a53ec8cc4fff79bfad762d98f50f0b4e7b0` block `12,447,581` (PLAN-5034F886); `800 USDC` tx `0x8b67e0b370e5fa06e05e2a1ca531953829f64a405abccd980dbf71df6398ae2b` block `12,447,583` (PLAN-E533EBDF); vault `0x2D32a4b5C11F9bEAb55057b80567BDFe54889FBA`, 114,999 MockUSDC remaining.

Sources: `docs/live_proofs.json`, `docs/evidence/live_transactions.json`, `docs/evidence/mtn_sandbox_transaction.json`, `docs/evidence/paystack_transfer_success.json`, `docs/evidence/sepolia_onchain_receipts.json`, `docs/evidence/etherscan_verification.json`.
