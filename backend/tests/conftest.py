import os
import tempfile

_tmp = os.path.join(tempfile.gettempdir(), f"lp_test_{os.getpid()}.db")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_tmp}"
os.environ["CHECKPOINT_DB_PATH"] = os.path.join(tempfile.gettempdir(), f"lp_ckpt_{os.getpid()}.db")
# Hermetic unit tests: never depend on a shared live Hardhat chain's state/daily limits (simulator mode for tests)
os.environ["EVM_RPC_URL"] = "http://127.0.0.1:18545"

import pytest


@pytest.fixture(scope="session", autouse=True)
async def setup_db():
    from app.database import engine, reset_database
    from app.agents.graph import close_checkpointer
    await reset_database()
    yield
    await close_checkpointer()
    await engine.dispose()
