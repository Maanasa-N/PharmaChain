"""
Step 2 - Replay the prepared TRACE-X sample into PharmaChain on a local Hardhat node.

Before running:
  1) terminal A:  npx hardhat node
  2) terminal B:  npx hardhat compile

Run:  .venv\\Scripts\\python python\\02_replay.py --tol 0

Outputs (results/):
  deployment.json   contract address + settings
  setup_log.csv     gas of every setup transaction (entities, medicines, batches)
  replay_log.csv    one row per event: accepted/reverted, revert reason, violation flags, soft licence alert, gas, latency
"""
import argparse
import json
import os
import time

import pandas as pd
from web3 import Web3
from web3.exceptions import ContractLogicError
from web3.logs import DISCARD

from chain import revert_reason

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "..", "data")
RES = os.path.join(HERE, "..", "results")
ARTIFACT = os.path.join(HERE, "..", "artifacts", "contracts", "PharmaChain.sol", "PharmaChain.json")
os.makedirs(RES, exist_ok=True)


def send(w3, fn, sender):
    """Send one transaction. Returns (status, reason, receipt, latency_ms)."""
    t0 = time.perf_counter()
    try:
        tx_hash = fn.transact({"from": sender})
        rcpt = w3.eth.wait_for_transaction_receipt(tx_hash)
        ms = (time.perf_counter() - t0) * 1000
        return ("ok" if rcpt.status == 1 else "failed"), "", rcpt, ms
    except ContractLogicError as err:          # require(...) failed -> revert reason
        ms = (time.perf_counter() - t0) * 1000
        return "reverted", revert_reason(err), None, ms


def main(rpc, tol, gps_k=0):
    w3 = Web3(Web3.HTTPProvider(rpc))
    assert w3.is_connected(), f"No node at {rpc}. Start it with: npx hardhat node"
    regulator, gateway = w3.eth.accounts[0], w3.eth.accounts[1]

    # ---- deploy
    art = json.load(open(ARTIFACT))
    Factory = w3.eth.contract(abi=art["abi"], bytecode=art["bytecode"])
    rcpt = w3.eth.wait_for_transaction_receipt(Factory.constructor(regulator, gateway).transact({"from": regulator}))
    pc = w3.eth.contract(address=rcpt.contractAddress, abi=art["abi"])
    print(f"Deployed PharmaChain at {pc.address} (gas {rcpt.gasUsed})")
    deploy_gas = rcpt.gasUsed

    ent = pd.read_csv(os.path.join(DATA, "entities.csv"))
    med = pd.read_csv(os.path.join(DATA, "medicines.csv"))
    bat = pd.read_csv(os.path.join(DATA, "batches.csv"))
    evs = pd.read_csv(os.path.join(DATA, "events.csv"))

    setup = []

    def log_setup(kind, key, res):
        status, reason, r, ms = res
        setup.append({"kind": kind, "key": key, "status": status, "reason": reason,
                      "gas_used": r.gasUsed if r else 0, "latency_ms": round(ms, 2)})

    # ---- regulator setup: thresholds tuned on the train split (00_tune_rules.py)
    params_file = os.path.join(DATA, "rule_params.json")
    if tol is None:
        p = json.load(open(params_file)) if os.path.exists(params_file) else {"tol_x10": 0, "qr_k": 1, "temp_k": 1}
        tol, qr_k, temp_k = p["tol_x10"], p["qr_k"], p["temp_k"]
    else:                                   # --tol given: untuned baseline, thresholds = 1
        qr_k, temp_k = 1, 1
    print(f"Rule settings: tolerance={tol / 10:.1f} C, QR threshold={qr_k}, temp threshold={temp_k}")
    log_setup("tolerance", tol, send(w3, pc.functions.setTempTolerance(tol), regulator))
    log_setup("thresholds", f"{qr_k}/{temp_k}", send(w3, pc.functions.setThresholds(qr_k, temp_k), regulator))
    if gps_k:                               # experiment 5 only; off in the main runs
        print(f"GPS-gap rule ON: flag at {gps_k} gaps per batch")
        log_setup("gps_threshold", gps_k, send(w3, pc.functions.setGpsThreshold(gps_k), regulator))
    json.dump({"gps_threshold": gps_k, "address": pc.address, "deploy_gas": deploy_gas, "temp_tolerance_x10": tol, "qr_threshold": qr_k,
               "temp_threshold": temp_k, "rpc": rpc}, open(os.path.join(RES, "deployment.json"), "w"), indent=2)

    print(f"Registering {len(ent)} entities ...")
    for r in ent.itertuples():
        fn = pc.functions.registerEntity(r.address, int(r.etype), int(r.country_code),
                                         bool(r.licence_active), int(r.licence_expiry), bool(r.importer))
        log_setup("entity", r.entity_id, send(w3, fn, regulator))
    print(f"Adding {len(med)} medicines ...")
    for r in med.itertuples():
        fn = pc.functions.addMedicine(r.medicine_key, int(r.min_x10), int(r.max_x10))
        log_setup("medicine", r.medicine_id, send(w3, fn, regulator))

    # ---- mint batches (gateway)
    print(f"Minting {len(bat)} batches ...")
    minted = set()
    for r in bat.itertuples():
        res = send(w3, pc.functions.mintBatch(r.batch_key, r.medicine_key, r.manufacturer, r.serial_hash, int(r.expiry)),
                   gateway)
        log_setup("batch", r.batch_id, res)
        if res[0] == "ok":
            minted.add(r.batch_id)
    pd.DataFrame(setup).to_csv(os.path.join(RES, "setup_log.csv"), index=False)

    # ---- replay events in order
    print(f"Replaying {len(evs)} events ...")
    viol_event = pc.events.RuleViolation()
    alert_event = pc.events.LicenceAlert()
    rows, t_start = [], time.perf_counter()
    for i, r in enumerate(evs.itertuples(), 1):
        row = {"batch_id": r.batch_id, "leg": r.leg, "step": r.step, "event_type": r.event_type,
               "custodian_id": r.custodian_id}
        if r.batch_id not in minted:
            rows.append({**row, "status": "skipped", "reason": "batch not minted", "flags": 0, "licence_alert": False, "gas_used": 0, "latency_ms": 0})
            continue
        ev_input = (r.batch_key, int(r.leg), int(r.step), r.actor, int(r.ts), int(r.temp_x10),
                    bool(r.qr_verified), bool(r.seal_intact), bool(r.duplicate_serial),
                    bool(r.gps_lat != -999.0), r.evidence_hash)
        status, reason, rcpt, ms = send(w3, pc.functions.recordEvent(ev_input), gateway)
        flags, alert = 0, False
        if rcpt is not None:
            for log in viol_event.process_receipt(rcpt, errors=DISCARD):  # skip non-RuleViolation logs
                flags |= log["args"]["flags"]
            alert = len(alert_event.process_receipt(rcpt, errors=DISCARD)) > 0   # soft licence alert
        rows.append({**row, "status": status, "reason": reason, "flags": flags, "licence_alert": alert,
                     "gas_used": rcpt.gasUsed if rcpt else 0, "latency_ms": round(ms, 2)})
        if i % 1000 == 0:
            print(f"  {i}/{len(evs)}  ({i / (time.perf_counter() - t_start):.1f} tx/s)")

    elapsed = time.perf_counter() - t_start
    log = pd.DataFrame(rows)
    log.to_csv(os.path.join(RES, "replay_log.csv"), index=False)
    print(f"\nDone: {len(log)} events in {elapsed:.1f}s ({len(log) / elapsed:.1f} tx/s)")
    print(log.status.value_counts().to_string())


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--rpc", default="http://127.0.0.1:8545")
    ap.add_argument("--gps-k", type=int, default=0, help="experiment 5: GPS-gap threshold (0 = off)")
    ap.add_argument("--tol", type=int, default=None,
                    help="untuned baseline: tolerance in tenths of a degree, thresholds = 1. "
                         "Omit to use data/rule_params.json")
    a = ap.parse_args()
    main(a.rpc, a.tol, a.gps_k)
