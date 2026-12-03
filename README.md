# TRACE-X PharmaChain

A smart contract that follows a medicine batch from factory to pharmacy and checks every step against the rules. Impossible actions are rejected. Suspicious evidence is flagged and kept as a tamper-proof record.

Built for the FLARE Open Innovation hackathon. Deployed on Mantle Sepolia: [`0xd5F7…5d50D`](https://sepolia.mantlescan.xyz/address/0xd5F7e9caE991F3D9e8Bd5d98e1556FE497e5d50D).

**Live demo**
- Dashboard: https://pharmachain.streamlit.app (track and verify medicine batches)
- Contract console: https://pharmachain-console.streamlit.app (try each fraud yourself and see whether the contract accepts, flags or blocks it)

The live demo runs on a temporary in-memory blockchain inside the app, not on Mantle Sepolia. On the dashboard all visitors share one chain. It sets itself up automatically (about one minute) after the app wakes from sleep. The console gives each visitor their own chain.

---

## The problem

Fake and spoiled medicines enter the supply chain through a few simple gaps:

- a made-up factory creates a batch,
- a real serial number is copied onto fake packs,
- an expiry date is relabelled,
- stock is diverted to another country through a company that should not handle it,
- a vaccine sits too warm for hours and nobody notices.

Today each company keeps its own records, so nobody can prove after the fact what happened, and a record can be edited quietly.

## What this project does

1. **Rejects** actions that should never happen, such as a batch from an unregistered factory or a step done out of order.
2. **Flags** suspicious evidence, such as a broken seal or a repeated failed QR scan. It still records the event, because flagged evidence is exactly what an investigator needs.
3. **Chains** each event's evidence hash into one running hash per batch. If anyone edits an old record, the hash no longer matches.

```mermaid
flowchart LR
    S[Sensors / QR / seal data] --> G[Gateway<br/>Python + Web3.py]
    G -->|recordEvent| C{{PharmaChain<br/>smart contract}}
    R[Regulator] -->|register companies,<br/>set thresholds| C
    C -->|rejected| X[Transaction reverts<br/>with a reason]
    C -->|accepted| L[Event log + hash chain]
    L -->|flags raised| V[RuleViolation event]
    L -->|licence problem| A[Flag or regulator alert<br/>design option]
    L --> D[Streamlit dashboard<br/>verify a batch]
```

## How a batch moves

Each leg of the journey has eight ordered steps. The contract allows only the next step, done by the right type of company.

```mermaid
flowchart LR
    A[0 Manufacturing<br/>Manufacturer] --> B[1 Quality test<br/>Quality lab] --> C[2 Packaging<br/>Packaging centre] --> D[3 Warehouse in<br/>Warehouse] --> E[4 Shipment<br/>Logistics] --> F[5 Distributor receipt<br/>Distributor] --> G[6 Pharmacy receipt<br/>Pharmacy / Hospital] --> H[7 Sale<br/>Pharmacy / Hospital]
    H -. next leg starts at step 0 .-> A
```

## The rules in the contract

| Rule | What happens | Fraud it stops |
|---|---|---|
| Only a registered manufacturer can mint a batch | **Reject** | Unauthorised manufacturer |
| A serial number can be used once; stored expiry never changes | **Reject** | Duplicate batch, relabelling |
| Steps must be in order and done by the right company type | **Reject** | Unauthorised transfer |
| A company from another country must be a licensed importer | **Reject** | Diversion |
| No event after the batch expiry date | **Reject** | Selling expired medicine |
| Tamper seal broken | **Flag** (bit 1) | Tampering, theft |
| Serial number reported as duplicate | **Flag** (bit 3) | Counterfeit |
| QR scan fails at least `qrThreshold` times in a batch | **Flag** (bit 0) | Fake QR |
| Temperature outside range (plus tolerance) at least `tempThreshold` times | **Flag** (bit 2) | Cold-chain abuse |
| Company licence inactive or expired at event time | **Flag** or **regulator alert** (see trade-off below) | Regulatory breach |
| Missing GPS at least `gpsThreshold` times (off by default) | **Flag** (bit 5) | Untracked movement |

Why flags are counted instead of always raising: genuine batches also have the odd failed scan or temperature blip. The regulator can set how many are tolerated. The values used in my tests (QR = 4, temperature = 2, tolerance = 3 °C) came from tuning on the data.

## Results

Replayed **8,944 events from 465 batches** (265 fraudulent, 200 genuine) through the contract on a local Hardhat node. Every event was accepted, so the rules flag rather than block on this data.

![Flag rate by fraud type](docs/flag_rates.png)

The chart compares two ways of handling a company whose licence is inactive or expired.

- Theft, counterfeit, tampering, duplicate batch and fake QR were flagged **100%** of the time with either option.
- Temperature abuse was flagged 70% (Option A) or 60% (Option B) of the time.
- Genuine batches wrongly flagged: **16%** (Option A) or **4.5%** (Option B).
- The sample is stratified and has more fraud than real life, so precision here is **not** the real-world figure.

#### Trade-off: how to treat the licence rule

| Option | Fraud caught (recall) | Precision | Genuine batches wrongly flagged |
|---|---|---|---|
| A. Licence problem raises a normal flag | 0.73 | 0.86 | 16.0% |
| B. Licence problem is a separate regulator alert | 0.63 | 0.95 | 4.5% |

On its own the licence rule is weak (precision 0.73, 12.5% of genuine batches hit), but it also catches fraud the other rules miss.

- **Option A** catches more fraud but raises many false alarms on genuine batches.
- **Option B** keeps the licence check, but sends it to the regulator as a "please review" notice instead of marking the batch as failed. False alarms drop sharply, but some fraud is only caught if the regulator follows up.

Which option is better depends on how much a false alarm costs compared with a missed fraud. Both are possible with the same contract design; this is left open as a design choice.

### Attacks that need custody data

The dataset has no per-event custodian, so diversion, relabelling and unauthorised-manufacturer attacks cannot be seen in the replay. I injected those as synthetic tests and checked what the contract does:

![Injected attack tests](docs/attack_tests.png)

Every injected attack was blocked and every legitimate case was accepted (25–30 attempts per scenario). These are synthetic tests I designed, so they show the rules work as written, not that they catch every real attack.

### Cost

| Item | Gas |
|---|---|
| Deploy contract | 1.92 M |
| Record one event (median, 8,944 events) | about 61 k |
| Register a company | about 50 k |
| Mint a batch | about 122 k |

I also compared storing the full record on-chain against storing only a hash (the contract's design). For 500 events the full record cost a median of 146,532 gas per event and the hash-only record 27,571, so keeping the bulk data off-chain saves about 119 k gas per event.

## The app

A Streamlit dashboard sits on top of the contract. It has four pages: Home, Regulator (register companies, suspend licences), Supply chain (record steps), and Verify a batch (full history and warnings).

A second screen, the contract console (`dapp/console.py`), is for live demos. You choose every input and wallet yourself, and the contract answers **accepted**, **flagged** or **blocked**. It also has one-click fraud scenarios (fake gateway, relabelling, diversion, cold-chain abuse, edited records and more), each showing which rule handles it.

![Regulator page of the dashboard](docs/app_regulator.png)

## Project layout

```
contracts/              PharmaChain.sol (the smart contract)
  experiments/          EvidenceStore.sol, only for the storage-cost test
test/                   contract tests (16)
scripts/                deploy.js (Mantle Sepolia), measure_storage.js (storage-cost test)
pipeline/               chain.py helpers + the run order:
  02_replay.py            send the sample events through the contract
  03_evaluate.py          compare flags with the true fraud labels
  04_attack_injection.py  test attacks the data cannot show
  run_all.py              runs 02 -> 03 -> 04
  dataset_prep/           00, 01, 05: need the raw TRACE-X dataset (optional)
dapp/                   Streamlit dashboard (app.py) and contract console (console.py), with their Web3.py back ends
data/                   prepared 465-batch sample used by the pipeline
results/                CSVs behind every number in this README
docs/                   charts and dashboard screenshot
```

`results/deployment.json` is the last local test chain. `deployment-mantleSepolia.json` is the public testnet deployment.

## Run it

You need Python 3.10+ and Node 18+.

```bash
# 1. contract and tests (16 should pass), from this folder
npm install
npx hardhat test

# 2. start a local chain (leave this window open)
npx hardhat node
```

```bash
# 3. in a second window, from this folder
pip install -r requirements.txt
python pipeline/run_all.py        # replay -> evaluate -> attack tests (about 10 minutes)
streamlit run dapp/app.py       # open the dashboard
streamlit run dapp/console.py   # open the contract console (a second Streamlit window)
```

Both screens also run without `npx hardhat node`: they then use an in-memory blockchain, as the live demo does.

`run_all.py` runs `02_replay.py`, `03_evaluate.py` and `04_attack_injection.py` in order. You can also run them one by one.

The `data/` folder already holds the prepared sample, so you do not need the raw dataset. To rebuild `data/` from scratch, download TRACE-X v1 so that `Phase1_Dataset/Phase1_Dataset/dataset` sits next to this repo folder, then run `python pipeline/run_all.py --full`. The scripts in `pipeline/dataset_prep/` need that raw dataset.

To deploy to Mantle Sepolia, store a throwaway testnet key with `npx hardhat vars set MANTLE_PRIVATE_KEY`, then run `npx hardhat run scripts/deploy.js --network mantleSepolia`. No keys are kept in this repo.

## Limitations

- The data has no per-event custodian, so custody attacks are injected tests, not real detections.
- The licence rule is a trade-off: as a flag it raises false alarms on 16% of genuine batches; as a regulator alert it cuts that to 4.5% but catches less fraud on its own.
- The replay sample is stratified, so precision is optimistic.
- A gateway account submits events. If its sensors or key are compromised, bad data goes on-chain. The blockchain proves the record was not edited, not that the sensor told the truth.
- Tested on a local node and deployed once on a testnet. It has not had a security audit.

## Dataset

TRACE-X v1 (doi:10.5281/zenodo.21441110), 1,201,800 transactions. The `data/` folder holds the 465-batch sample used here.

## Tech

Solidity 0.8.24, OpenZeppelin AccessControl, Hardhat, Python, Web3.py, pandas, Streamlit, Mantle Sepolia.