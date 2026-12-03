"""
DApp back end: every blockchain action the Streamlit screens need.
Plain Python (no Streamlit), so it can be tested on its own.
"""
import json
import os
import sys
import time

import pandas as pd
from eth_abi import encode
from eth_utils import keccak, to_checksum_address

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(ROOT, "pipeline"))
from chain import connect, deploy, event_input, register_entity, send  # noqa: E402

DATA = os.path.join(ROOT, "data")
STATE_FILE = os.path.join(HERE, "state.json")

STEPS = ["Manufacturing", "Quality test", "Packaging", "Warehouse in", "Shipment",
         "Distributor receipt", "Pharmacy receipt", "Sale"]
ETYPES = {1: "Manufacturer", 2: "Quality lab", 3: "Packaging center", 4: "Warehouse", 5: "Logistics",
          6: "Distributor", 7: "Pharmacy", 8: "Hospital"}
STEP_ROLES = {0: [1], 1: [2], 2: [3], 3: [4], 4: [5], 5: [6], 6: [7, 8], 7: [7, 8]}
COUNTRIES = {1: "KSA (SFDA)", 2: "PK (DRAP)"}
FLAGS = {1: "QR failed", 2: "Seal broken", 4: "Temperature", 8: "Duplicate serial", 32: "GPS gaps"}


def b32(text):
    return "0x" + keccak(text=text).hex()


def entity_address(name):
    return to_checksum_address(keccak(text="entity:" + name)[12:])


def flag_names(flags):
    return [n for bit, n in FLAGS.items() if flags & bit]


class DApp:
    def __init__(self, rpc=None):
        rpc = rpc or os.environ.get("PHARMACHAIN_RPC", "http://127.0.0.1:8545")
        try:                                           # a Hardhat node is running (local use)
            self.w3 = connect(rpc)
            self.network = f"Hardhat local (chain {self.w3.eth.chain_id})"
        except Exception:                              # no node (e.g. Streamlit Cloud): in-memory chain
            from web3 import EthereumTesterProvider, Web3
            self.w3 = Web3(EthereumTesterProvider())
            self.network = "In-memory demo chain (resets when the app restarts)"
        self.regulator, self.gateway = self.w3.eth.accounts[0], self.w3.eth.accounts[1]
        self.abi = json.load(open(os.path.join(ROOT, "artifacts", "contracts", "PharmaChain.sol",
                                               "PharmaChain.json")))["abi"]
        self.state = json.load(open(STATE_FILE)) if os.path.exists(STATE_FILE) else {}
        self.pc = None
        addr = self.state.get("address")
        if addr and self.w3.eth.get_code(addr):        # contract still exists on this node
            self.pc = self.w3.eth.contract(address=addr, abi=self.abi)

    # ------------------------------------------------------------------ state
    def _save(self):
        json.dump(self.state, open(STATE_FILE, "w"), indent=1)

    def is_ready(self):
        return self.pc is not None

    def setup_network(self, progress=None):
        """Deploy a fresh contract and register the TRACE-X companies and medicines."""
        self.pc, _ = deploy(self.w3, self.regulator, self.gateway)
        p_file = os.path.join(DATA, "rule_params.json")
        p = json.load(open(p_file)) if os.path.exists(p_file) else {"qr_k": 4, "temp_k": 2, "tol_x10": 30}
        send(self.w3, self.pc.functions.setThresholds(p["qr_k"], p["temp_k"]), self.regulator)
        send(self.w3, self.pc.functions.setTempTolerance(p["tol_x10"]), self.regulator)

        ents = pd.read_csv(os.path.join(DATA, "entities.csv"))
        meds = pd.read_csv(os.path.join(DATA, "medicines.csv"))
        fns = [self.pc.functions.registerEntity(r.address, int(r.etype), int(r.country_code), bool(r.licence_active),
                                                int(r.licence_expiry), bool(r.importer)) for r in ents.itertuples()]
        fns += [self.pc.functions.addMedicine(r.medicine_key, int(r.min_x10), int(r.max_x10))
                for r in meds.itertuples()]
        # Setup calls are known to be valid, so send them with a fixed gas limit and without
        # waiting for each receipt (skips gas estimation: about 5x faster than send()).
        hashes = []
        for i, fn in enumerate(fns):
            hashes.append(fn.transact({"from": self.regulator, "gas": 200_000}))
            if progress and i % 50 == 0:
                progress(i / len(fns))
        assert all(self.w3.eth.wait_for_transaction_receipt(h).status == 1 for h in hashes[-5:])
        companies = [{"name": r.entity_id, "address": r.address, "etype": int(r.etype),
                      "country": int(r.country_code), "importer": bool(r.importer),
                      "licence_active": bool(r.licence_active)} for r in ents.itertuples()]
        self.state = {"address": self.pc.address, "companies": companies,
                      "medicines": meds[["medicine_id", "min_x10", "max_x10"]].to_dict("records"), "batches": {}, "start_block": self.w3.eth.block_number}
        self._save()

    # -------------------------------------------------------------- regulator
    def settings(self):
        f = self.pc.functions
        return {"qr_threshold": f.qrThreshold().call(), "temp_threshold": f.tempThreshold().call(),
                "temp_tolerance_c": f.tempToleranceX10().call() / 10}

    def set_rules(self, qr_k, temp_k, tol_c):
        r1 = send(self.w3, self.pc.functions.setThresholds(int(qr_k), int(temp_k)), self.regulator)
        r2 = send(self.w3, self.pc.functions.setTempTolerance(int(round(tol_c * 10))), self.regulator)
        return r1[0] == "ok" and r2[0] == "ok", r1[1] or r2[1]

    def register_company(self, name, etype, country, licence_active=True, importer=False):
        addr = entity_address(name)
        fn = self.pc.functions.registerEntity(addr, etype, country, licence_active, 4102444800, importer)
        status, reason, _, _ = send(self.w3, fn, self.regulator)
        if status == "ok":
            self.state["companies"] = [c for c in self.state["companies"] if c["name"] != name]
            self.state["companies"].append({"name": name, "address": addr, "etype": etype, "country": country,
                                            "importer": importer, "licence_active": licence_active})
            self._save()
        return status, reason

    def suspend_company(self, name):
        c = self.company(name)
        status, reason, _, _ = send(self.w3, self.pc.functions.suspendEntity(c["address"]), self.regulator)
        if status == "ok":
            c["licence_active"] = False
            self._save()
        return status, reason

    def companies(self, etypes=None, country=None):
        out = [c for c in self.state.get("companies", []) if etypes is None or c["etype"] in etypes]
        if country is not None:      # same country, or a licensed importer from anywhere
            out = [c for c in out if c["country"] == country or c["importer"]]
        return out

    def company(self, name):
        return next(c for c in self.state["companies"] if c["name"] == name)

    def company_by_address(self, addr):
        return next((c for c in self.state["companies"] if c["address"].lower() == addr.lower()), None)

    def flagged_batches(self):
        logs = self.pc.events.RuleViolation().get_logs(from_block=self.state.get("start_block", 0))
        rows = [{"batch": self.batch_name(l["args"]["batchId"]), "leg": l["args"]["leg"],
                 "step": STEPS[l["args"]["step"]], "warnings": ", ".join(flag_names(l["args"]["flags"]))}
                for l in logs]
        return pd.DataFrame(rows)

    # ------------------------------------------------------------ supply chain
    def batch_name(self, key):
        k = key if isinstance(key, str) else "0x" + bytes(key).hex()
        return self.state.get("batches", {}).get(k, k[:12] + "...")

    def batch_names(self):
        return list(self.state.get("batches", {}).values())

    def create_batch(self, name, medicine_id, manufacturer, serial, expiry_date):
        m = self.company(manufacturer)
        fn = self.pc.functions.mintBatch(b32(name), b32(medicine_id), m["address"], b32(serial),
                                         int(pd.Timestamp(expiry_date).timestamp()))
        status, reason, _, _ = send(self.w3, fn, self.gateway)
        if status == "ok":
            self.state["batches"][b32(name)] = name
            self._save()
        return status, reason

    def batch_info(self, name):
        (exists, medicine, manufacturer, country, expiry, last_leg, last_step, started, n_events, n_viol,
         qr_fails, temp_exc, gps_gaps, head) = self.pc.functions.batches(b32(name)).call()
        if not exists:
            return None
        med = next((m["medicine_id"] for m in self.state["medicines"] if b32(m["medicine_id"]) == "0x" + medicine.hex()),
                   "?")
        mc = self.company_by_address(manufacturer)
        return {"medicine": med, "manufacturer": mc["name"] if mc else manufacturer, "country": COUNTRIES.get(country),
                "expiry": pd.Timestamp(expiry, unit="s").date(), "events": n_events, "violations": n_viol,
                "qr_fails": qr_fails, "temp_excursions": temp_exc, "history_head": "0x" + head.hex(),
                "next": self.next_step(name)}

    def next_step(self, name):
        b = self.pc.functions.batches(b32(name)).call()
        exists, country, last_leg, last_step, started = b[0], b[3], b[5], b[6], b[7]
        if not exists:
            return None
        if not started:
            leg, step = 0, 0
        elif last_step == 7:
            leg, step = last_leg + 1, 0
        else:
            leg, step = last_leg, last_step + 1
        return {"leg": leg, "step": step, "step_name": STEPS[step], "roles": STEP_ROLES[step], "country": country}

    def record_step(self, name, actor_name, temperature, qr_ok, seal_ok, duplicate_serial=False):
        nxt = self.next_step(name)
        actor = self.company(actor_name)["address"]
        ts = int(time.time())
        temp_x10 = int(round(temperature * 10))
        evidence = "0x" + keccak(encode(
            ["bytes32", "uint8", "uint8", "address", "uint64", "int16", "bool", "bool", "bool"],
            [bytes.fromhex(b32(name)[2:]), nxt["leg"], nxt["step"], actor, ts, temp_x10, qr_ok, seal_ok,
             duplicate_serial])).hex()
        ev = (b32(name), nxt["leg"], nxt["step"], actor, ts, temp_x10, qr_ok, seal_ok, duplicate_serial, True, evidence)
        status, reason, rcpt, _ = send(self.w3, self.pc.functions.recordEvent(ev), self.gateway)
        flags = 0
        if rcpt is not None:
            from web3.logs import DISCARD
            for log in self.pc.events.RuleViolation().process_receipt(rcpt, errors=DISCARD):
                flags |= log["args"]["flags"]
        return status, reason, flag_names(flags)

    # ---------------------------------------------------------------- dataset
    def dataset_batches(self):
        labels = pd.read_csv(os.path.join(DATA, "labels.csv"))
        return labels[["batch_id", "fraud_type"]]

    def load_dataset_batch(self, batch_id):
        """Mint one TRACE-X batch and replay all of its recorded events."""
        b = pd.read_csv(os.path.join(DATA, "batches.csv")).set_index("batch_id").loc[batch_id]
        status, reason, _, _ = send(self.w3, self.pc.functions.mintBatch(
            b.batch_key, b.medicine_key, b.manufacturer, b.serial_hash, int(b.expiry)), self.gateway)
        if status != "ok":
            return status, reason, 0, 0
        self.state["batches"][b.batch_key] = batch_id
        self._save()
        ev = pd.read_csv(os.path.join(DATA, "events.csv"))
        ev = ev[ev.batch_id == batch_id].sort_values(["leg", "step"])
        ok = 0
        for r in ev.itertuples():
            ok += send(self.w3, self.pc.functions.recordEvent(event_input(r)), self.gateway)[0] == "ok"
        return "ok", "", ok, len(ev)

    # ----------------------------------------------------------------- verify
    def history(self, name):
        key = b32(name)
        recs = self.pc.events.EventRecorded().get_logs(from_block=self.state.get("start_block", 0), argument_filters={"batchId": key})
        viols = self.pc.events.RuleViolation().get_logs(from_block=self.state.get("start_block", 0), argument_filters={"batchId": key})
        vmap = {(v["args"]["leg"], v["args"]["step"]): v["args"]["flags"] for v in viols}
        alerts = self.pc.events.LicenceAlert().get_logs(from_block=self.state.get("start_block", 0), argument_filters={"batchId": key})
        amap = {(x["args"]["leg"], x["args"]["step"]) for x in alerts}
        rows = []
        for l in recs:
            a = l["args"]
            c = self.company_by_address(a["actor"])
            blk = self.w3.eth.get_block(l["blockNumber"])
            flags = vmap.get((a["leg"], a["step"]), 0)
            rows.append({"block": l["blockNumber"], "time": pd.Timestamp(blk["timestamp"], unit="s"),
                         "leg": a["leg"], "step": STEPS[a["step"]], "company": c["name"] if c else a["actor"],
                         "status": "⚠️ " + ", ".join(flag_names(flags)) if flags
                         else "ℹ️ Licence alert (regulator to review)" if (a["leg"], a["step"]) in amap else "✅ OK",
                         "tx": "0x" + l["transactionHash"].hex()[-8:]})
        return pd.DataFrame(rows)
