#!/usr/bin/env bash
# LedgerPulse — One-command local startup (EVM node + FastAPI + Next.js Command Center)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY312="$(command -v python3.12 || echo python3)"
LOG_DIR="$ROOT/.logs"
mkdir -p "$LOG_DIR"
PIDS=()

cleanup() {
  echo ""
  echo "Stopping LedgerPulse services..."
  for pid in "${PIDS[@]:-}"; do
    [ -n "${pid:-}" ] && kill "$pid" 2>/dev/null || true
  done
  wait 2>/dev/null || true
}
trap cleanup EXIT INT TERM

require_port_free() {
  local port="$1" label="$2"
  if command -v lsof >/dev/null 2>&1 && [ -n "$(lsof -ti tcp:$port 2>/dev/null || true)" ]; then
    echo "ERROR: Port $port ($label) is already in use."
    echo "       Stop the existing process or run on a clean terminal (or set FORCE_RESTART=1 to kill listeners on 3000/8000/8545)."
    if [ "${FORCE_RESTART:-0}" = "1" ]; then
      lsof -ti tcp:$port | xargs kill 2>/dev/null || true
      sleep 1
    else
      exit 1
    fi
  fi
}

require_port_free 8545 "Hardhat EVM RPC"
require_port_free 8000 "FastAPI Backend"
require_port_free 3000 "Next.js Command Center"

echo "==> [1/4] Starting local Hardhat EVM node on :8545"
cd "$ROOT/contracts"
export NODE_OPTIONS=""
if [ ! -d node_modules ]; then npm install --no-audit --no-fund; fi
./node_modules/.bin/hardhat node --hostname 127.0.0.1 --port 8545 > "$LOG_DIR/hardhat.log" 2>&1 &
PIDS+=("$!")

# Poll JSON-RPC readiness (no blind fixed sleeps)
python3 - <<'PY'
import json, time, urllib.request
for _ in range(60):
    try:
        req = urllib.request.Request("http://127.0.0.1:8545", data=b'{"jsonrpc":"2.0","method":"eth_chainId","params":[],"id":1}', headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=2) as r:
            if json.loads(r.read()).get("result"):
                break
    except Exception:
        time.sleep(1)
else:
    raise SystemExit("Hardhat RPC did not become ready within 60s — check .logs/hardhat.log")
PY
./node_modules/.bin/hardhat run --network localhost scripts/deploy.ts

echo "==> [2/4] Starting FastAPI + LangGraph backend on :8000"
cd "$ROOT/backend"
if [ ! -d .venv ]; then "$PY312" -m venv .venv; fi
./.venv/bin/pip install -q -r requirements.txt
PYTHONDONTWRITEBYTECODE=1 ./.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 > "$LOG_DIR/backend.log" 2>&1 &
PIDS+=("$!")

python3 - <<'PY'
import time, urllib.request
for _ in range(45):
    try:
        with urllib.request.urlopen("http://127.0.0.1:8000/api/health", timeout=2) as r:
            if r.status == 200:
                break
    except Exception:
        time.sleep(1)
else:
    raise SystemExit("Backend did not become ready within 45s — check .logs/backend.log")
PY

echo "==> [3/4] Building & starting Next.js Command Center on :3000"
cd "$ROOT/frontend"
if [ ! -d node_modules ]; then npm install --no-audit --no-fund; fi
npm run build
./node_modules/.bin/next start -p 3000 > "$LOG_DIR/frontend.log" 2>&1 &
PIDS+=("$!")

echo ""
echo "=============================================================="
echo "  LedgerPulse Command Center  ->  http://localhost:3000"
echo "  FastAPI Interactive Docs    ->  http://localhost:8000/docs"
echo "  Local Hardhat EVM JSON-RPC  ->  http://localhost:8545"
echo "=============================================================="
echo "Press Ctrl+C to stop all services."
wait
