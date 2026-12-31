"""Provision MTN MoMo sandbox API User and API Key (one-time setup).

Usage:
  python scripts/provision_mtn_sandbox.py --subscription-key <PRIMARY_KEY_FROM_MOMODEVELOPER> [--write]

Never writes to .env unless --write is passed explicitly.
"""
import argparse
import sys
import time
import uuid
from pathlib import Path

import requests

BASE = "https://sandbox.momodeveloper.mtn.com"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--subscription-key", required=True)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()

    headers = {"Ocp-Apim-Subscription-Key": args.subscription_key, "Content-Type": "application/json"}
    ref_id = str(uuid.uuid4())
    r = requests.post(f"{BASE}/v1_0/apiuser", headers={**headers, "X-Reference-Id": ref_id}, json={"providerCallbackHost": "localhost"}, timeout=20)
    if r.status_code != 201:
        print(f"Failed creating API user: HTTP {r.status_code} {r.text}")
        sys.exit(1)
    # MTN MoMo: the API key is CREATED with POST (a GET returns 404 Resource Not Found).
    kr = None
    for attempt in range(5):
        kr = requests.post(f"{BASE}/v1_0/apiuser/{ref_id}/apikey", headers={"Ocp-Apim-Subscription-Key": args.subscription_key}, timeout=20)
        if kr.status_code in (200, 201):
            break
        time.sleep(2)
    kr.raise_for_status()
    api_key = kr.json()["apiKey"]
    lines = (
        "\nUSE_LIVE_SANDBOX=true\n"
        f"MTN_MOMO_SUBSCRIPTION_KEY={args.subscription_key}\n"
        f"MTN_MOMO_DISBURSEMENT_SUBSCRIPTION_KEY={args.subscription_key}\n"
        f"MTN_MOMO_API_USER={ref_id}\n"
        f"MTN_MOMO_API_KEY={api_key}\n"
    )
    print("Generated MTN MoMo sandbox credentials:\n" + lines)
    if args.write:
        env_path = Path(__file__).resolve().parent.parent / ".env"
        existing = env_path.read_text() if env_path.exists() else ""
        env_path.write_text(existing + lines)
        print(f"Appended to {env_path}")


if __name__ == "__main__":
    main()
