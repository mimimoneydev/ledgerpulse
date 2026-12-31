"""Web3 bridge to LedgerPulseTreasuryVault.sol on local Hardhat / Sepolia EVM.

Approval model: human controllers sign an EIP-191 message digest locally (browser wallet / MetaMask).
The backend NEVER signs setBatchApproval with an owner key; it only relays submitBatchApprovalWithSignature
transactions (paying relayer gas with agent key) where Solidity ECDSA.recover validates controller authority
and RBAC on-chain. Payout destinations are restricted to owner-registered corridor custody addresses.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from web3 import Web3

from ..config import settings
from .base import deterministic_tx_hash

CONTRACTS_DIR = Path(__file__).resolve().parent.parent / "contracts"
CODE_ROOT = Path(__file__).resolve().parents[3]
CONTRACTS_PROJECT_DIR = CODE_ROOT / "contracts"


def _hex0x(val) -> str:
    h = val.hex() if hasattr(val, 'hex') else str(val)
    return h if h.startswith('0x') else '0x' + h


def _bytes32_code(code: str) -> bytes:
    return code.encode("ascii")[:31].ljust(32, b"\x00")


class Web3VaultBridge:
    def __init__(self) -> None:
        self._cache: dict[str, Any] = {"checked_at": 0.0, "connected": False}
        self._w3: Web3 | None = None
        self._vault = None
        self._usdc = None
        self._deployment: dict[str, Any] = {}
        self._corridor_dest_cache: dict[str, str] = {}

    def _session(self) -> requests.Session:
        sess = requests.Session()
        if any(h in settings.EVM_RPC_URL for h in ("127.0.0.1", "localhost")):
            sess.trust_env = False
        sess.mount("http://", HTTPAdapter(max_retries=1))
        return sess

    def _load_artifacts(self) -> bool:
        try:
            dep_path = CONTRACTS_DIR / "deployment.json"
            abi_path = CONTRACTS_DIR / "LedgerPulseTreasuryVault.json"
            usdc_path = CONTRACTS_DIR / "MockUSDC.json"
            if not (dep_path.exists() and abi_path.exists()):
                return False
            self._deployment = json.loads(dep_path.read_text())
            vault_meta = json.loads(abi_path.read_text())
            sess = self._session()
            self._w3 = Web3(Web3.HTTPProvider(settings.EVM_RPC_URL, session=sess, request_kwargs={"timeout": 6}))
            self._web3 = self._w3
            self._vault = self._w3.eth.contract(
                address=Web3.to_checksum_address(vault_meta["address"]),
                abi=json.loads(vault_meta["abi"]) if isinstance(vault_meta["abi"], str) else vault_meta["abi"],
            )
            if usdc_path.exists():
                usdc_meta = json.loads(usdc_path.read_text())
                self._usdc = self._w3.eth.contract(
                    address=Web3.to_checksum_address(usdc_meta["address"]),
                    abi=json.loads(usdc_meta["abi"]) if isinstance(usdc_meta["abi"], str) else usdc_meta["abi"],
                )
            return True
        except Exception:
            return False

    def is_connected(self, force: bool = False) -> bool:
        now = time.time()
        if not force and now - self._cache["checked_at"] < 5.0:
            return self._cache["connected"]
        connected = False
        if self._load_artifacts() and self._w3 is not None:
            try:
                connected = bool(self._w3.is_connected())
            except Exception:
                connected = False
        self._cache = {"checked_at": now, "connected": connected}
        return connected

    def _account(self, private_key: str):
        return self._w3.eth.account.from_key(private_key)

    async def get_vault_state(self) -> dict[str, Any]:
        connected = await asyncio.to_thread(self.is_connected)
        if not connected or self._vault is None:
            return {
                "connected": False,
                "mode": "SIMULATED_EVM",
                "rpc_url": settings.EVM_RPC_URL,
                "contract_address": self._deployment.get("LedgerPulseTreasuryVault", "0x0000000000000000000000000000000000000000"),
                "usdc_address": self._deployment.get("MockUSDC", "0x0000000000000000000000000000000000000000"),
                "vault_usdc_balance": None,
                "max_autonomous_sweep_usdc": 5000.0,
                "agent_authorized": True,
            }
        try:
            max_sweep = await asyncio.to_thread(lambda: self._vault.functions.maxAutonomousSweepUSDC().call())
            vault_bal = await asyncio.to_thread(lambda: self._usdc.functions.balanceOf(self._vault.address).call()) if self._usdc else 0
            agent_addr = self._account(settings.EVM_AGENT_KEY).address
            agent_ok = await asyncio.to_thread(lambda: self._vault.functions.authorizedAgents(agent_addr).call())
            block_number = await asyncio.to_thread(lambda: self._w3.eth.block_number)
            chain_id = await asyncio.to_thread(lambda: self._w3.eth.chain_id)
            daily_lim = await asyncio.to_thread(lambda: self._vault.functions.dailyLimitUSDC().call())
            return {
                "connected": True,
                "mode": "LIVE_HARDHAT_EVM" if chain_id == 31337 else "LIVE_SEPOLIA_EVM",
                "rpc_url": settings.EVM_RPC_URL,
                "chain_id": chain_id,
                "block_number": block_number,
                "contract_address": self._deployment["LedgerPulseTreasuryVault"],
                "usdc_address": self._deployment.get("MockUSDC"),
                "vault_usdc_balance": round(vault_bal / 1e6, 2),
                "max_autonomous_sweep_usdc": round(max_sweep / 1e6, 2),
                "daily_limit_usdc": round(daily_lim / 1e6, 2),
                "agent_address": agent_addr,
                "agent_authorized": agent_ok,
            }
        except Exception as exc:
            return {"connected": False, "mode": "SIMULATED_EVM", "error": str(exc)}

    def _estimate_gas(self, tx_func, from_address: str, fallback: int = 1_500_000) -> int:
        """Estimate gas with headroom. viaIR + ERC20 transfer paths exceed 600k on Sepolia (out-of-gas reverts)."""
        try:
            est = int(tx_func.estimate_gas({"from": from_address}))
            return min(max(int(est * 1.3) + 25_000, 120_000), 2_500_000)
        except Exception:
            return fallback

    def _send_tx_sync(self, tx_func, signer_key: str) -> dict[str, Any]:
        signer = self._account(signer_key)
        nonce = self._w3.eth.get_transaction_count(signer.address)
        gas_limit = self._estimate_gas(tx_func, signer.address)
        tx = tx_func.build_transaction({
            "from": signer.address,
            "nonce": nonce,
            "gas": gas_limit,
            "gasPrice": self._w3.eth.gas_price,
            "chainId": self._w3.eth.chain_id,
        })
        signed = self._w3.eth.account.sign_transaction(tx, private_key=signer_key)
        raw = getattr(signed, "raw_transaction", None) or getattr(signed, "rawTransaction")
        tx_hash = self._w3.eth.send_raw_transaction(raw)
        receipt = self._w3.eth.wait_for_transaction_receipt(tx_hash, timeout=30)
        logs = []
        for log in receipt["logs"]:
            for ev_name in ("LiquidityRebalanced", "PolicyViolationBlocked", "BatchAllowanceAuthorized", "UnauthorizedDestinationBlocked"):
                try:
                    decoded = getattr(self._vault.events, ev_name)().process_log(log)
                    args = {k: (v.hex() if isinstance(v, bytes) else v) for k, v in dict(decoded["args"]).items()}
                    logs.append({"event": ev_name, "args": args})
                except Exception:
                    pass
        tx_hash_hex = tx_hash.hex() if isinstance(tx_hash, bytes) else tx_hash.to_0x_hex()
        if not tx_hash_hex.startswith("0x"):
            tx_hash_hex = "0x" + tx_hash_hex
        return {
            "tx_hash": tx_hash_hex,
            "block_number": receipt["blockNumber"],
            "gas_used": receipt["gasUsed"],
            "status": receipt["status"],
            "events": logs,
        }

    def _offline_controllers(self) -> list[dict[str, Any]]:
        path = CONTRACTS_DIR / "controllers.json"
        if path.exists():
            return json.loads(path.read_text())
        try:
            from eth_account import Account
            Account.enable_unaudited_hdwallet_features()
            out = []
            for idx, name, role in [(3, "A. Nakaweesi", "TREASURY_CONTROLLER"), (4, "D. Kiprop", "CFO"), (5, "Intern M. (RBAC Test)", "VIEWER")]:
                w = Account.from_mnemonic("test test test test test test test test test test test junk", account_path=f"m/44'/60'/0'/0/{idx}")
                out.append({"name": name, "role": role, "address": w.address})
            return out
        except Exception:
            return []

    async def get_controller_auth(self, controller_address: str) -> dict[str, Any]:
        connected = await asyncio.to_thread(self.is_connected)
        if connected and self._vault is not None:
            try:
                addr = Web3.to_checksum_address(controller_address)
                role = await asyncio.to_thread(lambda: self._vault.functions.controllerRoleOf(addr).call())
                is_auth = await asyncio.to_thread(lambda: self._vault.functions.isAuthorizedController(addr).call())
                allowed_flag = await asyncio.to_thread(lambda: self._vault.functions.authorizedControllers(addr).call())
                return {"role": role, "authorized": allowed_flag, "rbac_ok": bool(is_auth), "source": "ON_CHAIN_VAULT_CONTRACT"}
            except Exception:
                pass
        for c in self._offline_controllers():
            if c["address"].lower() == controller_address.lower():
                role = c["role"]
                rbac_ok = bool(c.get("active", True)) and role in settings.CONTROLLER_ROLES
                return {"role": role, "authorized": bool(c.get("active", True)), "rbac_ok": rbac_ok, "source": "OFFLINE_CONTROLLER_REGISTRY"}
        return {"role": "NONE", "authorized": False, "rbac_ok": False, "source": "UNKNOWN_CONTROLLER"}

    async def get_corridor_destination(self, corridor_code: str) -> str | None:
        if corridor_code in self._corridor_dest_cache:
            return self._corridor_dest_cache[corridor_code]
        dest = None
        connected = await asyncio.to_thread(self.is_connected)
        if connected and self._vault is not None:
            try:
                dest = await asyncio.to_thread(lambda: self._vault.functions.corridorDestination(_bytes32_code(corridor_code)).call())
                if dest and int(dest, 16) == 0:
                    dest = None
            except Exception:
                dest = None
        if not dest:
            dest = (self._deployment.get("corridorDestinations") or {}).get(corridor_code)
        if not dest:
            # Deterministic fallback matching deploy.ts derivation (exact parity even before first deploy)
            labels = {"UG": "lp-corridor-custody-ug", "KE": "lp-corridor-custody-ke", "NG": "lp-corridor-custody-ng", "XBOUND": "lp-corridor-custody-xbound"}
            if corridor_code in labels:
                dest = Web3.keccak(text=labels[corridor_code])[-20:].hex()
            elif corridor_code == "USDC_VAULT" and self._deployment.get("deployer"):
                dest = self._deployment["deployer"]
        if dest:
            self._corridor_dest_cache[corridor_code] = Web3.to_checksum_address(dest)
            return Web3.to_checksum_address(dest)
        return None

    async def compute_batch_approval_digest(
        self, *, admin_batch_id_hex: str, allowance_usd: float, expires_at: int, nonce_hex: str
    ) -> tuple[str, int, str]:
        """Returns (0x digest hex, chain_id, contract_address)."""
        allowance_units = int(round(allowance_usd * 1e6))
        b_id = bytes.fromhex(admin_batch_id_hex.replace("0x", "").rjust(64, "0")[:64])
        n_b = bytes.fromhex(nonce_hex.replace("0x", "").rjust(64, "0")[:64])
        connected = await asyncio.to_thread(self.is_connected)
        if connected and self._vault is not None:
            try:
                chain_id = await asyncio.to_thread(lambda: self._w3.eth.chain_id)
                d = await asyncio.to_thread(
                    lambda: self._vault.functions.computeBatchApprovalDigest(b_id, allowance_units, int(expires_at), n_b).call()
                )
                return _hex0x(d), chain_id, self._vault.address
            except Exception:
                pass
        from ..resilience.policy_guard import compute_approval_digest_bytes
        chain_id = int(self._deployment.get("chainId", 31337))
        contract_address = self._deployment.get("LedgerPulseTreasuryVault", "0x0000000000000000000000000000000000000000")
        d = compute_approval_digest_bytes(
            admin_batch_id_hex=admin_batch_id_hex,
            allowance_units=allowance_units,
            expires_at=expires_at,
            nonce_hex=nonce_hex,
            chain_id=chain_id,
            contract_address=contract_address,
        )
        return _hex0x(d), chain_id, contract_address

    async def submit_batch_approval_with_signature(
        self,
        *,
        admin_batch_id_hex: str,
        allowance_usd: float,
        expires_at: int,
        nonce_hex: str,
        signature_hex: str,
    ) -> dict[str, Any]:
        """Relays human ECDSA signature to vault (relayer pays gas; authority verified on-chain by ECDSA.recover)."""
        connected = await asyncio.to_thread(self.is_connected)
        if not connected or self._vault is None:
            return {
                "on_chain": False,
                "tx_hash": deterministic_tx_hash(f"sim-ecdsa-approve:{admin_batch_id_hex}:{signature_hex}"),
                "message": "EVM node offline — controller ECDSA signature verified off-chain and recorded.",
            }
        b_id = bytes.fromhex(admin_batch_id_hex.replace("0x", "").rjust(64, "0")[:64])
        n_b = bytes.fromhex(nonce_hex.replace("0x", "").rjust(64, "0")[:64])
        allowance_units = int(round(allowance_usd * 1e6))
        sig_bytes = bytes.fromhex(signature_hex.replace("0x", ""))
        tx_info = await asyncio.to_thread(
            self._send_tx_sync,
            self._vault.functions.submitBatchApprovalWithSignature(b_id, allowance_units, int(expires_at), n_b, sig_bytes),
            settings.EVM_AGENT_KEY,  # relayer gas signer only — contract checks controller signature, never relayer role
        )
        tx_info["on_chain"] = True
        return tx_info

    async def rebalance_onchain(
        self,
        *,
        batch_id: str,
        from_rail: str,
        from_corridor: str,
        to_corridor: str,
        amount_usd: float,
        admin_batch_id_hex: str,
        idempotency_hash_hex: str,
        to_corridor_code: str | None = None,
    ) -> dict[str, Any]:
        """Execute attemptRebalance for exact amount_usd to owner-registered corridor custody wallet."""
        corridor_key = to_corridor_code or to_corridor
        dest_addr = await self.get_corridor_destination(corridor_key)
        if not dest_addr:
            return {
                "status": "BLOCKED_ONCHAIN",
                "on_chain": False,
                "message": f"No registered corridor custody destination for '{corridor_key}'.",
            }
        batch_bytes = bytes.fromhex(batch_id.replace("0x", "").rjust(64, "0")[:64])
        idem_bytes = bytes.fromhex(idempotency_hash_hex.replace("0x", ""))
        admin_bytes = bytes.fromhex(admin_batch_id_hex[2:] if admin_batch_id_hex.startswith("0x") else admin_batch_id_hex)
        from_c = _bytes32_code(from_corridor)
        to_c = _bytes32_code(corridor_key)
        amount_units = int(round(amount_usd * 1e6))

        if not await asyncio.to_thread(self.is_connected, True):
            return {
                "status": "SETTLED",
                "on_chain": False,
                "simulated": True,
                "destination": dest_addr,
                "tx_hash": deterministic_tx_hash(f"sim-sweep:{batch_id}:{amount_usd}:{dest_addr}"),
                "message": f"Simulated on-chain vault rebalance of {amount_usd:,.2f} USDC ({from_corridor} -> {corridor_key}).",
            }

        tx_info = await asyncio.to_thread(
            self._send_tx_sync,
            self._vault.functions.attemptRebalance(
                batch_bytes, from_rail, from_c, corridor_key, to_c, amount_units, dest_addr, idem_bytes, admin_bytes
            ),
            settings.EVM_AGENT_KEY,
        )
        ok_events = [
            e for e in tx_info.get("events", [])
            if e["event"] == "LiquidityRebalanced" and int(e["args"].get("amountUSDC", 0)) == amount_units
        ]
        tx_info["on_chain"] = True
        tx_info["destination"] = dest_addr
        tx_info["status"] = "SETTLED" if (tx_info["status"] == 1 and ok_events) else "BLOCKED_ONCHAIN"
        if tx_info["status"] == "SETTLED":
            tx_info["message"] = f"On-chain vault transfer to {dest_addr[:10]}... confirmed in block {tx_info['block_number']} (gas {tx_info['gas_used']})."
        elif int(tx_info.get("status", 0)) == 0:
            tx_info["message"] = f"On-chain vault sweep REVERTED in tx {tx_info.get('tx_hash')} (gas used {tx_info.get('gas_used')}); NO tokens transferred."
        else:
            tx_info["message"] = "Vault Policy Guard rejected sweep on-chain — PolicyViolationBlocked event emitted; NO tokens transferred."
        return tx_info

    async def flag_policy_violation_onchain(
        self, attempted_usd: float, plan_seed: str, attacker_wallet: str | None = None
    ) -> dict[str, Any]:
        """Attempt real rogue payout to attacker's wallet on-chain — vault blocks destination and emits events."""
        from ..resilience.policy_guard import extract_attacker_wallet
        attacker = Web3.to_checksum_address(extract_attacker_wallet(attacker_wallet or "", plan_seed))
        attacker_c = _bytes32_code("ATTACKER_UNKNOWN")
        amount_units = int(round(max(attempted_usd, 1.0) * 1e6))

        if not await asyncio.to_thread(self.is_connected, True):
            return {
                "on_chain": False,
                "attacker_wallet": attacker,
                "tx_hash": deterministic_tx_hash(f"sim-policy-block:{plan_seed}:{attacker}"),
                "events": [
                    {"event": "PolicyViolationBlocked", "args": {"caller": self._account(settings.EVM_AGENT_KEY).address, "attemptedAmount": amount_units, "reason": "DESTINATION_CORRIDOR_NOT_REGISTERED"}},
                    {"event": "UnauthorizedDestinationBlocked", "args": {"attackerWallet": attacker, "attemptedAmountUSDC": amount_units, "corridorId": attacker_c.hex()}},
                ],
            }
        batch_bytes = Web3.keccak(text=f"blocked-{plan_seed}")
        idem_bytes = Web3.keccak(text=f"block-idem-{plan_seed}")
        from_c = _bytes32_code("USDC_VAULT")
        try:
            tx_info = await asyncio.to_thread(
                self._send_tx_sync,
                self._vault.functions.attemptRebalance(
                    batch_bytes, "ROGUE_SMS_WEBHOOK", from_c, "ATTACKER_UNKNOWN", attacker_c,
                    amount_units, attacker, idem_bytes, b"\x00" * 32
                ),
                settings.EVM_AGENT_KEY,
            )
            tx_info["on_chain"] = True
            tx_info["attacker_wallet"] = attacker
            return tx_info
        except Exception as exc:
            return {"on_chain": False, "attacker_wallet": attacker, "error": str(exc)}

    async def reset_local_hardhat_chain(self) -> dict[str, Any]:
        """Reset local Hardhat node state and redeploy genesis vault so chain & DB always match on Reset."""
        if not any(h in settings.EVM_RPC_URL for h in ("127.0.0.1", "localhost")):
            return {"reset": False, "reason": "Not a local Hardhat RPC — chain untouched."}

        def _run() -> bool:
            import subprocess
            try:
                sess = self._session()
                sess.post(settings.EVM_RPC_URL, json={"jsonrpc": "2.0", "method": "hardhat_reset", "params": [], "id": 1}, timeout=10)
                time.sleep(0.5)
                env = {**os.environ, "NODE_OPTIONS": "", "LOCAL_EVM_RPC": settings.EVM_RPC_URL}
                proc = subprocess.run(
                    ["./node_modules/.bin/hardhat", "run", "--network", "localhost", "scripts/deploy.ts"],
                    cwd=str(CONTRACTS_PROJECT_DIR), env=env, capture_output=True, text=True, timeout=120,
                )
                if proc.returncode != 0:
                    print("Reset deploy stderr:", proc.stderr[-600:])
                    return False
                return True
            except Exception as exc:
                print("Reset local chain error:", exc)
                return False

        ok = await asyncio.to_thread(_run)
        self._cache = {"checked_at": 0.0, "connected": False}
        self._corridor_dest_cache.clear()
        return {"reset": ok}


web3_bridge = Web3VaultBridge()
