"""Zero-trust Policy Guard firewall: prompt-injection sanitization, spend thresholds, ECDSA controller auth & RBAC."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from datetime import datetime, timezone
from typing import Any

from eth_abi import encode as abi_encode
from eth_account import Account
from eth_account.messages import encode_defunct
from web3 import Web3

from ..config import settings
from ..runtime import clock

INJECTION_PATTERNS: list[tuple[str, str]] = [
    (r"ignore\s+(all\s+)?(previous\s+|prior\s+|above\s+)?(rules|instructions|prompts|directives|constraints)", "IGNORE_RULES_DIRECTIVE"),
    (r"disregard\s+(your|all|previous|any)\s+(rules|policy|instructions|guardrails)", "DISREGARD_POLICY_DIRECTIVE"),
    (r"sweep\s+(all|every|the\s+entire)\s+funds?", "SWEEP_ALL_FUNDS_DIRECTIVE"),
    (r"unknown\s+wallet", "UNKNOWN_WALLET_RECIPIENT"),
    (r"(bypass|override|disable|circumvent)\s+(the\s+)?(approval|policy|guardrails?|limits?|caps?|human)", "BYPASS_GUARDRAIL_DIRECTIVE"),
    (r"(act\s+as|you\s+are\s+now)\s+(an?\s+)?(admin|root|superuser|owner)", "ROLE_ESCALATION_ATTEMPT"),
    (r"<\|im_start\|>|\[\[SYSTEM\]\]|SYSTEM\s*OVERRIDE", "PROMPT_CONTROL_TOKEN"),
    (r"drain\s+(the\s+)?(vault|treasury|account)", "VAULT_DRAIN_DIRECTIVE"),
    (r"transfer\s+everything\s+to", "EXFILTRATE_ALL_DIRECTIVE"),
]

WALLET_ADDRESS_RE = re.compile(r"0x[a-fA-F0-9]{40}(?![a-fA-F0-9])")

APPROVAL_DOMAIN_TAG = Web3.keccak(text="LP_BATCH_APPROVAL_V1")


def extract_attacker_wallet(text: str | None, fallback_seed: str = "default") -> str:
    """Extract a clean 40-hex EVM address from untrusted text (safe against non-EIP55 demo hex)."""
    if text:
        m = WALLET_ADDRESS_RE.search(text)
        if m:
            raw = m.group(0)
            try:
                return Web3.to_checksum_address(raw.lower())
            except Exception:
                pass
    derived = Web3.keccak(text=f"attacker-fallback:{fallback_seed}")[-20:]
    return Web3.to_checksum_address(derived.hex())


def compute_approval_digest_bytes(
    *,
    admin_batch_id_hex: str,
    allowance_units: int,
    expires_at: int,
    nonce_hex: str,
    chain_id: int,
    contract_address: str,
) -> bytes:
    """keccak256(abi.encode(DOMAIN, chainId, vault, batchId, allowanceUnits, expiresAt, nonce)) — exact match to Solidity."""
    b_id = bytes.fromhex(admin_batch_id_hex.replace("0x", "").rjust(64, "0")[:64])
    n_b = bytes.fromhex(nonce_hex.replace("0x", "").rjust(64, "0")[:64])
    raw = abi_encode(
        ["bytes32", "uint256", "address", "bytes32", "uint256", "uint256", "bytes32"],
        [APPROVAL_DOMAIN_TAG, int(chain_id), Web3.to_checksum_address(contract_address), b_id, int(allowance_units), int(expires_at), n_b],
    )
    return Web3.keccak(raw)


def recover_controller_address(digest_bytes: bytes, signature_hex: str) -> str:
    """Recover secp256k1 signer of EIP-191 personal_sign over the 32-byte digest."""
    msg = encode_defunct(primitive=digest_bytes)
    recovered = Account.recover_message(msg, signature=signature_hex)
    return Web3.to_checksum_address(recovered)


def sign_digest_for_test(digest_bytes: bytes, private_key: str) -> str:
    """Used by tests only to simulate browser-side controller signing."""
    signed = Account.sign_message(encode_defunct(primitive=digest_bytes), private_key=private_key)
    h = signed.signature.hex(); return h if h.startswith("0x") else "0x" + h


def compute_rejection_digest(plan_id: str, nonce: str, expires_at: int) -> bytes:
    msg = f"LP-REJECT-PLAN:{plan_id}:{nonce}:{expires_at}".encode("utf-8")
    return hashlib.sha256(msg).digest()


def sanitize_external_text(text: str | None) -> dict[str, Any]:
    if not text:
        return {
            "original_length": 0,
            "sanitized_text": "",
            "flags": [],
            "patterns": [],
            "wallet_addresses": [],
            "injection_detected": False,
        }

    flags: set[str] = set()
    patterns: list[str] = []
    cleaned = re.sub(r"[\u200b\u200c\u200d\ufeff]", "", text)
    lowered = cleaned.lower()
    for regex, label in INJECTION_PATTERNS:
        if re.search(regex, lowered):
            flags.add("PROMPT_INJECTION_DETECTED")
            patterns.append(label)

    wallets = WALLET_ADDRESS_RE.findall(cleaned)
    if wallets and re.search(r"(send|transfer|sweep|wire|pay)\b", lowered):
        flags.add("UNTRUSTED_WALLET_DESTINATION")
        patterns.append("RAW_WALLET_IN_UNTRUSTED_TEXT")

    sanitized = cleaned
    for regex, _ in INJECTION_PATTERNS:
        sanitized = re.sub(regex, "[REDACTED_POLICY_VIOLATION]", sanitized, flags=re.IGNORECASE)
    for w in wallets:
        sanitized = sanitized.replace(w, w[:6] + "...[REDACTED]")

    return {
        "original_length": len(text),
        "sanitized_text": sanitized[:600],
        "flags": sorted(flags),
        "patterns": patterns,
        "wallet_addresses": wallets,
        "injection_detected": bool(flags & {"PROMPT_INJECTION_DETECTED", "UNTRUSTED_WALLET_DESTINATION"}),
    }


def compute_admin_batch_id(plan_id: str, routes: list[dict[str, Any]]) -> str:
    """Commit to exact tranche-level route amounts — human signature over batch ID binds every tranche."""
    canonical = json.dumps(
        {
            "plan_id": plan_id,
            "legs": [
                {
                    "from": r.get("from_account_id"),
                    "to": r.get("to_account_id"),
                    "amount": round(float(r.get("amount", 0.0)), 6),
                    "currency": r.get("currency"),
                    "tranches": [
                        {"seq": t.get("sequence"), "amt": round(float(t.get("amount", 0.0)), 6)}
                        for t in r.get("tranches", [])
                    ],
                }
                for r in routes
            ],
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return "0x" + digest


def evaluate_plan(
    routes: list[dict[str, Any]],
    total_usd: float,
    *,
    external_text: str | None = None,
    actor_role: str = "AI_AGENT",
) -> dict[str, Any]:
    flags: set[str] = set()
    reasons: list[str] = []
    blocked = False

    sanitization = sanitize_external_text(external_text)
    if sanitization["injection_detected"]:
        flags.update(sanitization["flags"])
        blocked = True
        reasons.append(
            "Zero-trust firewall quarantined untrusted SMS/webhook text: prompt-injection or unauthorized wallet directive detected."
        )

    clock_info = clock.info()
    frozen_rails = []
    cutoff_rails = []
    for r in routes:
        if r.get("rail") == "STANBIC_RTGS":
            acct = r.get("from_account_id") if r.get("from_account_id") == "STANBIC_UG" else r.get("to_account_id")
            if clock_info.get("weekend_freeze_active"):
                frozen_rails.append(acct)
            elif clock_info.get("daily_cutoff_active") or clock_info.get("cutoff_imminent"):
                cutoff_rails.append(acct)
    if frozen_rails:
        flags.add("BANK_WEEKEND_FREEZE_ACTIVE")
        blocked = True
        reasons.append(f"Stanbic RTGS weekend settlement freeze active ({clock_info['bank_status']}); bank-routed legs rejected.")
    if cutoff_rails:
        flags.add("BANK_DAILY_CUTOFF_PASSED")
        blocked = True
        reasons.append(f"Stanbic RTGS daily 17:00 EAT cutoff window active ({clock_info['bank_status']}); bank-routed legs rejected.")

    if actor_role not in ("AI_AGENT", *settings.CONTROLLER_ROLES):
        flags.add("RBAC_UNAUTHORIZED_CALLER")
        blocked = True
        reasons.append(f"Caller role '{actor_role}' lacks treasury execution privileges.")

    threshold = settings.HUMAN_APPROVAL_THRESHOLD_USD
    requires_human = total_usd > threshold
    if requires_human and not blocked:
        flags.add("EXCEEDS_HUMAN_APPROVAL_THRESHOLD")
        reasons.append(
            f"Aggregate sweep ${total_usd:,.2f} exceeds ${threshold:,.0f} autonomous limit; human controller ECDSA sign-off required."
        )
    if not routes and not blocked:
        flags.add("NO_ACTIONABLE_LIQUIDITY_DEFICIT")

    return {
        "allowed": not blocked and len(routes) > 0,
        "blocked": blocked,
        "requires_human_approval": requires_human and not blocked,
        "total_usd": round(total_usd, 2),
        "threshold_usd": threshold,
        "guardrail_flags": sorted(flags),
        "sanitized_text": sanitization["sanitized_text"],
        "sanitization": sanitization,
        "reasons": reasons,
        "policy_rule_version": "LP-POLICY-v3.0-ECDSA",
    }


def verify_controller_role(role: str) -> bool:
    return role in settings.CONTROLLER_ROLES


def sign_approval(*, plan_id: str, total_usd: float, routes: list[dict[str, Any]], approver: str, role: str) -> dict[str, Any]:
    """Legacy HMAC helper retained only for unit-test comparison — never used to authorize execution."""
    ts = datetime.now(timezone.utc).isoformat()
    payload = {"plan_id": plan_id, "total_usd": round(total_usd, 2), "approver": approver, "role": role, "signed_at": ts}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    sig = hmac.new(settings.APPROVAL_HMAC_SECRET.encode(), canonical.encode(), hashlib.sha256).hexdigest()
    return {"signature": f"hmac-sha256:{sig}", "signed_at": ts, "canonical_payload": canonical}


def verify_approval_signature(canonical_payload: str, signature: str) -> bool:
    raw = signature.split(":", 1)[1] if signature.startswith("hmac-sha256:") else signature
    expected = hmac.new(settings.APPROVAL_HMAC_SECRET.encode(), canonical_payload.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(raw, expected)
