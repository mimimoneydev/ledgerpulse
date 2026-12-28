import os
import tempfile

_tmp = os.path.join(tempfile.gettempdir(), f"lp_test_{os.getpid()}.db")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_tmp}"
os.environ["CHECKPOINT_DB_PATH"] = os.path.join(tempfile.gettempdir(), f"lp_ckpt_{os.getpid()}.db")
