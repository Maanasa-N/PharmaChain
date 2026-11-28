"""
Step 0 - Tune rule thresholds on the TRAIN split only (production_date < 2025-09-01).

The contract counts anomalies per batch and flags only when a count reaches a threshold:
  * QR rule:   flag when the number of failed QR scans in the batch reaches QR_K
  * Temp rule: an event is an excursion if it is more than TOL degrees outside the
               medicine's band; flag when the number of excursions reaches TEMP_K

For each candidate setting we compute, at batch level:
  TPR = share of target-fraud batches flagged, FPR = share of genuine batches flagged
and pick the setting with the highest Youden J = TPR - FPR.
The chosen values are saved to data/rule_params.json and used by 02_replay.py.

Run:  .venv\\Scripts\\python python\\00_tune_rules.py
"""
import json
import os

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_IN = os.path.join(HERE, "..", "..", "..", "Phase1_Dataset", "Phase1_Dataset", "dataset")
OUT = os.path.join(HERE, "..", "..", "data")
RES = os.path.join(HERE, "..", "..", "results")
os.makedirs(OUT, exist_ok=True)
os.makedirs(RES, exist_ok=True)
SPLIT_DATE = "2025-09-01"
QR_TARGETS = {"fake_qr", "counterfeit", "duplicate_batch"}
TEMP_TARGETS = {"temperature"}

# ---- load train batches with labels and storage bands
b = pd.read_parquet(os.path.join(DATA_IN, "batches.parquet"))
b = b[b.production_date < SPLIT_DATE]
b = b.merge(pd.read_parquet(os.path.join(DATA_IN, "fraud_events.parquet")), on="batch_id")
b = b.merge(pd.read_parquet(os.path.join(DATA_IN, "medicines.parquet"))[["medicine_id", "storage_min", "storage_max"]],
            on="medicine_id")
b["ft"] = b.fraud_type.fillna("genuine")

t = pd.read_parquet(os.path.join(DATA_IN, "transactions.parquet"),
                    columns=["batch_id", "temperature", "qr_verified"])
t = t.merge(b[["batch_id", "storage_min", "storage_max"]], on="batch_id")
# use the same rounding as the contract (tenths of a degree)
temp_x10 = (t.temperature * 10).round()
t["over_x10"] = np.maximum(temp_x10 - t.storage_max * 10, t.storage_min * 10 - temp_x10).clip(lower=0)
t["qr_fail"] = ~t.qr_verified
print(f"Train split: {len(b)} batches, {len(t)} events")


def score(flagged, targets):
    ft = b.set_index("batch_id").ft.reindex(flagged.index)
    tpr = flagged[ft.isin(targets)].mean()
    fpr = flagged[ft == "genuine"].mean()
    other = flagged[~ft.isin(targets) & (ft != "genuine")].mean()
    return tpr, fpr, other


# ---- QR: sweep the count threshold
qr_count = t.groupby("batch_id").qr_fail.sum()
qr_rows = []
for k in range(1, 11):
    tpr, fpr, other = score(qr_count >= k, QR_TARGETS)
    qr_rows.append({"qr_k": k, "tpr": tpr, "fpr_genuine": fpr, "flag_other_fraud": other, "J": tpr - fpr})
qr = pd.DataFrame(qr_rows).round(4)
print("\nQR rule (targets: fake_qr, counterfeit, duplicate_batch)\n" + qr.to_string(index=False))

# ---- Temperature: sweep tolerance (tenths of a degree) x count threshold
temp_rows = []
for tol in range(0, 61, 5):                 # 0.0 .. 6.0 degrees
    exc = (t.over_x10 > tol).groupby(t.batch_id).sum()
    for k in range(1, 7):
        tpr, fpr, other = score(exc >= k, TEMP_TARGETS)
        temp_rows.append({"tol_x10": tol, "temp_k": k, "tpr": tpr, "fpr_genuine": fpr, "flag_other_fraud": other,
                          "J": tpr - fpr})
temp = pd.DataFrame(temp_rows).round(4)
print("\nTemperature rule, top 10 by J (target: temperature)\n" +
      temp.sort_values("J", ascending=False).head(10).to_string(index=False))

best_qr = qr.loc[qr.J.idxmax()]
best_t = temp.loc[temp.J.idxmax()]
params = {"qr_k": int(best_qr.qr_k), "tol_x10": int(best_t.tol_x10), "temp_k": int(best_t.temp_k),
          "train_qr": best_qr.to_dict(), "train_temp": best_t.to_dict()}
json.dump(params, open(os.path.join(OUT, "rule_params.json"), "w"), indent=2)
qr.to_csv(os.path.join(RES, "tuning_qr.csv"), index=False)
temp.to_csv(os.path.join(RES, "tuning_temp.csv"), index=False)
print(f"\nChosen: QR_K={params['qr_k']}, TOL={params['tol_x10'] / 10:.1f} C, TEMP_K={params['temp_k']}"
      f"  -> saved to data/rule_params.json")
