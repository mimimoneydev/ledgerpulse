"""LedgerPulse environment settings, FX rates, and African corridor configurations."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent
EAT_OFFSET_HOURS = 3  # East Africa Time (UTC+3), used across Uganda & Kenya


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    APP_NAME: str = "LedgerPulse"
    VERSION: str = "1.0.0"
    DATABASE_URL: str = f"sqlite+aiosqlite:///{BASE_DIR / 'ledgerpulse.db'}"
    CHECKPOINT_DB_PATH: str = str(BASE_DIR / "ledgerpulse_checkpoints.db")
    FRONTEND_ORIGINS: list[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]

    # HITL and policy limits
    HUMAN_APPROVAL_THRESHOLD_USD: float = 5_000.0
    APPROVAL_HMAC_SECRET: str = os.getenv("APPROVAL_HMAC_SECRET", "ledgerpulse-dev-hmac-secret-2026")
    CONTROLLER_ROLES: list[str] = ["TREASURY_CONTROLLER", "CFO", "ADMIN"]

    # Idempotency TTL (seconds)
    IDEMPOTENCY_TTL_SECONDS: int = 86_400

    # Circuit breaker tuning
    CIRCUIT_FAILURE_THRESHOLD: int = 2
    CIRCUIT_RECOVERY_SECONDS: float = 45.0

    # EVM / Hardhat / Sepolia bridge
    EVM_RPC_URL: str = os.getenv("EVM_RPC_URL", "http://127.0.0.1:8545")
    # Standard public Hardhat account #0 (local testnet only)
    EVM_OWNER_KEY: str = os.getenv(
        "EVM_OWNER_KEY",
        "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80",
    )
    # Standard public Hardhat account #1 (local testnet AI operator)
    EVM_AGENT_KEY: str = os.getenv(
        "EVM_AGENT_KEY",
        "0x59c6995e998f97a5a0044966f0945389dc9e86dae88c7a8412f4603b6b78690d",
    )

    # Optional live sandbox credentials (system seamlessly falls back to simulator when absent)
    MTN_MOMO_SUBSCRIPTION_KEY: str | None = os.getenv("MTN_MOMO_SUBSCRIPTION_KEY")
    MTN_MOMO_API_USER: str | None = os.getenv("MTN_MOMO_API_USER")
    MTN_MOMO_API_KEY: str | None = os.getenv("MTN_MOMO_API_KEY")
    MTN_MOMO_BASE_URL: str = "https://sandbox.momodeveloper.mtn.com"
    MPESA_CONSUMER_KEY: str | None = os.getenv("MPESA_CONSUMER_KEY")
    MPESA_CONSUMER_SECRET: str | None = os.getenv("MPESA_CONSUMER_SECRET")
    MPESA_SHORTCODE: str | None = os.getenv("MPESA_SHORTCODE")
    MPESA_INITIATOR_NAME: str = os.getenv("MPESA_INITIATOR_NAME", "testapi")
    MPESA_INITIATOR_PASSWORD: str | None = os.getenv("MPESA_INITIATOR_PASSWORD")
    MPESA_SECURITY_CREDENTIAL: str | None = os.getenv("MPESA_SECURITY_CREDENTIAL")
    MPESA_BASE_URL: str = os.getenv("MPESA_BASE_URL", "https://sandbox.safaricom.co.ke")
    MPESA_WEBHOOK_BASE_URL: str = os.getenv("MPESA_WEBHOOK_BASE_URL", "https://your-public-tunnel.example.com")
    FLUTTERWAVE_BASE_URL: str = os.getenv("FLUTTERWAVE_BASE_URL", "https://api.flutterwave.com/v3")
    PAYSTACK_BASE_URL: str = os.getenv("PAYSTACK_BASE_URL", "https://api.paystack.co")
    FLUTTERWAVE_BANK_CODE: str = os.getenv("FLUTTERWAVE_BANK_CODE", "057")
    PAYSTACK_BANK_CODE: str = os.getenv("PAYSTACK_BANK_CODE", "057")
    PAYSTACK_RECIPIENT_CODE: str | None = os.getenv("PAYSTACK_RECIPIENT_CODE")
    # Paystack accounts are country-scoped: NG -> NGN/nuban, KE -> KES/mobile_money (bank_code MPESA)
    PAYSTACK_CURRENCY: str = os.getenv("PAYSTACK_CURRENCY", "NGN")
    PAYSTACK_RECIPIENT_TYPE: str = os.getenv("PAYSTACK_RECIPIENT_TYPE", "nuban")
    FLUTTERWAVE_ACCOUNT_NUMBER: str = os.getenv("FLUTTERWAVE_ACCOUNT_NUMBER", "1000000001")
    USE_LIVE_SANDBOX: bool = os.getenv("USE_LIVE_SANDBOX", "false").lower() == "true"
    MTN_SANDBOX_PAYEE_MSISDN: str = os.getenv("MTN_SANDBOX_PAYEE_MSISDN", "256770000001")
    SANDBOX_POLL_TIMEOUT_SECONDS: float = float(os.getenv("SANDBOX_POLL_TIMEOUT_SECONDS", "18"))
    SANDBOX_POLL_INTERVAL_SECONDS: float = float(os.getenv("SANDBOX_POLL_INTERVAL_SECONDS", "1.5"))

    # Inbound webhook authentication
    WEBHOOK_SECRET: str = os.getenv("WEBHOOK_SECRET", "ledgerpulse-webhook-dev-secret")

    # Live FX feed (with cache + deterministic fallback)
    FX_LIVE_ENABLED: bool = os.getenv("FX_LIVE_ENABLED", "true").lower() == "true"
    FX_API_URL: str = os.getenv("FX_API_URL", "https://open.er-api.com/v6/latest/USD")
    FX_CACHE_SECONDS: float = float(os.getenv("FX_CACHE_SECONDS", "60"))
    FLUTTERWAVE_SECRET_KEY: str | None = os.getenv("FLUTTERWAVE_SECRET_KEY")
    PAYSTACK_SECRET_KEY: str | None = os.getenv("PAYSTACK_SECRET_KEY")
    SEPOLIA_RPC_URL: str | None = os.getenv("SEPOLIA_RPC_URL")

    # LLM Flexibility (Section 4): auto -> OpenAI/Anthropic/Gemini if key present, else deterministic fallback
    LLM_PROVIDER: str = os.getenv("LLM_PROVIDER", "auto")
    LLM_MODEL: str | None = os.getenv("LLM_MODEL")
    OPENAI_API_KEY: str | None = os.getenv("OPENAI_API_KEY")
    ANTHROPIC_API_KEY: str | None = os.getenv("ANTHROPIC_API_KEY")
    GEMINI_API_KEY: str | None = os.getenv("GEMINI_API_KEY")
    # Optional OpenAI-compatible gateway overrides (e.g. OpenRouter, DashScope compatible-mode, local vLLM)
    OPENAI_BASE_URL: str | None = None
    ANTHROPIC_BASE_URL: str | None = None
    GEMINI_BASE_URL: str | None = None
    MAX_CYCLIC_REENTRIES: int = 1


settings = Settings()

# FX table: units of currency per 1 USD (and spread in basis points per rail)
FX_RATES_PER_USD: dict[str, float] = {
    "UGX": 3_700.0,
    "KES": 129.25,
    "NGN": 1_550.0,
    "USD": 1.0,
    "USDC": 1.0,
}

CORRIDOR_CONFIGS: dict[str, dict[str, Any]] = {
    "UG": {
        "name": "Uganda Domestic Corridor",
        "currency": "UGX",
        "country": "Uganda",
        "timezone": "EAT (UTC+3)",
        "rails": ["MTN_UG", "AIRTEL_UG", "STANBIC_UG"],
    },
    "KE": {
        "name": "Kenya Settlement Corridor",
        "currency": "KES",
        "country": "Kenya",
        "timezone": "EAT (UTC+3)",
        "rails": ["MPESA_KE"],
    },
    "NG": {
        "name": "Nigeria NGN Corridor",
        "currency": "NGN",
        "country": "Nigeria",
        "timezone": "WAT (UTC+1)",
        "rails": ["FLW_NG"],
    },
    "XBOUND": {
        "name": "Cross-Border Stablecoin Corridor",
        "currency": "USDC",
        "country": "Multi-Jurisdiction",
        "timezone": "24/7 On-chain",
        "rails": ["USDC_VAULT"],
    },
}

# Seeded enterprise treasury state
SEED_ACCOUNTS: list[dict[str, Any]] = [
    {
        "id": "MTN_UG",
        "name": "MTN MoMo Uganda",
        "rail": "MTN_MOMO",
        "currency": "UGX",
        "country": "Uganda",
        "corridor": "UG",
        "initial_balance": 185_000_000.0,
        "single_tranche_cap": 2_000_000.0,
        "settlement_sla_minutes": 2.0,
        "fee_bps": 145,          # 1.45% telco cash-in/disbursement cost
        "fx_spread_bps": 85,
        "msisdn": "+256 772 400 001",
    },
    {
        "id": "AIRTEL_UG",
        "name": "Airtel Money Uganda",
        "rail": "AIRTEL_MONEY",
        "currency": "UGX",
        "country": "Uganda",
        "corridor": "UG",
        "initial_balance": 42_000_000.0,
        "single_tranche_cap": 1_500_000.0,
        "settlement_sla_minutes": 3.5,
        "fee_bps": 130,
        "fx_spread_bps": 90,
        "msisdn": "+256 750 400 002",
    },
    {
        "id": "MPESA_KE",
        "name": "M-Pesa Kenya (Daraja)",
        "rail": "MPESA_DARAJA",
        "currency": "KES",
        "country": "Kenya",
        "corridor": "KE",
        "initial_balance": 3_800_000.0,
        "single_tranche_cap": 500_000.0,
        "settlement_sla_minutes": 1.8,
        "fee_bps": 110,
        "fx_spread_bps": 70,
        "msisdn": "+254 700 400 003",
    },
    {
        "id": "STANBIC_UG",
        "name": "Stanbic Bank Uganda RTGS",
        "rail": "STANBIC_RTGS",
        "currency": "UGX",
        "country": "Uganda",
        "corridor": "UG",
        "initial_balance": 620_000_000.0,
        "single_tranche_cap": 50_000_000.0,
        "settlement_sla_minutes": 45.0,
        "fee_bps": 12,           # cheap bank rail, but cutoff/freeze bound
        "fx_spread_bps": 25,
        "msisdn": "Stanbic Corporate 9030-1188",
    },
    {
        "id": "USDC_VAULT",
        "name": "On-Chain USDC Treasury Vault",
        "rail": "EVM_VAULT",
        "currency": "USDC",
        "country": "Global / EVM",
        "corridor": "XBOUND",
        "initial_balance": 120_000.0,
        "single_tranche_cap": 50_000_000.0,  # off-chain bridge cap; on-chain 5k cap still applies
        "settlement_sla_minutes": 0.3,
        "fee_bps": 5,            # gas + bridge fee ~5 bps
        "fx_spread_bps": 8,
        "msisdn": "EVM Vault 0x...",
    },
    # Optional NGN rail (zero opening balance, funded dynamically by rebalancing or FX bridge)
    {
        "id": "FLW_NG",
        "name": "Flutterwave NGN Settlement",
        "rail": "FLUTTERWAVE_NG",
        "currency": "NGN",
        "country": "Nigeria",
        "corridor": "NG",
        "initial_balance": 18_600_000.0,  # ~$12,000
        "single_tranche_cap": 5_000_000.0,
        "settlement_sla_minutes": 5.0,
        "fee_bps": 105,
        "fx_spread_bps": 140,
        "msisdn": "NGN Virtual Acct 0084129910",
    },
]
