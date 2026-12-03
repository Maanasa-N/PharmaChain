"""
Back end for the Remix-style contract console (console.py).
Plain Python, no Streamlit, so it can be tested on its own.

- Console: deploy PharmaChain, call any function from any account, decode the result.
- World:   a small demo supply chain (one medicine, a few companies) on a fresh contract.
- SCENARIOS: one-click fraud attempts, each showing which rule handles it.
"""
import json
import os
import re
import time

from eth_abi import encode
from eth_utils import keccak, to_checksum_address
from web3 import Web3
from web3.exceptions import ContractLogicError

try:                                   # in-memory chain used by the online demo
    from eth_tester.exceptions import TransactionFailed
    REVERT_ERRORS = (ContractLogicError, TransactionFailed)
except ImportError:
    REVERT_ERRORS = (ContractLogicError,)
from web3.logs import DISCARD

HERE = os.path.dirname(os.path.abspath(__file__))
ARTIFACT = os.path.join(HERE, "..", "artifacts", "contracts", "PharmaChain.sol", "PharmaChain.json")

STEPS = ["Manufacturing", "Quality test", "Packaging", "Warehouse in", "Shipment",
         "Distributor receipt", "Pharmacy receipt", "Sale"]
FLAGS = {1: "QR failed", 2: "Seal broken", 4: "Temperature", 8: "Duplicate serial", 16: "Licence", 32: "GPS gaps"}
FAR_FUTURE = 4102444800           # 2100-01-01, licence expiry used for demo companies


def b32(text):
    """Text -> bytes32 id (keccak hash). A 0x… 64-hex string is used as it is."""
    if isinstance(text, str) and re.fullmatch(r"0x[0-9a-fA-F]{64}", text):
        return text
    return "0x" + keccak(text=str(text)).hex()


def company_address(name):
    return to_checksum_address(keccak(text="console:" + name)[12:])


def flag_names(flags):
    return [n for bit, n in FLAGS.items() if flags & bit]


def revert_reason(err):
    """require() message, or the name of a custom error (OpenZeppelin roles use one)."""
    s = str(err)
    m = re.search(r"reason string '([^']*)'", s)
    if m:
        return m.group(1)
    if "xe2Q}?" in s or "e2517d3f" in s:     # AccessControlUnauthorizedAccount on the in-memory chain
        return "caller does not have the required role (AccessControlUnauthorizedAccount)"
    m = re.search(r"execution reverted: (?!b')(.+)", s)
    if m:
        return m.group(1)
    m = re.search(r"custom error \\?'(\w+)", s)
    if m and m.group(1) == "AccessControlUnauthorizedAccount":
        return "caller does not have the required role (AccessControlUnauthorizedAccount)"
    if m:
        return m.group(1)
    return s[:160]


# ---------------------------------------------------------------------------- console
class Console:
    def __init__(self, rpc="http://127.0.0.1:8545"):
        self.w3 = Web3(Web3.HTTPProvider(rpc))
        if self.w3.is_connected():                 # a Hardhat node is running (local use)
            self.network = f"Hardhat local · chain {self.w3.eth.chain_id}"
        else:                                      # no node (e.g. Streamlit Cloud): private in-memory chain
            from web3 import EthereumTesterProvider
            self.w3 = Web3(EthereumTesterProvider())
            self.network = "In-memory demo chain (only you see it; resets when you reload)"
        acc = self.w3.eth.accounts
        self.accounts = {"Regulator": acc[0], "Gateway": acc[1], "Outsider": acc[5]}
        art = json.load(open(ARTIFACT))
        self.abi, self.bytecode = art["abi"], art["bytecode"]
        self.pc = None

    # ---- contract
    def deploy(self):
        factory = self.w3.eth.contract(abi=self.abi, bytecode=self.bytecode)
        tx = factory.constructor(self.accounts["Regulator"], self.accounts["Gateway"]).transact(
            {"from": self.accounts["Regulator"]})
        rcpt = self.w3.eth.wait_for_transaction_receipt(tx)
        self.pc = self.w3.eth.contract(address=rcpt.contractAddress, abi=self.abi)
        return {"address": rcpt.contractAddress, "gas": rcpt.gasUsed, "block": rcpt.blockNumber,
                "tx": "0x" + rcpt.transactionHash.hex()}

    def attach(self, address):
        if self.w3.eth.get_code(address):
            self.pc = self.w3.eth.contract(address=address, abi=self.abi)
            return True
        return False

    def functions(self, kind):
        """kind='write' -> state-changing functions, 'read' -> view/pure (like Remix's orange/blue buttons)."""
        want = {"write": {"nonpayable", "payable"}, "read": {"view", "pure"}}[kind]
        return [f for f in self.abi if f["type"] == "function" and f["stateMutability"] in want]

    def balance(self, who):
        return float(self.w3.from_wei(self.w3.eth.get_balance(who), "ether"))

    # ---- calls
    def transact(self, name, args, sender):
        """Send one transaction. Returns a result dict the UI can show."""
        res = {"function": name, "from": sender, "args": args, "time": time.strftime("%H:%M:%S")}
        try:                                       # bad input (e.g. an empty address) fails before sending
            fn = getattr(self.pc.functions, name)(*args)
        except Exception as err:
            res.update(status="rejected", reason="invalid input: " + str(err).split("\n")[0][:160]
                       + " (check that every address box is filled in)", events=[], flags=0)
            return res
        try:
            rcpt = self.w3.eth.wait_for_transaction_receipt(fn.transact({"from": sender}))
        except REVERT_ERRORS as err:               # caught at gas estimation: nothing is mined
            res.update(status="rejected", reason=revert_reason(err), events=[], flags=0)
            return res
        events = []
        for ev in [e for e in self.abi if e["type"] == "event"]:
            for log in getattr(self.pc.events, ev["name"])().process_receipt(rcpt, errors=DISCARD):
                events.append({"event": log["event"], **{k: _show(v) for k, v in log["args"].items()}})
        flags = sum(e.get("flags", 0) for e in events if e["event"] == "RuleViolation")
        res.update(status="flagged" if flags else ("ok" if rcpt.status == 1 else "failed"), reason="",
                   tx="0x" + rcpt.transactionHash.hex(), block=rcpt.blockNumber, gas=rcpt.gasUsed,
                   events=events, flags=flags)
        return res

    def call(self, name, args):
        out = getattr(self.pc.functions, name)(*args).call()
        spec = next(f for f in self.abi if f.get("name") == name and f["type"] == "function")
        names = [o["name"] or f"value{i}" for i, o in enumerate(spec["outputs"])]
        values = out if isinstance(out, (list, tuple)) and len(names) > 1 else [out]
        return dict(zip(names, [_show(v) for v in values]))


def _show(v):
    if isinstance(v, (bytes, bytearray)):
        return "0x" + bytes(v).hex()
    if isinstance(v, (list, tuple)):
        return [_show(x) for x in v]
    return v


# ------------------------------------------------------------------------------ world
COMPANIES = [  # name, type, country, licence active, importer
    ("Al-Shifa Pharma (manufacturer, KSA)", 1, 1, True, False),
    ("Riyadh Quality Lab (KSA)", 2, 1, True, False),
    ("Jeddah Packaging (KSA)", 3, 1, True, False),
    ("Dammam Warehouse (KSA)", 4, 1, True, False),
    ("Gulf Logistics (KSA)", 5, 1, True, False),
    ("Najd Distributor (KSA)", 6, 1, True, False),
    ("City Pharmacy (KSA)", 7, 1, True, False),
    ("Lahore Distributor (PK, not importer)", 6, 2, True, False),
    ("Karachi Importer (PK, licensed importer)", 6, 2, True, True),
    ("Corner Pharmacy (KSA, licence to be suspended)", 7, 1, True, False),
]
ROLE_FOR_STEP = {0: 0, 1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 7: 6}   # step -> index in COMPANIES
MEDICINE = ("Insulin (cold chain, 2-8 C)", 20, 80)


class World:
    """Demo companies + helpers to move a batch along the chain with clean or bad evidence."""

    def __init__(self, con):
        self.con = con
        self.names = [c[0] for c in COMPANIES]
        self.addr = {n: company_address(n) for n in self.names}
        self.med = b32(MEDICINE[0])
        self.counter = 0
        self.ts = 1764000000
        self.records = {}           # batch -> off-chain records of the events stored on-chain
        self.batches = []           # batch ids created from the console

    def setup(self):
        reg = self.con.accounts["Regulator"]
        out = [self.con.transact("setThresholds", [4, 2], reg), self.con.transact("setTempTolerance", [30], reg),
               self.con.transact("addMedicine", [self.med, MEDICINE[1], MEDICINE[2]], reg)]
        for n, etype, country, active, importer in COMPANIES:
            out.append(self.con.transact("registerEntity", [self.addr[n], etype, country, active, FAR_FUTURE,
                                                            importer], reg))
        return out

    def new_batch(self):
        self.counter += 1
        return f"DEMO-{int(time.time()) % 100000}-{self.counter}"

    def mint(self, batch, manufacturer=None, serial=None, expiry=FAR_FUTURE, sender=None):
        man = self.addr[manufacturer or self.names[0]]
        res = self.con.transact("mintBatch", [b32(batch), self.med, man, b32(serial or "SN-" + batch), expiry],
                                sender or self.con.accounts["Gateway"])
        if res["status"] == "ok":
            self.batches.append(batch)
        return res

    def register(self, name, etype, country, importer, sender):
        addr = company_address(name)
        res = self.con.transact("registerEntity", [addr, etype, country, True, FAR_FUTURE, importer], sender)
        if res["status"] == "ok" and name not in self.addr:
            self.names.append(name)
            self.addr[name] = addr
        return res

    def suspend(self, name, sender):
        return self.con.transact("suspendEntity", [self.addr[name]], sender)

    @staticmethod
    def evidence_hash(rec):
        """keccak of the full off-chain record. The contract only stores this hash."""
        return "0x" + keccak(encode(["bytes32", "uint8", "uint8", "address", "uint64", "int16", "bool", "bool", "bool"],
                                    [bytes.fromhex(b32(rec["batch"])[2:]), rec["leg"], rec["step"], rec["actor"],
                                     rec["ts"], int(round(rec["temp_c"] * 10)), rec["qr"], rec["seal"],
                                     rec["dup"]])).hex()

    def event(self, batch, leg, step, actor=None, temp_c=5.0, qr=True, seal=True, dup=False, gps=True, sender=None):
        self.ts += 3600
        company = actor or self.names[ROLE_FOR_STEP[step]]
        rec = {"batch": batch, "leg": leg, "step": step, "actor": self.addr[company], "company": company,
               "ts": self.ts, "temp_c": float(temp_c), "qr": qr, "seal": seal, "dup": dup}
        evidence = self.evidence_hash(rec)
        ev = (b32(batch), leg, step, rec["actor"], self.ts, int(round(temp_c * 10)), qr, seal, dup, gps, evidence)
        res = self.con.transact("recordEvent", [ev], sender or self.con.accounts["Gateway"])
        res["evidence"] = evidence
        res["step_name"] = STEPS[step]
        if res["status"] in ("ok", "flagged"):      # stored on-chain: keep the off-chain record too
            self.records.setdefault(batch, []).append(rec)
        return res

    # ---- interactive helpers (the presenter chooses every input)
    def batch_state(self, batch):
        b = self.con.call("batches", [b32(batch)])
        if not b["exists"]:
            return None
        if not b["started"]:
            b["next_leg"], b["next_step"] = 0, 0
        elif b["lastStep"] == 7:
            b["next_leg"], b["next_step"] = b["lastLeg"] + 1, 0
        else:
            b["next_leg"], b["next_step"] = b["lastLeg"], b["lastStep"] + 1
        return b

    def leg_for(self, batch, step):
        """Leg to send with a chosen step (step 0 after a sale starts a new leg)."""
        b = self.batch_state(batch)
        if b is None or not b["started"]:
            return 0
        return b["lastLeg"] + 1 if step == 0 else b["lastLeg"]

    def tamper_check(self, batch, index, new_temp_c):
        """Edit one stored off-chain record and compare fingerprints with the on-chain historyHead."""
        recs = self.records.get(batch, [])

        def head(hashes):
            h = b"\x00" * 32
            for e in hashes:
                h = keccak(encode(["bytes32", "bytes32"], [h, bytes.fromhex(e[2:])]))
            return "0x" + h.hex()

        honest = head([self.evidence_hash(r) for r in recs])
        edited_recs = [dict(r) for r in recs]
        edited_recs[index]["temp_c"] = float(new_temp_c)
        edited = head([self.evidence_hash(r) for r in edited_recs])
        on_chain = self.con.call("verifyBatch", [b32(batch)])["historyHead"]
        return {"on_chain": on_chain, "honest": honest, "edited": edited,
                "honest_matches": honest == on_chain, "edited_matches": edited == on_chain}

    def advance(self, batch, upto):
        """Clean events for steps 0 .. upto-1 of leg 0."""
        return [self.event(batch, 0, s) for s in range(upto)]


# ------------------------------------------------------ plain-word meaning of results
REASON_HELP = {
    "not a manufacturer": "Only a registered manufacturer can create a batch. This stops unauthorized manufacturing.",
    "duplicate serial": "This serial number is already on the blockchain. This stops relabelling and duplicate batches.",
    "batch exists": "A batch with this id already exists.",
    "unknown medicine": "The medicine is not registered by the regulator.",
    "unknown batch": "No batch with this id was created.",
    "batch expired": "The event is dated after the batch's expiry date. Expired medicine may not be moved, received "
                     "or sold.",
    "must start with manufacturing": "A batch's first event must be Manufacturing.",
    "bad step order": "Steps must follow the lifecycle order. This stops skipped or faked steps.",
    "bad leg order": "A new leg can only start after the previous one ended with a Sale.",
    "actor role not allowed for step": "This type of company may not do this step (for example, only Logistics can "
                                       "ship). This stops diversion to unauthorized parties.",
    "not batch manufacturer": "Only the batch's own manufacturer can record Manufacturing.",
    "cross-border custodian not importer": "Custody may leave the batch's country only through a licensed importer. "
                                           "This stops diversion across the border.",
    "caller does not have the required role (AccessControlUnauthorizedAccount)":
        "This account has no permission for this function (OpenZeppelin AccessControl).",
}
FLAG_HELP = {
    1: "the batch reached the failed-QR threshold (fake QR / counterfeit).",
    2: "the package was opened (tampering or theft).",
    4: "outside the safe range (plus tolerance) as often as the threshold allows (cold-chain abuse).",
    8: "the scanner saw this serial elsewhere (counterfeit copy).",
    16: "the company's licence is not active.",
    32: "too many events without a GPS fix.",
}

# What the presenter does to attempt each fraud (shown as a guide, nothing runs by itself)
FRAUD_GUIDE = [
    ("Unauthorized manufacturer", "Create batch: choose **Riyadh Quality Lab** as the manufacturer.", "Blocked"),
    ("Relabel / duplicate batch", "Create batch: new batch id, but the **same serial** as an earlier batch "
                                  "and a later expiry.", "Blocked"),
    ("Expired medicine", "Create batch with an expiry date in the **past** (accepted: the expiry is stored forever), "
                         "then record its Manufacturing step.", "Blocked at the step"),
    ("Skipping a step","Record a step: choose a step **later** than the expected next step.", "Blocked"),
    ("Wrong company for the step", "Record a step: choose a company whose type does not fit, e.g. **City "
                                   "Pharmacy** for Quality test.", "Blocked"),
    ("Diversion across the border", "At **Distributor receipt**, choose **Lahore Distributor (PK, not importer)**. "
                                    "Then try **Karachi Importer** (licensed): accepted.", "Blocked"),
    ("Fake gateway", "Record a step with **Send as: Outsider**.", "Blocked"),
    ("Outsider registers a company", "Regulator actions: register a company with **Send as: Outsider**.", "Blocked"),
    ("Counterfeit with fake QR", "Untick **QR verified** on 4 steps of the same batch.", "Flagged at the 4th"),
    ("Tampering or theft", "Untick **Seal intact**.", "Flagged"),
    ("Cold-chain abuse", "Set temperature to **15 °C** on two steps (insulin is 2–8 °C).", "Flagged at the 2nd"),
    ("Counterfeit copy", "Tick **Scanner: serial seen before**.", "Flagged"),
    ("Suspended licence", "Regulator actions: suspend **Corner Pharmacy**, then use it at Pharmacy receipt.",
     "Flagged"),
    ("Editing records later", "Tamper test: change a stored temperature and re-check the fingerprint.", "Detected"),
]


# -------------------------------------------------------------------------- scenarios
def _verdict(last):
    return {"ok": "accepted", "flagged": "flagged", "rejected": "blocked"}.get(last["status"], last["status"])


def sc_unauth_manufacturer(w):
    b = w.new_batch()
    r = w.mint(b, manufacturer=w.names[1])
    return [r], _verdict(r)


def sc_relabel(w):
    b1, b2 = w.new_batch(), w.new_batch()
    r1 = w.mint(b1, serial="SN-RELABEL-" + b1)
    r2 = w.mint(b2, serial="SN-RELABEL-" + b1, expiry=FAR_FUTURE + 365 * 86400)
    return [r1, r2], _verdict(r2)


def sc_fake_qr(w):
    b = w.new_batch()
    steps = [w.mint(b)] + [w.event(b, 0, s, qr=False) for s in range(4)]
    return steps, _verdict(steps[-1])


def sc_seal(w):
    b = w.new_batch()
    steps = [w.mint(b)] + w.advance(b, 4) + [w.event(b, 0, 4, seal=False)]
    return steps, _verdict(steps[-1])


def sc_temperature(w):
    b = w.new_batch()
    steps = [w.mint(b)] + w.advance(b, 3) + [w.event(b, 0, 3, temp_c=15), w.event(b, 0, 4, temp_c=16)]
    return steps, _verdict(steps[-1])


def sc_duplicate_scan(w):
    b = w.new_batch()
    steps = [w.mint(b)] + w.advance(b, 6) + [w.event(b, 0, 6, dup=True)]
    return steps, _verdict(steps[-1])


def sc_diversion(w):
    b = w.new_batch()
    steps = [w.mint(b)] + w.advance(b, 5)
    steps.append(w.event(b, 0, 5, actor=w.names[7]))      # PK distributor, not an importer
    steps.append(w.event(b, 0, 5, actor=w.names[8]))      # control: PK licensed importer
    return steps, _verdict(steps[-2])


def sc_skip_step(w):
    b = w.new_batch()
    steps = [w.mint(b), w.event(b, 0, 0), w.event(b, 0, 3)]
    return steps, _verdict(steps[-1])


def sc_wrong_role(w):
    b = w.new_batch()
    steps = [w.mint(b), w.event(b, 0, 0), w.event(b, 0, 1, actor=w.names[6])]   # pharmacy does the lab test
    return steps, _verdict(steps[-1])


def sc_licence(w):
    b = w.new_batch()
    steps = [w.mint(b)] + w.advance(b, 6)
    steps.append(w.con.transact("suspendEntity", [w.addr[w.names[9]]], w.con.accounts["Regulator"]))
    steps.append(w.event(b, 0, 6, actor=w.names[9]))
    return steps, _verdict(steps[-1])


def sc_outsider_register(w):
    r = w.con.transact("registerEntity", [company_address("Fake Pharma"), 1, 1, True, FAR_FUTURE, False],
                       w.con.accounts["Outsider"])
    return [r], _verdict(r)


def sc_fake_gateway(w):
    b = w.new_batch()
    steps = [w.mint(b), w.event(b, 0, 0, sender=w.con.accounts["Outsider"])]
    return steps, _verdict(steps[-1])


def sc_edit_records(w):
    """Record 3 events, then recompute the fingerprint from honest and from edited off-chain data."""
    b = w.new_batch()
    steps = [w.mint(b)] + w.advance(b, 3)
    head = w.con.call("verifyBatch", [b32(b)])["historyHead"]

    def chain(hashes):
        h = b"\x00" * 32
        for e in hashes:
            h = keccak(encode(["bytes32", "bytes32"], [h, bytes.fromhex(e[2:])]))
        return "0x" + h.hex()

    honest = [s["evidence"] for s in steps[1:]]
    edited = list(honest)
    edited[1] = "0x" + keccak(text="quality test record edited later").hex()
    check = {"function": "verifyBatch (read)", "from": "-", "args": [b], "status": "tamper check",
             "time": time.strftime("%H:%M:%S"), "events": [], "flags": 0,
             "reason": "", "on_chain_head": head, "head_from_honest_records": chain(honest),
             "head_from_edited_records": chain(edited)}
    ok = check["head_from_honest_records"] == head and check["head_from_edited_records"] != head
    return steps + [check], ("tamper detected" if ok else "not detected")


SCENARIOS = [
    # key, title, fraud type, how it is attempted, rule that handles it, function
    ("outsider_register", "Outsider registers a fake company", "Unauthorized access",
     "An account without the regulator role calls registerEntity.",
     "onlyRole(REGULATOR_ROLE) — blocked", sc_outsider_register),
    ("fake_gateway", "Fake gateway injects an event", "Unauthorized access",
     "An outsider account calls recordEvent pretending to be the IoT gateway.",
     "onlyRole(GATEWAY_ROLE) — blocked", sc_fake_gateway),
    ("unauth_mfr", "Unauthorized manufacturer", "unauthorized_manufacturer",
     "A quality lab tries to create (mint) a batch.",
     "mintBatch: caller must be a registered manufacturer — blocked", sc_unauth_manufacturer),
    ("relabel", "Relabel with a later expiry", "relabel / duplicate_batch",
     "The same serial number is minted again with an expiry one year later.",
     "mintBatch: each serial can be used once — blocked", sc_relabel),
    ("diversion", "Diversion across the border", "diversion",
     "A distributor in Pakistan without an import licence receives a Saudi batch. "
     "Then a licensed importer receives it (lawful control).",
     "recordEvent: cross-border custodian must be a licensed importer — blocked", sc_diversion),
    ("wrong_role", "Wrong company for the step", "diversion / unauthorized transfer",
     "A pharmacy records the quality-test step.",
     "recordEvent: company type must match the step — blocked", sc_wrong_role),
    ("skip", "Skipping lifecycle steps", "falsified history",
     "After manufacturing, the batch jumps straight to 'Warehouse in'.",
     "recordEvent: steps must follow the lifecycle order — blocked", sc_skip_step),
    ("fake_qr", "Counterfeit with a fake QR code", "fake_qr / counterfeit",
     "QR verification fails at 4 steps in a row.",
     "QR counter reaches the threshold (4) — flagged (flag 1)", sc_fake_qr),
    ("seal", "Tampering or theft (seal broken)", "tampering / theft",
     "The seal is broken during shipment.",
     "Seal check — flagged (flag 2)", sc_seal),
    ("temperature", "Cold-chain abuse", "temperature",
     "Insulin (2-8 °C) is kept at 15-16 °C at two steps.",
     "Temperature outside band ± 3 °C twice — flagged (flag 4)", sc_temperature),
    ("dup_scan", "Copied serial seen by the scanner", "counterfeit / duplicate_batch",
     "The pharmacy scanner reports the serial was already seen elsewhere.",
     "Duplicate-serial check — flagged (flag 8)", sc_duplicate_scan),
    ("licence", "Company with a suspended licence", "unlicensed actor",
     "The regulator suspends a pharmacy, which then receives a batch.",
     "Licence check — flagged (flag 16)", sc_licence),
    ("edit", "Editing records after the fact", "record tampering",
     "Three events are recorded; later someone edits the off-chain quality-test record.",
     "Hash chain (historyHead) no longer matches — detected", sc_edit_records),
]
