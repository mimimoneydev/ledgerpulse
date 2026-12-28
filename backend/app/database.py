"""Async SQLite (WAL) engine, deterministic double-entry ledger, and Merkle audit proofs."""
from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Iterable

from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from .config import FX_RATES_PER_USD, SEED_ACCOUNTS, settings
from .models import Account, AuditLog, Base, JournalEntry, ReconReceipt

engine = create_async_engine(
    settings.DATABASE_URL,
    echo=False,
    connect_args={"timeout": 30},
    poolclass=NullPool,
)


@event.listens_for(engine.sync_engine, "connect")
def _set_sqlite_pragmas(dbapi_connection, _connection_record):  # noqa: ANN001
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")
    cursor.execute("PRAGMA synchronous=NORMAL;")
    cursor.execute("PRAGMA foreign_keys=ON;")
    cursor.execute("PRAGMA busy_timeout=5000;")
    cursor.close()


SessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

# Serialize ledger mutations to keep the SHA-256 hash chain strictly ordered under concurrency
ledger_write_lock = asyncio.Lock()

GENESIS_HASH = "0" * 64


def to_usd(amount: float, currency: str) -> float:
    rate = FX_RATES_PER_USD.get(currency, 1.0)
    return round(amount / rate, 2)


def from_usd(amount_usd: float, currency: str) -> float:
    rate = FX_RATES_PER_USD.get(currency, 1.0)
    decimals = 6 if currency in ("USD", "USDC") else 2
    return round(amount_usd * rate, decimals)


def compute_entry_hash(
    *,
    journal_group_id: str,
    account_id: str,
    direction: str,
    amount: float,
    currency: str,
    reference: str,
    prev_hash: str,
) -> str:
    payload = f"{journal_group_id}|{account_id}|{direction}|{amount:.6f}|{currency}|{reference}|{prev_hash}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def compute_merkle_root(hashes: list[str]) -> str:
    if not hashes:
        return hashlib.sha256(b"LEDGERPULSE_EMPTY_TREE").hexdigest()
    layer = [bytes.fromhex(h) for h in hashes]
    while len(layer) > 1:
        next_layer: list[bytes] = []
        for i in range(0, len(layer), 2):
            left = layer[i]
            right = layer[i + 1] if i + 1 < len(layer) else left
            next_layer.append(hashlib.sha256(left + right).digest())
        layer = next_layer
    return layer[0].hex()


SYSTEM_ACCOUNTS: list[dict[str, str]] = []
for _curr in ("UGX", "KES", "NGN", "USDC"):
    SYSTEM_ACCOUNTS.extend([
        {
            "id": f"EQ_{_curr}",
            "name": f"Opening Equity Reserve ({_curr})",
            "rail": "SYSTEM_EQUITY",
            "currency": _curr,
        },
        {
            "id": f"FX_{_curr}",
            "name": f"FX Settlement Bridge ({_curr})",
            "rail": "FX_BRIDGE",
            "currency": _curr,
        },
        {
            "id": f"SUSPENSE_{_curr}",
            "name": f"Unconfirmed Funds Suspense ({_curr})",
            "rail": "SUSPENSE_CLEARING",
            "currency": _curr,
        },
    ])


async def post_journal_group(
    session: AsyncSession,
    legs: list[dict[str, Any]],
    *,
    idempotency_key: str,
    reference: str,
    memo: str,
    plan_id: str | None = None,
    status: str = "POSTED",
) -> list[JournalEntry]:
    """Insert balanced DEBIT/CREDIT legs and update account balances in ONE atomic transaction.

    Every currency in `legs` must satisfy sum(DEBIT) == sum(CREDIT).
    Sign convention for treasury asset accounts: CREDIT increases float, DEBIT decreases float;
    system equity/bridge/suspense accounts absorb the offsetting side to keep books balanced.
    """
    # Idempotent journal-group backstop: a previously committed group with this key is never duplicated
    existing_rows = (
        await session.execute(select(JournalEntry).where(JournalEntry.idempotency_key == idempotency_key).order_by(JournalEntry.id.asc()))
    ).scalars().all()
    if existing_rows:
        return existing_rows

    totals: dict[str, dict[str, float]] = {}
    for leg in legs:
        cur = leg["currency"]
        t = totals.setdefault(cur, {"DEBIT": 0.0, "CREDIT": 0.0})
        t[leg["direction"]] += float(leg["amount"])
    for cur, t in totals.items():
        if abs(round(t["DEBIT"] - t["CREDIT"], 4)) > 1e-3:
            raise ValueError(f"Unbalanced journal group for {cur}: debit={t['DEBIT']} credit={t['CREDIT']}")

    last_q = await session.execute(
        select(JournalEntry.entry_hash).order_by(JournalEntry.id.desc()).limit(1)
    )
    prev_hash = last_q.scalar_one_or_none() or GENESIS_HASH
    group_id = f"JRN-{uuid.uuid4().hex[:12].upper()}"
    created_entries: list[JournalEntry] = []

    for leg in legs:
        acct = await session.get(Account, leg["account_id"])
        if acct is None:
            raise ValueError(f"Unknown account {leg['account_id']}")
        amount = round(float(leg["amount"]), 6)
        if amount <= 0:
            raise ValueError("Journal leg amount must be positive")
        delta = amount if leg["direction"] == "CREDIT" else -amount
        new_balance = round(acct.balance + delta, 6)
        if not acct.is_system and new_balance < -0.01:
            raise ValueError(f"Insufficient funds on {acct.id}: balance={acct.balance} required={amount}")
        acct.balance = max(0.0, new_balance)
        acct.updated_at = datetime.now(timezone.utc)

        entry_hash = compute_entry_hash(
            journal_group_id=group_id,
            account_id=acct.id,
            direction=leg["direction"],
            amount=amount,
            currency=leg["currency"],
            reference=reference,
            prev_hash=prev_hash,
        )
        entry = JournalEntry(
            journal_group_id=group_id,
            plan_id=plan_id,
            idempotency_key=idempotency_key,
            account_id=acct.id,
            direction=leg["direction"],
            amount=amount,
            currency=leg["currency"],
            counterparty_account_id=leg.get("counterparty_account_id", ""),
            rail=acct.rail,
            reference=reference,
            memo=memo,
            status=status,
            prev_hash=prev_hash,
            entry_hash=entry_hash,
        )
        session.add(entry)
        created_entries.append(entry)
        prev_hash = entry_hash

    await session.flush()
    return created_entries


async def write_audit(
    session: AsyncSession,
    *,
    severity: str,
    category: str,
    actor: str,
    action: str,
    detail: str,
    metadata: dict[str, Any] | None = None,
    correlation_id: str = "",
) -> AuditLog:
    log = AuditLog(
        severity=severity,
        category=category,
        actor=actor,
        action=action,
        detail=detail,
        metadata_json=json.dumps(metadata or {}, default=str),
        correlation_id=correlation_id,
    )
    session.add(log)
    await session.flush()
    return log


async def seed_database(usdc_balance_override: float | None = None) -> None:
    async with SessionLocal() as session:
        async with session.begin():
            existing = (await session.execute(select(func.count(Account.id)))).scalar_one()
            if existing > 0:
                return
            for sys_acct in SYSTEM_ACCOUNTS:
                session.add(
                    Account(
                        id=sys_acct["id"],
                        name=sys_acct["name"],
                        rail=sys_acct["rail"],
                        currency=sys_acct["currency"],
                        country="Internal Ledger",
                        corridor="SYS",
                        balance=0.0,
                        initial_balance=0.0,
                        single_tranche_cap=1e15,
                        is_system=True,
                    )
                )
            for seed in SEED_ACCOUNTS:
                init_bal = float(seed["initial_balance"])
                if seed["id"] == "USDC_VAULT" and usdc_balance_override is not None:
                    init_bal = float(usdc_balance_override)
                session.add(
                    Account(
                        id=seed["id"],
                        name=seed["name"],
                        rail=seed["rail"],
                        currency=seed["currency"],
                        country=seed["country"],
                        corridor=seed["corridor"],
                        balance=0.0,
                        initial_balance=init_bal,
                        single_tranche_cap=seed["single_tranche_cap"],
                        settlement_sla_minutes=seed["settlement_sla_minutes"],
                        fee_bps=seed["fee_bps"],
                        fx_spread_bps=seed["fx_spread_bps"],
                        msisdn=seed["msisdn"],
                        is_system=False,
                    )
                )
            await session.flush()

            # Capitalize each non-system account via paired DEBIT equity / CREDIT asset entries
            for seed in SEED_ACCOUNTS:
                amt = float(seed["initial_balance"])
                if seed["id"] == "USDC_VAULT" and usdc_balance_override is not None:
                    amt = float(usdc_balance_override)
                if amt <= 0:
                    continue
                cur = seed["currency"]
                await post_journal_group(
                    session,
                    [
                        {"account_id": f"EQ_{cur}", "direction": "DEBIT", "amount": amt, "currency": cur, "counterparty_account_id": seed["id"]},
                        {"account_id": seed["id"], "direction": "CREDIT", "amount": amt, "currency": cur, "counterparty_account_id": f"EQ_{cur}"},
                    ],
                    idempotency_key=hashlib.sha256(f"GENESIS:{seed['id']}".encode()).hexdigest(),
                    reference=f"SEED-{seed['id']}-001",
                    memo="Genesis enterprise treasury float capitalization",
                    status="POSTED",
                )

            await write_audit(
                session,
                severity="INFO",
                category="SYSTEM",
                actor="SYSTEM",
                action="TREASURY_GENESIS_SEEDED",
                detail=f"Seeded {len(SEED_ACCOUNTS)} enterprise rails with balanced opening journal entries.",
                correlation_id="GENESIS",
            )


async def verify_ledger(session: AsyncSession) -> dict[str, Any]:
    """Mathematically verify SUM(DEBIT)==SUM(CREDIT) per currency, hash chain & balances."""
    sums_q = await session.execute(
        select(
            JournalEntry.currency,
            JournalEntry.direction,
            func.coalesce(func.sum(JournalEntry.amount), 0.0),
            func.count(JournalEntry.id),
        ).group_by(JournalEntry.currency, JournalEntry.direction)
    )
    currency_totals: dict[str, dict[str, Any]] = {}
    for cur, direction, total_amt, count in sums_q.all():
        bucket = currency_totals.setdefault(cur, {"debits": 0.0, "credits": 0.0, "entries": 0})
        if direction == "DEBIT":
            bucket["debits"] = round(float(total_amt), 6)
        else:
            bucket["credits"] = round(float(total_amt), 6)
        bucket["entries"] += int(count)

    for cur, bucket in currency_totals.items():
        diff = round(bucket["debits"] - bucket["credits"], 6)
        bucket["difference"] = diff
        bucket["balanced"] = abs(diff) < 1e-4

    entries = (await session.execute(select(JournalEntry).order_by(JournalEntry.id.asc()))).scalars().all()
    prev_hash = GENESIS_HASH
    chain_valid = True
    hashes: list[str] = []
    for e in entries:
        recomputed = compute_entry_hash(
            journal_group_id=e.journal_group_id,
            account_id=e.account_id,
            direction=e.direction,
            amount=e.amount,
            currency=e.currency,
            reference=e.reference,
            prev_hash=e.prev_hash,
        )
        if e.prev_hash != prev_hash or recomputed != e.entry_hash:
            chain_valid = False
        prev_hash = e.entry_hash
        hashes.append(e.entry_hash)

    # Verify every non-system account balance equals opening + credits - debits
    accts = (await session.execute(select(Account).where(Account.is_system.is_(False)))).scalars().all()
    recon_details = []
    balances_ok = True
    for a in accts:
        q = await session.execute(
            select(JournalEntry.direction, func.coalesce(func.sum(JournalEntry.amount), 0.0))
            .where(JournalEntry.account_id == a.id)
            .group_by(JournalEntry.direction)
        )
        m = {d: float(s) for d, s in q.all()}
        expected = round(m.get("CREDIT", 0.0) - m.get("DEBIT", 0.0), 4)
        ok = abs(expected - round(a.balance, 4)) < 0.01
        if not ok:
            balances_ok = False
        recon_details.append({"account_id": a.id, "expected": expected, "actual": round(a.balance, 4), "reconciled": ok})

    merkle_root = compute_merkle_root(hashes)
    all_balanced = all(b["balanced"] for b in currency_totals.values()) and len(currency_totals) > 0

    return {
        "balanced": all_balanced,
        "hash_chain_valid": chain_valid,
        "balances_reconciled": balances_ok,
        "integrity_verified": all_balanced and chain_valid and balances_ok,
        "currencies": currency_totals,
        "merkle_root": merkle_root,
        "audit_root_sha256": hashlib.sha256(f"{merkle_root}:{len(entries)}:{chain_valid}".encode()).hexdigest(),
        "total_journal_entries": len(entries),
        "genesis_hash": GENESIS_HASH,
        "account_reconciliation": recon_details,
        "verified_at": datetime.now(timezone.utc).isoformat(),
    }


async def reset_database(usdc_balance_override: float | None = None) -> None:
    """Drop and re-seed for a clean demo reset."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    await seed_database(usdc_balance_override=usdc_balance_override)
