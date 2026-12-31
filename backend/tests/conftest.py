import os
import tempfile

_tmp = os.path.join(tempfile.gettempdir(), f"lp_test_{os.getpid()}.db")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_tmp}"
os.environ["CHECKPOINT_DB_PATH"] = os.path.join(tempfile.gettempdir(), f"lp_ckpt_{os.getpid()}.db")
# Hermetic unit tests: never depend on a shared live Hardhat chain's state/daily limits (simulator mode for tests)
os.environ["EVM_RPC_URL"] = "http://127.0.0.1:18545"
# Hermetic tests: never call a real LLM even when backend/.env holds live provider keys.
# (Provider loops are exercised with httpx.MockTransport; live behaviour is covered by scripts/live_proofs.py.)
os.environ["LLM_PROVIDER"] = "deterministic"
os.environ["FX_LIVE_ENABLED"] = "false"
for _k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "LLM_MODEL", "OPENAI_BASE_URL", "ANTHROPIC_BASE_URL", "GEMINI_BASE_URL"):
    os.environ.pop(_k, None)

import pytest


@pytest.fixture(scope="session", autouse=True)
async def setup_db():
    from app.config import settings
    from app.database import engine, reset_database
    from app.agents.graph import close_checkpointer
    # Neutralise any live keys loaded from backend/.env into Settings as well
    settings.LLM_PROVIDER = "deterministic"
    settings.LLM_MODEL = None
    settings.OPENAI_API_KEY = None
    settings.ANTHROPIC_API_KEY = None
    settings.GEMINI_API_KEY = None
    settings.OPENAI_BASE_URL = None
    settings.ANTHROPIC_BASE_URL = None
    settings.GEMINI_BASE_URL = None
    settings.FX_LIVE_ENABLED = False
    # Never inherit live sandbox/payment credentials from backend/.env (tests mock the provider HTTP layer)
    settings.USE_LIVE_SANDBOX = False
    settings.PAYSTACK_SECRET_KEY = None
    settings.PAYSTACK_RECIPIENT_CODE = None
    settings.PAYSTACK_CURRENCY = "NGN"
    settings.PAYSTACK_RECIPIENT_TYPE = "nuban"
    settings.FLUTTERWAVE_SECRET_KEY = None
    settings.MTN_MOMO_SUBSCRIPTION_KEY = None
    settings.MTN_MOMO_API_USER = None
    settings.MTN_MOMO_API_KEY = None
    settings.MPESA_CONSUMER_KEY = None
    settings.MPESA_CONSUMER_SECRET = None
    settings.MPESA_SHORTCODE = None
    await reset_database()
    yield
    await close_checkpointer()
    await engine.dispose()
