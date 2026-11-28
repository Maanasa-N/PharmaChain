"""
Step 3 - Evaluate the replay against the hidden ground truth.

A batch counts as "flagged" if any of its events raised a RuleViolation (a hard flag) or was reverted.
A licence problem is only a soft LicenceAlert: it is reported separately and does not flag the batch.
Run:  .venv\\Scripts\\python python\\03_evaluate.py
"""
import os

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "..", "data")
RES = os.path.join(HERE, "..", "results")
RULES = {1: "qr", 2: "seal", 4: "temp", 8: "dup_serial", 32: "gps"}   # hard flags (bit 4 is unused)

log = pd.read_csv(os.path.join(RES, "replay_log.csv"))
labels = pd.read_csv(os.path.join(DATA, "labels.csv"))

# ---- batch-level decisions
log["reverted"] = log.status == "reverted"
for bit, name in RULES.items():
    log[name] = (log["flags"] & bit) > 0   # note: log.flags is a pandas attribute, use ["flags"]
log["licence"] = log["licence_alert"].astype(bool)   # soft alert, not part of the hard flags
per_batch = log.groupby("batch_id")[["reverted", *RULES.values(), "licence"]].any()
per_batch["flagged"] = per_batch[[*RULES.values(), "reverted"]].any(axis=1)
df = labels.merge(per_batch, left_on="batch_id", right_index=True, how="left").fillna(False)

# ---- flag rate per fraud type, and per rule
cols = ["flagged", *RULES.values(), "reverted", "licence"]
table = df.groupby("fraud_type")[cols].mean().mul(100).round(1)
table.insert(0, "n", df.groupby("fraud_type").size())
print("Percent of batches flagged, by fraud type and by rule:\n")
print(table.to_string())

# ---- overall confusion matrix (fraud vs genuine), with a rule ablation
fraud = df.is_fraud_ground_truth.astype(bool)
ALL = [*RULES.values(), "reverted"]
variants = [("hard flags only (current design)", ALL), ("hard flags + licence as a flag (old design)", ALL + ["licence"])]
variants += [(f"only {r}", [r]) for r in [*RULES.values(), "licence"]]
ablation = []
for label, rules in variants:
    flagged = df[rules].any(axis=1)
    tp = int((flagged & fraud).sum()); fn = int((~flagged & fraud).sum())
    fp = int((flagged & ~fraud).sum()); tn = int((~flagged & ~fraud).sum())
    ablation.append({"rules": label, "TP": tp, "FN": fn, "FP": fp, "TN": tn,
                     "recall": round(tp / (tp + fn), 3) if tp + fn else 0,
                     "precision": round(tp / (tp + fp), 3) if tp + fp else 0,
                     "genuine_false_rejection": round(fp / (fp + tn), 3) if fp + tn else 0})
ablation = pd.DataFrame(ablation)
print("\nRule ablation (batch level):\n" + ablation.to_string(index=False))
print("(sample is stratified, so precision here is NOT the real-world precision)")
ablation.to_csv(os.path.join(RES, "rule_ablation.csv"), index=False)

# ---- cost
ok = log[log.status == "ok"]
setup = pd.read_csv(os.path.join(RES, "setup_log.csv"))
print("\nGas per accepted event: mean={:.0f}  median={:.0f}  max={:.0f}".format(
    ok.gas_used.mean(), ok.gas_used.median(), ok.gas_used.max()))
print("Gas per setup tx by kind:\n" + setup.groupby("kind").gas_used.mean().round(0).to_string())
print(f"Latency per event (local node): median={log.latency_ms.median():.1f} ms")
print("\nRevert reasons:\n" + log[log.reverted].reason.value_counts().to_string())

table.to_csv(os.path.join(RES, "flag_rates_by_type.csv"))
df.to_csv(os.path.join(RES, "batch_decisions.csv"), index=False)
print(f"\nSaved tables to {os.path.abspath(RES)}")
