"""
Runs the whole pipeline in order, so you do not have to remember the steps.

    python pipeline/run_all.py              replay -> evaluate -> attacks   (uses the data/ folder in the repo)
    python pipeline/run_all.py --full       also re-tunes the rules and rebuilds data/ from the raw dataset

Before running, start a local chain in a second window:
    (from the PharmaChain folder)
    npx hardhat compile
    npx hardhat node

--full needs the raw TRACE-X v1 files (see README, "Dataset"); without them it stops with a clear message.
"""
import argparse
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(HERE, "..", "..", "Phase1_Dataset", "Phase1_Dataset", "dataset")

DATA_STEPS = ["dataset_prep/00_tune_rules.py", "dataset_prep/01_prepare_data.py"]            # need the raw dataset, no blockchain
CHAIN_STEPS = ["02_replay.py", "03_evaluate.py", "04_attack_injection.py"]   # need the local node


def node_is_up(url="http://127.0.0.1:8545"):
    from web3 import Web3
    return Web3(Web3.HTTPProvider(url)).is_connected()


def run(script):
    print(f"\n=== {script} ===", flush=True)
    code = subprocess.run([sys.executable, os.path.join(HERE, script)], cwd=os.path.join(HERE, "..")).returncode
    if code != 0:
        sys.exit(f"{script} failed (exit code {code}). Fix that first, then run again.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true", help="also run steps 00 and 01 (needs the raw dataset)")
    steps = DATA_STEPS + CHAIN_STEPS if ap.parse_args().full else CHAIN_STEPS

    if any(s in DATA_STEPS for s in steps) and not os.path.isdir(RAW):
        sys.exit(f"Raw dataset not found at {os.path.abspath(RAW)}.\n"
                 "Download TRACE-X v1 (doi:10.5281/zenodo.21441110) or run without --full.")
    if any(s in CHAIN_STEPS for s in steps) and not node_is_up():
        sys.exit("No local chain at http://127.0.0.1:8545.\n"
                 "Open a second window and run:  npx hardhat node")

    for s in steps:
        run(s)
    print("\nAll done. Results are in the results/ folder.")
