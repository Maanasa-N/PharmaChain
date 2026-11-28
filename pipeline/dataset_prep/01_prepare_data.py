"""
Step 1 - Prepare TRACE-X v1 for blockchain replay.

* Removes every label column from the events (no leakage into the contract).
* Uses the dataset's temporal split: test = batches produced from 2025-09-01.
* Draws a stratified sample: up to N batches per fraud type + M genuine batches.
* Assigns a deterministic custodian (entity) to every event, because v1 has
  no per-event custodian column.
* Converts everything to the on-chain formats (bytes32 ids, addresses, unix
  time, temperature in tenths of a degree) and hashes each full evidence record.

Run:  .venv\\Scripts\\python python\\01_prepare_data.py --per-type 30 --genuine 200
"""
import argparse
import hashlib
import os

import pandas as pd
from eth_abi import encode
from eth_utils import keccak, to_checksum_address

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
DATA = os.path.join(ROOT, "Phase1_Dataset", "Phase1_Dataset", "dataset")
OUT = os.path.join(HERE, "..", "..", "data")
os.makedirs(OUT, exist_ok=True)

SPLIT_DATE = "2025-09-01"
LABEL_COLS = ["is_fraud_ground_truth", "fraud_type", "is_masked", "is_suspicious_genuine",
              "is_fraud_detected", "rolling_excursion_rate", "cumulative_excursion_time"]
STEPS = ["manufacturing", "quality_test", "packaging", "warehouse_in", "shipment",
         "distributor_receipt", "pharmacy_receipt", "sale"]
ETYPE = {"manufacturer": 1, "quality_lab": 2, "packaging_center": 3, "warehouse": 4,
         "logistics": 5, "distributor": 6, "pharmacy": 7, "hospital": 8}
COUNTRY = {"KSA": 1, "PK": 2}
STEP_ROLE = {1: "quality_lab", 2: "packaging_center", 3: "warehouse", 4: "logistics", 5: "distributor"}


def b32(text):
    """String id -> bytes32 hex (same as ethers.id / Solidity keccak256(bytes(text)))."""
    return "0x" + keccak(text=text).hex()


def entity_address(entity_id):
    """Deterministic fake address for an entity (entities never sign; the gateway does)."""
    return to_checksum_address(keccak(text="entity:" + entity_id)[12:])


def unix(date_str):
    return int(pd.Timestamp(date_str).timestamp())


def pick(options, *key_parts):
    """Reproducible choice: sha256(key) mod n."""
    h = int(hashlib.sha256("|".join(map(str, key_parts)).encode()).hexdigest(), 16)
    return options[h % len(options)]


def main(per_type, genuine, seed):
    print("Loading parquet files ...")
    ent = pd.read_parquet(os.path.join(DATA, "entities.parquet"))
    med = pd.read_parquet(os.path.join(DATA, "medicines.parquet"))
    bat = pd.read_parquet(os.path.join(DATA, "batches.parquet"))
    lab = pd.read_parquet(os.path.join(DATA, "fraud_events.parquet"))

    # ---- 1. sample batches from the test split, stratified by fraud type
    test = bat[bat.production_date >= SPLIT_DATE].merge(lab, on="batch_id")
    test["fraud_type"] = test.fraud_type.fillna("genuine")
    parts = []
    for ftype, grp in test.groupby("fraud_type"):
        n = genuine if ftype == "genuine" else per_type
        parts.append(grp.sample(min(n, len(grp)), random_state=seed))
    sample = pd.concat(parts).sort_values("batch_id")
    print("Sampled batches per type:\n" + sample.fraud_type.value_counts().to_string())

    # ground truth kept in its own file, joined only at evaluation time
    sample[["batch_id", "is_fraud_ground_truth", "fraud_type", "country_of_origin"]].to_csv(
        os.path.join(OUT, "labels.csv"), index=False)

    # ---- 2. events of the sampled batches, labels removed
    tx = pd.read_parquet(os.path.join(DATA, "transactions.parquet"),
                         filters=[("batch_id", "in", sample.batch_id.tolist())])
    tx = tx.drop(columns=[c for c in LABEL_COLS if c in tx.columns])
    tx = tx.sort_values(["batch_id", "batch_tx_index"]).reset_index(drop=True)

    # ---- 3. custodian assignment (documented assumption)
    # Intermediaries are drawn only from licence-active entities: v1 fraud labels do not
    # depend on custodians, so assigning unlicensed ones would create fake violations.
    # The manufacturer is real data (batches.manufacturer_id), whatever its licence status.
    active = ent[ent.license_status == "active"]
    by_type = {(t, c): sorted(g.entity_id) for (t, c), g in active.groupby(["entity_type", "country"])}
    manu = sample.set_index("batch_id").manufacturer_id
    custodians = []
    for r in tx.itertuples():
        step = STEPS.index(r.event_type)
        if step == 0:
            who = manu[r.batch_id]
        elif step in STEP_ROLE:
            who = pick(by_type[(STEP_ROLE[step], r.country)], r.batch_id, r.leg, STEP_ROLE[step])
        else:  # pharmacy_receipt and sale: same pharmacy or hospital
            kind = pick(["pharmacy", "pharmacy", "pharmacy", "hospital"], r.batch_id, r.leg, "endpoint")
            who = pick(by_type[(kind, r.country)], r.batch_id, r.leg, kind)
        custodians.append(who)
    tx["custodian_id"] = custodians

    # ---- 4. on-chain encodings
    tx["batch_key"] = tx.batch_id.map(b32)
    tx["step"] = tx.event_type.map(STEPS.index)
    tx["actor"] = tx.custodian_id.map(entity_address)
    tx["ts"] = (pd.to_datetime(tx.timestamp) - pd.Timestamp("1970-01-01")) // pd.Timedelta(seconds=1)
    tx["temp_x10"] = (tx.temperature * 10).round().astype(int)

    # full evidence record -> keccak256(abi.encode(...)); this is what gets anchored
    # GPS is missing in ~3.5 % of v1 events: encode it as the sentinel -999 degrees.
    tx["gps_lat"] = tx.gps_lat.fillna(-999.0)
    tx["gps_lng"] = tx.gps_lng.fillna(-999.0)

    def evidence_hash(r):
        payload = encode(
            ["bytes32", "uint8", "uint8", "address", "uint64", "int32", "uint32", "int64", "int64",
             "uint32", "bool", "uint8", "bool", "bool", "bool", "bool", "string"],
            [bytes.fromhex(r.batch_key[2:]), r.leg, r.step, r.actor, r.ts,
             int(round(r.temperature * 100)), int(round(r.humidity * 10)),
             int(round(r.gps_lat * 1e6)), int(round(r.gps_lng * 1e6)), int(round(r.weight * 1000)),
             bool(r.door_open), int(r.battery_level), bool(r.qr_verified), bool(r.rfid_scanned),
             bool(r.seal_intact), bool(r.duplicate_serial), r.sensor_id])
        return "0x" + keccak(payload).hex()

    tx["evidence_hash"] = [evidence_hash(r) for r in tx.itertuples()]
    tx.to_csv(os.path.join(OUT, "events.csv"), index=False)

    # ---- 5. batches, entities, medicines needed for the replay
    sample = sample.assign(
        batch_key=sample.batch_id.map(b32),
        medicine_key=sample.medicine_id.map(b32),
        manufacturer=sample.manufacturer_id.map(entity_address),
        serial_hash=sample.serial_number.map(b32),
        expiry=sample.expiry_date.map(unix),
    )
    sample[["batch_id", "batch_key", "medicine_id", "medicine_key", "manufacturer_id", "manufacturer",
            "serial_hash", "expiry"]].to_csv(os.path.join(OUT, "batches.csv"), index=False)

    used = set(tx.custodian_id) | set(sample.manufacturer_id)
    e = ent[ent.entity_id.isin(used)].copy()
    e["address"] = e.entity_id.map(entity_address)
    e["etype"] = e.entity_type.map(ETYPE)
    e["country_code"] = e.country.map(COUNTRY)
    e["licence_active"] = e.license_status == "active"
    # v1 inconsistency: 73 % of entities (1,346 of them "active") have license_expiry before the
    # test period. We treat license_status as the regulator's authority and do not use the date.
    e["licence_expiry"] = unix("2100-01-01")
    e["importer"] = e.is_importer.astype(bool)
    e[["entity_id", "entity_type", "address", "etype", "country_code", "licence_active", "licence_expiry",
       "importer"]].to_csv(
        os.path.join(OUT, "entities.csv"), index=False)

    m = med[med.medicine_id.isin(sample.medicine_id)].copy()
    m["medicine_key"] = m.medicine_id.map(b32)
    m["min_x10"] = m.storage_min * 10
    m["max_x10"] = m.storage_max * 10
    m[["medicine_id", "medicine_key", "min_x10", "max_x10"]].to_csv(os.path.join(OUT, "medicines.csv"), index=False)

    print(f"\nWrote {len(sample)} batches, {len(tx)} events, {len(e)} entities, {len(m)} medicines to {os.path.abspath(OUT)}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-type", type=int, default=30, help="batches per fraud type")
    ap.add_argument("--genuine", type=int, default=200, help="genuine batches")
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()
    main(a.per_type, a.genuine, a.seed)
