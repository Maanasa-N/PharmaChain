"""Experiment 5: tune the GPS-gap threshold on the TRAIN split only.

A batch is flagged when it reaches k events with no GPS fix. We pick k with
Youden's J (TPR - FPR) for the three 'stealthy' fraud types that leave no
other clue in v1 (diversion, relabel, unauthorized_manufacturer).

Caveat: in TRACE-X v1 the generator drops GPS at the same rate for EVERY fraud
type, so this rule detects 'generated as fraud', not the diversion mechanism.
Run:  .venv\\Scripts\\python python\\05_tune_gps.py
"""
import os
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
DS = os.path.join(HERE, "..", "..", "..", "Phase1_Dataset", "Phase1_Dataset", "dataset")
RES = os.path.join(HERE, "..", "..", "results")
STEALTH = ["diversion", "relabel", "unauthorized_manufacturer"]

tx = pd.read_parquet(os.path.join(DS, "transactions.parquet"), columns=["batch_id", "gps_lat"])
b = pd.read_parquet(os.path.join(DS, "batches.parquet"), columns=["batch_id", "production_date"])
f = pd.read_parquet(os.path.join(DS, "fraud_events.parquet"), columns=["batch_id", "fraud_type"])
gaps = tx.gps_lat.isna().groupby(tx.batch_id).sum().rename("gaps")
df = b.merge(f, on="batch_id").merge(gaps, left_on="batch_id", right_index=True)
df["label"] = df.fraud_type.fillna("genuine")
train = df[pd.to_datetime(df.production_date) < "2025-09-01"]
print(f"Train split: {len(train)} batches")

rows = []
gen = train[train.label == "genuine"]
for k in range(1, 7):
    row = {"gps_k": k, "fpr_genuine": round((gen.gaps >= k).mean(), 4)}
    for t in STEALTH:
        row[f"tpr_{t}"] = round((train[train.label == t].gaps >= k).mean(), 4)
    row["tpr_stealth"] = round((train[train.label.isin(STEALTH)].gaps >= k).mean(), 4)
    row["J"] = round(row["tpr_stealth"] - row["fpr_genuine"], 4)
    rows.append(row)
tab = pd.DataFrame(rows)
print(tab.to_string(index=False))
best = int(tab.loc[tab.J.idxmax(), "gps_k"])
print(f"\nBest GPS-gap threshold by Youden J: k = {best}")
os.makedirs(os.path.join(RES, "exp5_gps"), exist_ok=True)
tab.to_csv(os.path.join(RES, "exp5_gps", "tuning_gps.csv"), index=False)
