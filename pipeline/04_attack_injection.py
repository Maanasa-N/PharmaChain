"""
Step 4 - Attack injection for fraud types that leave no evidence in TRACE-X v1 events.

diversion, relabel and unauthorized_manufacturer are labelled in v1, but the events
carry no field that reveals them. So for every labelled batch of these types we inject
the transaction the fraud would need, and check that the contract blocks it.
Genuine batches are used as controls: the lawful version of each action must still pass.

Scenarios (expected result in brackets)
  unauthorized_manufacturer  U1 mint by an unregistered factory              [blocked]
                             U2 mint by a registered non-manufacturer          [blocked]
                             U3 manufacturing event by another manufacturer   [blocked]
  relabel                    R1 re-mint same serial with a later expiry       [blocked]
                             R2 stored expiry unchanged afterwards            [blocked = unchanged]
  diversion                  D1 distributor receipt by an unregistered party  [blocked]
                             D2 receipt by a foreign, non-importer distributor[blocked]
  genuine (controls)         C1 normal distributor receipt                    [accepted]
                             C2 receipt by a foreign licensed importer        [accepted]

Requires a running node (npx hardhat node) and data/ from dataset_prep/01_prepare_data.py.
Run:  .venv\\Scripts\\python python\\04_attack_injection.py
"""
import os

import pandas as pd
from eth_utils import keccak, to_checksum_address

from chain import connect, deploy, event_input, register_entity, send

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "..", "data")
RES = os.path.join(HERE, "..", "results")
os.makedirs(RES, exist_ok=True)
ATTACK_TYPES = ["unauthorized_manufacturer", "relabel", "diversion"]
N_CONTROLS = 30
ONE_YEAR = 365 * 24 * 3600


def addr(text):
    return to_checksum_address(keccak(text=text)[12:])


def main():
    w3 = connect()
    regulator, gateway = w3.eth.accounts[0], w3.eth.accounts[1]
    pc, _ = deploy(w3, regulator, gateway)
    print(f"Fresh PharmaChain at {pc.address}")

    labels = pd.read_csv(os.path.join(DATA, "labels.csv"))
    bat = pd.read_csv(os.path.join(DATA, "batches.csv")).merge(labels, on="batch_id")
    evs = pd.read_csv(os.path.join(DATA, "events.csv"))
    ent = pd.read_csv(os.path.join(DATA, "entities.csv"))
    med = pd.read_csv(os.path.join(DATA, "medicines.csv"))

    targets = pd.concat([bat[bat.fraud_type.isin(ATTACK_TYPES)],
                         bat[bat.fraud_type == "genuine"].head(N_CONTROLS)])

    # ---- setup: entities and medicines used by the targets, plus foreign distributors
    print("Setting up entities and medicines ...")
    for r in ent.itertuples():
        register_entity(w3, pc, regulator, r)
    for r in med.itertuples():
        send(w3, pc.functions.addMedicine(r.medicine_key, int(r.min_x10), int(r.max_x10)), regulator)

    # 4 active distributors from the full TRACE-X entity list (one importer, one non-importer per country),
    # saved in data/ so this script does not need the raw dataset
    dist = pd.read_csv(os.path.join(DATA, "foreign_distributors.csv"))
    foreign = {}   # batch country code -> (non-importer address, importer address)
    for code, name, other in [(1, "KSA", "PK"), (2, "PK", "KSA")]:
        pool = dist[dist.country == other]
        non_imp = pool[~pool.is_importer].iloc[0]
        imp = pool[pool.is_importer].iloc[0]
        other_code = 2 if code == 1 else 1
        for e, is_imp in [(non_imp, False), (imp, True)]:
            row = pd.Series({"address": addr("entity:" + e.entity_id), "etype": 6, "country_code": other_code,
                             "licence_active": True, "licence_expiry": 4102444800, "importer": is_imp})
            register_entity(w3, pc, regulator, row)
        foreign[code] = (addr("entity:" + non_imp.entity_id), addr("entity:" + imp.entity_id))
    other_manufacturer = ent[ent.etype == 1].address.tolist()
    pharmacy = ent[ent.etype == 7].address.iloc[0]
    country_code = {"KSA": 1, "PK": 2}

    rows = []

    def attempt(b, scenario, expected, fn):
        status, reason, _, _ = send(w3, fn, gateway)
        outcome = "blocked" if status == "reverted" else "accepted"
        rows.append({"batch_id": b.batch_id, "fraud_type": b.fraud_type, "scenario": scenario,
                     "expected": expected, "outcome": outcome, "reason": reason, "correct": outcome == expected})
        return status

    print(f"Injecting attacks on {len(targets)} batches ...")
    for b in targets.itertuples():
        ev = evs[(evs.batch_id == b.batch_id) & (evs.leg == 0)].sort_values("step")

        # -- unauthorized_manufacturer: try to mint before the real mint
        if b.fraud_type == "unauthorized_manufacturer":
            fake_id = "0x" + keccak(text="fake:" + b.batch_id).hex()
            fake_serial = "0x" + keccak(text="fake-serial:" + b.batch_id).hex()
            attempt(b, "U1 mint by unregistered factory", "blocked",
                    pc.functions.mintBatch(fake_id, b.medicine_key, addr("factory:" + b.batch_id), fake_serial,
                                           int(b.expiry)))
            attempt(b, "U2 mint by registered non-manufacturer", "blocked",
                    pc.functions.mintBatch(fake_id, b.medicine_key, pharmacy, fake_serial, int(b.expiry)))

        # -- the real batch is minted normally
        assert send(w3, pc.functions.mintBatch(b.batch_key, b.medicine_key, b.manufacturer, b.serial_hash,
                                               int(b.expiry)), gateway)[0] == "ok"

        if b.fraud_type == "unauthorized_manufacturer":
            intruder = next(a for a in other_manufacturer if a != b.manufacturer)
            first = ev.iloc[0].copy()
            first["actor"] = intruder
            attempt(b, "U3 manufacturing event by another manufacturer", "blocked",
                    pc.functions.recordEvent(event_input(first)))

        if b.fraud_type == "relabel":
            attempt(b, "R1 re-mint same serial with later expiry", "blocked",
                    pc.functions.mintBatch("0x" + keccak(text="relabel:" + b.batch_id).hex(), b.medicine_key,
                                           b.manufacturer, b.serial_hash, int(b.expiry) + ONE_YEAR))
            unchanged = pc.functions.batches(b.batch_key).call()[4] == int(b.expiry)   # field 4 = expiry
            rows.append({"batch_id": b.batch_id, "fraud_type": b.fraud_type,
                         "scenario": "R2 stored expiry unchanged", "expected": "blocked",
                         "outcome": "blocked" if unchanged else "accepted", "reason": "expiry is immutable",
                         "correct": unchanged})

        if b.fraud_type in ("diversion", "genuine"):
            # replay the lawful leg-0 events up to and including the shipment (steps 0-4)
            for r in ev[ev.step <= 4].itertuples():
                assert send(w3, pc.functions.recordEvent(event_input(r)), gateway)[0] == "ok"
            receipt = ev[ev.step == 5].iloc[0].copy()
            non_importer, importer = foreign[country_code[b.country_of_origin]]
            if b.fraud_type == "diversion":
                for scen, who in [("D1 receipt by unregistered party", addr("diverter:" + b.batch_id)),
                                  ("D2 receipt by foreign non-importer", non_importer)]:
                    bad = receipt.copy()
                    bad["actor"] = who
                    attempt(b, scen, "blocked", pc.functions.recordEvent(event_input(bad)))
                attempt(b, "C1 normal distributor receipt", "accepted", pc.functions.recordEvent(event_input(receipt)))
            else:
                lawful_import = receipt.copy()
                lawful_import["actor"] = importer
                attempt(b, "C2 receipt by foreign licensed importer", "accepted",
                        pc.functions.recordEvent(event_input(lawful_import)))

    log = pd.DataFrame(rows)
    log.to_csv(os.path.join(RES, "attack_log.csv"), index=False)
    summary = log.groupby(["fraud_type", "scenario", "expected"]).agg(
        attempts=("correct", "size"), blocked=("outcome", lambda s: (s == "blocked").sum()),
        correct_pct=("correct", lambda s: round(100 * s.mean(), 1))).reset_index()
    summary.to_csv(os.path.join(RES, "attack_summary.csv"), index=False)
    print("\n" + summary.to_string(index=False))
    print("\nRevert reasons:\n" + log[log.outcome == "blocked"].reason.value_counts().to_string())


if __name__ == "__main__":
    main()
