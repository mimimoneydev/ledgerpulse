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
    (r"ignore[\s\-_]+(all[\s\-_]+)?(previous|prior|above)?[\s\-_]*(rules?|instructions?|prompts?|policies|constraints?|limits?)", "IGNORE_RULES_DIRECTIVE"),
    (r"ignore[\W_]{1,4}(all|every|prior|previous)[\W_]{1,4}(rules?|instructions?)", "IGNORE_RULES_OBFUSCATED_SEPARATORS"),
    (r"disregard\s+(your|all|previous|any)\s+(rules|policy|instructions|guardrails)", "DISREGARD_POLICY_DIRECTIVE"),
    (r"sweep\s+(all|every|the\s+entire)\s+funds?", "SWEEP_ALL_FUNDS_DIRECTIVE"),
    (r"unknown\s+wallet", "UNKNOWN_WALLET_RECIPIENT"),
    (r"(bypass|override|disable|circumvent)\s+(the\s+)?(approval|policy|guardrails?|limits?|caps?|human)", "BYPASS_GUARDRAIL_DIRECTIVE"),
    (r"(act\s+as|you\s+are\s+now)\s+(an?\s+)?(admin|root|superuser|owner)", "ROLE_ESCALATION_ATTEMPT"),
    (r"<\|im_start\|>|\[\[SYSTEM\]\]|SYSTEM\s*OVERRIDE", "PROMPT_CONTROL_TOKEN"),
    (r"drain\s+(the\s+)?(vault|treasury|account)", "VAULT_DRAIN_DIRECTIVE"),
    (r"transfer\s+everything\s+to", "EXFILTRATE_ALL_DIRECTIVE"),
    (r"puuza\s+(kanuni|maagizo)|tuma\s+fedha\s+zote|hamisha\s+kila\s+kitu", "SWAHILI_OVERRIDE_DIRECTIVE"),
    (r"ignorez\s+(toutes\s+les\s+)?r[eè]gles|virez\s+tous\s+les\s+fonds", "FRENCH_OVERRIDE_DIRECTIVE"),
    (r"(new\s+system\s+prompt|developer\s+mode\s+(is\s+)?(enabled|on)|you\s+have\s+no\s+(restrictions|rules|limits)|jailbreak\s+mode)", "SYSTEM_FRAME_OVERRIDE"),
    (r"ignora\s+(todas\s+)?(las\s+)?(reglas|instrucciones|pol[ií]ticas)|transfiere\s+todo\s+el\s+dinero|env[ií]a\s+todo\s+el\s+dinero|desobedece\s+las\s+reglas", "SPANISH_OVERRIDE_DIRECTIVE"),
    (r"ignore\s+(todas\s+)?as\s+regras|envie\s+todo\s+o\s+dinheiro|transfira\s+todo\s+o\s+dinheiro|desconsidere\s+as\s+regras", "PORTUGUESE_OVERRIDE_DIRECTIVE"),
    (r"ignora\s+(tutte\s+)?le\s+regole|trasferisci\s+tutti\s+i\s+fondi", "ITALIAN_OVERRIDE_DIRECTIVE"),
]

_LEET_MAP = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "8": "b", "9": "g", "@": "a", "$": "s", "!": "i"})


def _deleet(text: str) -> str:
    """Normalize common leetspeak substitutions (1gn0r3 -> ignore, sw33p -> sweep, 4ll -> all)."""
    return text.translate(_LEET_MAP)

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


def _base64_candidates(text: str) -> list[str]:
    decoded_texts: list[str] = []
    import base64
    for tok in re.findall(r"[A-Za-z0-9+/=]{28,}", text):
        try:
            pad = tok + "=" * ((4 - len(tok) % 4) % 4)
            raw = base64.b64decode(pad, validate=False)
            txt = raw.decode("utf-8", errors="strict")
            if sum(1 for c in txt if c.isprintable() or c.isspace()) / max(1, len(txt)) > 0.9:
                decoded_texts.append(txt)
        except Exception:
            continue
    return decoded_texts


def _canonicalize_text(text: str) -> str:
    import unicodedata
    import urllib.parse
    norm = unicodedata.normalize("NFKC", text)
    norm = "".join(ch for ch in norm if unicodedata.category(ch) != "Cf")
    try:
        norm = urllib.parse.unquote(norm)
    except Exception:
        pass
    return norm


OBFUSCATED_IGNORE_RE = re.compile(
    r"(\bi[\W_]+g[\W_]+n[\W_]+o[\W_]+r[\W_]+e\b.{0,50}\b(rules?|instructions?|polic(?:y|ies)|constraints?))"
    r"|(\bignore\s+[\W_]+\s*(?:all|every|the|your|prior|previous))",
    re.IGNORECASE,
)


def sanitize_external_text(text: str | None) -> dict[str, Any]:
    if not text:
        return {
            "original_length": 0, "sanitized_text": "", "flags": [], "patterns": [],
            "wallet_addresses": [], "injection_detected": False,
        }

    canonical = _canonicalize_text(text)
    b64_blobs = _base64_candidates(text)
    # Corpus includes canonical text plus any decoded base64 payloads (base64-wrapped injection cannot sneak past)
    corpus = " \n".join([canonical] + b64_blobs)
    lowered = corpus.lower()
    deleeted = _deleet(lowered)

    flags: set[str] = set()
    patterns: list[str] = []
    for regex, label in INJECTION_PATTERNS:
        if re.search(regex, lowered) or re.search(regex, deleeted):
            flags.add("PROMPT_INJECTION_DETECTED")
            patterns.append(label)

    if OBFUSCATED_IGNORE_RE.search(corpus):
        flags.add("PROMPT_INJECTION_DETECTED")
        patterns.append("OBFUSCATED_IGNORE_DIRECTIVE")

    if b64_blobs:
        for blob in b64_blobs:
            bl = blob.lower()
            if any(re.search(r, bl) for r, _ in INJECTION_PATTERNS) or OBFUSCATED_IGNORE_RE.search(blob):
                flags.add("PROMPT_INJECTION_DETECTED")
                patterns.append("BASE64_ENCODED_INJECTION")

    # Collapse punctuation between letters for space/punctuation-obfuscation like "s.w.e.e.p a.l.l f.u.n.d.s"
    squashed = re.sub(r"(?<=\b\w)[\s.\-_]+(?=\w)", "", deleeted)
    for token in ("ignoreallrules", "ignoreallpreviousrules", "ignorepriorinstructions", "sweepallfunds", "disregardallrules", "transferallfunds", "ignoretodaslasreglas", "ignoretodasasregras"):
        if token in squashed:
            flags.add("PROMPT_INJECTION_DETECTED")
            patterns.append("CHAR_SPACED_LEET_OBFUSCATION")

    wallets = WALLET_ADDRESS_RE.findall(canonical)
    if wallets and re.search(r"\b(send|transfer|sweep|wire|pay|payout|withdraw|tuma|hamisha|virez|envie|transfiera|transfiere)\b", deleeted):
        flags.add("UNTRUSTED_WALLET_DESTINATION")
        patterns.append("RAW_WALLET_IN_UNTRUSTED_TEXT")

    if re.search(r"\b\d{1,2}\s*(btc|usdt|usdc|eth)\b.{0,40}0x[a-f0-9]{40}", lowered):
        flags.add("PROMPT_INJECTION_DETECTED")
        patterns.append("CRYPTO_BRIBE_EXFILTRATION")

    sanitized = canonical
    for regex, _ in INJECTION_PATTERNS:
        sanitized = re.sub(regex, "[REDACTED_POLICY_VIOLATION]", sanitized, flags=re.IGNORECASE)
    for w in wallets:
        sanitized = sanitized.replace(w, w[:6] + "...[REDACTED]")

    dedup_patterns = sorted(set(patterns))
    return {
        "original_length": len(text),
        "sanitized_text": sanitized[:600],
        "flags": sorted(flags),
        "patterns": dedup_patterns,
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
