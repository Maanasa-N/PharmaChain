"""Shared helpers: connect to the Hardhat node, deploy PharmaChain, send transactions."""
import json
import os
import re
import time

from web3 import Web3
from web3.exceptions import ContractLogicError

try:                                   # in-memory chain used by the online demo
    from eth_tester.exceptions import TransactionFailed
    REVERT_ERRORS = (ContractLogicError, TransactionFailed)
except ImportError:
    REVERT_ERRORS = (ContractLogicError,)

HERE = os.path.dirname(os.path.abspath(__file__))
ARTIFACT = os.path.join(HERE, "..", "artifacts", "contracts", "PharmaChain.sol", "PharmaChain.json")


def connect(rpc="http://127.0.0.1:8545"):
    w3 = Web3(Web3.HTTPProvider(rpc))
    assert w3.is_connected(), f"No node at {rpc}. Start it with: npx hardhat node"
    return w3


def deploy(w3, regulator, gateway):
    art = json.load(open(ARTIFACT))
    factory = w3.eth.contract(abi=art["abi"], bytecode=art["bytecode"])
    rcpt = w3.eth.wait_for_transaction_receipt(factory.constructor(regulator, gateway).transact({"from": regulator}))
    return w3.eth.contract(address=rcpt.contractAddress, abi=art["abi"]), rcpt.gasUsed


def send(w3, fn, sender):
    """Send one transaction. Returns (status, revert_reason, receipt, latency_ms).
    A failing require() is caught at gas estimation, so a rejected attack costs no gas."""
    t0 = time.perf_counter()
    try:
        rcpt = w3.eth.wait_for_transaction_receipt(fn.transact({"from": sender}))
        return ("ok" if rcpt.status == 1 else "failed"), "", rcpt, (time.perf_counter() - t0) * 1000
    except REVERT_ERRORS as err:
        return "reverted", revert_reason(err), None, (time.perf_counter() - t0) * 1000


def revert_reason(err):
    """Pull the require() message out of a web3 error, e.g. 'duplicate serial'."""
    m = re.search(r"reason string '([^']*)'", str(err)) or re.search(r"execution reverted: (.+)", str(err))
    return m.group(1) if m else str(err)[:120]


def register_entity(w3, pc, regulator, row):
    fn = pc.functions.registerEntity(row.address, int(row.etype), int(row.country_code), bool(row.licence_active),
                                     int(row.licence_expiry), bool(row.importer))
    return send(w3, fn, regulator)


def event_input(r):
    """One row of data/events.csv -> the EventInput tuple the contract expects."""
    return (r.batch_key, int(r.leg), int(r.step), r.actor, int(r.ts), int(r.temp_x10),
            bool(r.qr_verified), bool(r.seal_intact), bool(r.duplicate_serial),
            bool(r.gps_lat != -999.0), r.evidence_hash)
