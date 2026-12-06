"""
Thin wrapper around web3.py for the BlockQR DocumentRegistry contract.

Settings come from a .env file next to manage.py (see .env.example).
"""
import json
import logging
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from web3 import Web3

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

logger = logging.getLogger(__name__)

# One transaction at a time from our wallet, otherwise two simultaneous
# uploads can reuse the same nonce and one of them fails.
_tx_lock = threading.Lock()

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


class BlockchainError(Exception):
    """Network/config/transaction problem (NOT the same as 'forged')."""


class AlreadyRegistered(BlockchainError):
    pass


def is_valid_sha256(value):
    return bool(value) and bool(_SHA256_RE.match(value))


def _to_bytes32(sha256_hex):
    if not is_valid_sha256(sha256_hex):
        raise ValueError("Not a valid SHA-256 hex string")
    return bytes.fromhex(sha256_hex)


class BlockchainService:
    def __init__(self):
        provider = os.getenv("BLOCKCHAIN_PROVIDER")
        contract_address = os.getenv("CONTRACT_ADDRESS")
        private_key = os.getenv("WALLET_PRIVATE_KEY")
        if not (provider and contract_address and private_key):
            raise BlockchainError(
                "Blockchain is not configured. Check BLOCKCHAIN_PROVIDER, "
                "CONTRACT_ADDRESS and WALLET_PRIVATE_KEY in .env"
            )

        self.w3 = Web3(Web3.HTTPProvider(provider, request_kwargs={"timeout": 20}))
        if not self.w3.is_connected():
            raise BlockchainError("Cannot reach the blockchain node.")

        abi_path = BASE_DIR / "blockchain" / "contract_abi.json"
        with open(abi_path) as f:
            abi = json.load(f)

        self.account = self.w3.eth.account.from_key(private_key)
        self.contract = self.w3.eth.contract(
            address=Web3.to_checksum_address(contract_address), abi=abi
        )

    # ---------- read ----------
    def lookup(self, sha256_hex):
        """Returns {'exists': bool, 'timestamp': datetime|None, 'issuer': str}."""
        try:
            exists, ts, issuer = self.contract.functions.lookup(
                _to_bytes32(sha256_hex)
            ).call()
        except ValueError:
            raise
        except Exception as e:
            raise BlockchainError(f"Lookup failed: {e}") from e
        return {
            "exists": exists,
            "timestamp": datetime.fromtimestamp(ts, tz=timezone.utc) if exists else None,
            "issuer": issuer if exists else "",
        }

    # ---------- write ----------
    def register(self, sha256_hex):
        """Writes the hash on-chain. Returns {'tx_hash': str, 'block_number': int}."""
        h = _to_bytes32(sha256_hex)

        if self.lookup(sha256_hex)["exists"]:
            raise AlreadyRegistered("Hash is already on the blockchain.")

        try:
            with _tx_lock:
                nonce = self.w3.eth.get_transaction_count(self.account.address, "pending")
                txn = self.contract.functions.register(h).build_transaction({
                    "from": self.account.address,
                    "chainId": self.w3.eth.chain_id,
                    "nonce": nonce,
                    "gasPrice": self.w3.eth.gas_price,
                    # gas is estimated automatically by web3
                })
                signed = self.account.sign_transaction(txn)
                # web3/eth-account v6 uses rawTransaction, v7 uses raw_transaction
                raw = getattr(signed, "raw_transaction", None) or signed.rawTransaction
                tx_hash = self.w3.eth.send_raw_transaction(raw)
                receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash, timeout=120)
        except Exception as e:
            raise BlockchainError(f"Transaction failed: {e}") from e

        if receipt.status != 1:
            raise BlockchainError("Transaction was mined but reverted.")

        return {"tx_hash": Web3.to_hex(tx_hash), "block_number": receipt.blockNumber}


def register_document(doc):
    """
    Registers doc.hash_value on-chain and updates the model's chain_* fields.
    Never raises: returns (ok: bool, message: str). Safe to call from views
    and from the register_pending management command.
    """
    try:
        service = BlockchainService()
        result = service.register(doc.hash_value)
        doc.chain_tx_hash = result["tx_hash"]
        doc.chain_block_number = result["block_number"]
        doc.chain_status = doc.ChainStatus.CONFIRMED
        message = "Registered on the blockchain."
        ok = True
    except AlreadyRegistered:
        doc.chain_status = doc.ChainStatus.CONFIRMED
        message = "Hash was already on the blockchain."
        ok = True
    except BlockchainError as e:
        logger.exception("Blockchain registration failed for %s", doc.hash_value)
        doc.chain_status = doc.ChainStatus.FAILED
        message = f"Blockchain registration failed: {e}"
        ok = False
    doc.save(update_fields=["chain_status", "chain_tx_hash", "chain_block_number"])
    return ok, message
