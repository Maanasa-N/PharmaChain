"""
PharmaChain contract console: an interactive, Remix-style screen for the demo.

The presenter chooses every input and sends it; the smart contract decides:
  accepted  -> stored on-chain
  flagged   -> stored on-chain with a RuleViolation (evidence kept)
  blocked   -> refused, nothing is stored

Views
  Supply chain demo   create batches, record steps, regulator actions, tamper test
  Contract functions  call any contract function with your own inputs (like Remix)
  Transaction log     every transaction sent from this screen

Run (from the repo root; uses `npx hardhat node` if it is running, otherwise an in-memory chain):
    streamlit run dapp/console.py
"""
import datetime as dt

import pandas as pd
import streamlit as st

from console_lib import (COMPANIES, FLAG_HELP, FLAGS, FRAUD_GUIDE, MEDICINE, REASON_HELP, ROLE_FOR_STEP, STEPS,
                         Console, World, b32, flag_names)

st.set_page_config(page_title="PharmaChain console", page_icon=":material/terminal:", layout="wide")
import style  # noqa: E402
style.apply()

ETYPES = {1: "Manufacturer", 2: "Quality lab", 3: "Packaging center", 4: "Warehouse", 5: "Logistics",
          6: "Distributor", 7: "Pharmacy", 8: "Hospital"}
COUNTRIES = {1: "KSA", 2: "PK"}
RESULT_WORD = {"ok": "accepted", "flagged": "flagged", "rejected": "blocked"}

# ------------------------------------------------------------------ session state
ss = st.session_state
ss.setdefault("log", [])            # every transaction sent from this screen
ss.setdefault("attempts", {})       # batch -> list of attempts (accepted, flagged and blocked)
ss.setdefault("last", None)         # (where, result) of the last action, shown under its form

if "con" not in ss:
    try:
        ss.con = Console()
    except ConnectionError as e:
        st.error(str(e), title="Blockchain not running", icon=":material/link_off:")
        st.stop()
con: Console = ss.con


def who(addr):
    for role, a in con.accounts.items():
        if a.lower() == str(addr).lower():
            return role
    if "world" in ss:
        for n, a in ss.world.addr.items():
            if a.lower() == str(addr).lower():
                return n
    return str(addr)[:10] + "…"


WALLET_HELP = ("The blockchain wallet that signs and sends this transaction (msg.sender). This is NOT the company. "
               "Companies do not send transactions themselves: the Gateway wallet (the scanners / IoT system) sends "
               "the record for them, and the Regulator wallet does admin work. The contract checks BOTH: the wallet "
               "must have the right role, and the company must be allowed for the step.")


def send_as(default, key):
    return con.accounts[st.segmented_control("Wallet that signs the transaction (msg.sender)", list(con.accounts),
                                             default=default, required=True, key=key, help=WALLET_HELP)]


def show_result(r, ok_text="Accepted and stored on the blockchain", sent=None):
    """The contract's answer, with what it means in plain words."""
    if sent:
        st.caption("**You sent:** " + " · ".join(f"{k}: **{v}**" for k, v in sent.items()))
    if r["status"] == "rejected":
        st.error(f"**{r['reason']}**  \n{REASON_HELP.get(r['reason'], '')}",
                 title="Blocked by the smart contract: nothing was stored", icon=":material/block:")
    elif r["status"] == "flagged":
        st.warning("  \n".join(f"**{FLAGS[b]}**: {FLAG_HELP[b]}" for b in FLAGS if r["flags"] & b),
                   title="Stored on-chain, but flagged (RuleViolation)", icon=":material/flag:")
    else:
        st.success(f"Block {r.get('block')} · gas {r.get('gas'):,}", title=ok_text, icon=":material/check_circle:")
    with st.expander("Transaction details"):
        st.json({"function": r["function"], "sent by": f"{who(r['from'])} ({r['from']})", "result": r["status"],
                 "reason": r.get("reason"), "tx hash": r.get("tx"), "block": r.get("block"),
                 "gas used": r.get("gas"), "events emitted": r.get("events")}, expanded=1)


def remember(where, r, batch=None, sent=None, **extra):
    ss.log.append(r)
    ss.last = (where, r, sent)
    if batch:
        ss.attempts.setdefault(batch, []).append(
            {"time": r["time"], "action": extra.get("action", r["function"]), "company": extra.get("company", ""),
             "sent by": who(r["from"]), "result": RESULT_WORD.get(r["status"], r["status"]),
             "reason / flags": r.get("reason") or ", ".join(flag_names(r.get("flags", 0)))})


def last_result(where):
    if ss.last and ss.last[0] == where:
        show_result(ss.last[1], sent=ss.last[2] if len(ss.last) > 2 else None)


# ------------------------------------------------------------------------- sidebar
def deploy_world():
    with st.spinner("Deploying and registering demo companies …"):
        d = con.deploy()
        ss.world = World(con)
        setup = ss.world.setup()
        ss.log, ss.attempts, ss.last = [], {}, None
        ss.pop("sel_batch", None)
        ss.log.append({"function": "constructor (deploy)", "from": con.accounts["Regulator"], "args": [],
                       "status": "ok", "reason": "", "tx": d["tx"], "block": d["block"], "gas": d["gas"],
                       "events": [], "flags": 0, "time": dt.datetime.now().strftime("%H:%M:%S")})
        ss.log.extend(setup)
    st.rerun()


with st.sidebar:
    st.header("Environment")
    st.caption(f"{con.network} · block {con.w3.eth.block_number}")
    with st.expander("Accounts and their roles", expanded=True):
        for role, a in con.accounts.items():
            st.markdown(f"**{role}**")
            st.code(a, language=None)
        st.caption("Regulator: register or suspend companies, rule settings.  \nGateway: create batches, record "
                   "steps.  \nOutsider: no role, every write is refused.")
    st.header("Contract")
    if con.pc is None:
        st.info("Not deployed yet.")
    else:
        st.code(con.pc.address, language=None)
        st.caption(f"Rules: flag after {con.call('qrThreshold', [])['value0']} failed QR scans · after "
                   f"{con.call('tempThreshold', [])['value0']} temperature excursions · tolerance "
                   f"{con.call('tempToleranceX10', [])['value0'] / 10:g} °C")
        if st.button("Redeploy (fresh contract)", width="stretch", icon=":material/restart_alt:", key="redeploy"):
            deploy_world()

if con.pc is None:                             # first visit: deploy by itself (a few seconds), no click needed
    st.title("PharmaChain contract console")
    st.info("Deploying a fresh PharmaChain contract, setting the tuned rules (QR 4, temperature 2, "
            "tolerance 3 °C), adding one cold-chain medicine and registering 10 demo companies. "
            "Use **Redeploy (fresh contract)** in the sidebar to start over.",
            title="Setting up", icon=":material/rocket_launch:")
    deploy_world()
world: World = ss.world

st.title("PharmaChain contract console")
view = st.segmented_control("View", ["Supply chain demo", "Contract functions", "Transaction log"],
                            default="Supply chain demo", required=True, label_visibility="collapsed", key="view")

# =============================================================== supply chain demo
if view == "Supply chain demo":
    with st.expander("Fraud situations you can try (guide)", icon=":material/lightbulb:"):
        st.dataframe(pd.DataFrame(FRAUD_GUIDE, columns=["fraud", "what you do", "expected answer"]),
                     hide_index=True)
        st.caption(f"Medicine: **{MEDICINE[0]}**. Companies: "
                   + "; ".join(f"{n} ({ETYPES[t]})" for n, t, *_ in COMPANIES) + ".")

    left, right = st.columns([3, 2], gap="large")

    # ------------------------------------------------------------- actions (left)
    with left:
        action = st.segmented_control("Action", ["Create batch", "Record a step", "Regulator actions",
                                                 "Tamper test"], default="Create batch", required=True,
                                      key="action")

        if action == "Create batch":
            st.caption("Only a **registered manufacturer** may create a batch, and each serial number can be used "
                       "**once**.")
            with st.form("mint"):          # inputs stay on screen after sending
                c1, c2 = st.columns(2)
                bid = c1.text_input("Batch id", "BATCH-001", help="Any text. Reusing an existing id is refused.")
                serial = c2.text_input("Serial number", "SN-001",
                                       help="Any text. A serial already on the blockchain is refused (relabel).")
                man = st.selectbox("Manufacturer (company that makes the batch)", world.names)
                expiry = st.date_input("Expiry date", dt.date(2028, 12, 31), min_value=dt.date(2000, 1, 1),
                                       max_value=dt.date(2099, 12, 31))
                sender = send_as("Gateway", "mint_as")
                if st.form_submit_button("Create batch on blockchain", type="primary", icon=":material/add_box:"):
                    exp_ts = int(dt.datetime.combine(expiry, dt.time()).timestamp())
                    r = world.mint(bid.strip(), manufacturer=man, serial=serial.strip(), expiry=exp_ts,
                                   sender=sender)
                    remember("mint", r, bid.strip() if r["status"] == "ok" else None, action="Create batch",
                             company=man, sent={"batch": bid.strip(), "serial": serial.strip(), "manufacturer": man,
                                                "expiry": expiry, "wallet": who(sender)})
                    if r["status"] == "ok":
                        ss.sel_batch = bid.strip()
            last_result("mint")
            if ss.last and ss.last[0] == "mint" and len(ss.last) > 2 and ss.last[1]["status"] == "ok" and \
                    ss.last[2]["expiry"] < dt.date.today():
                st.info("This expiry date is already in the past. Creating the batch is allowed (the expiry is just "
                        "stored and can never be changed), but the contract refuses **every step dated after the "
                        "expiry**. Try **Record a step** on this batch: it is blocked with *batch expired*.",
                        icon=":material/info:")

        elif action == "Record a step":
            if not world.batches:
                st.info("Create a batch first.")
            else:
                batch = ss.get("sel_batch") or world.batches[-1]
                b = world.batch_state(batch)
                exp_step = b["next_step"]
                st.info(f"Batch **{batch}** · expected next: **{STEPS[exp_step]}** (leg {b['next_leg']}) · "
                        f"normally done by a **{ETYPES[COMPANIES[ROLE_FOR_STEP[exp_step]][1]]}**, e.g. "
                        f"*{COMPANIES[ROLE_FOR_STEP[exp_step]][0]}* (choose it under **Company**). The record is "
                        f"sent by the **Gateway** wallet.", icon=":material/local_shipping:")
                with st.form("step", clear_on_submit=True):
                    c1, c2 = st.columns(2)
                    step = c1.selectbox("Step", range(len(STEPS)), index=exp_step,
                                        format_func=lambda k: f"{k}. {STEPS[k]}", key=f"step_{batch}_{exp_step}")
                    company = c2.selectbox("Company doing this step (the actor in the record)", world.names,
                                           index=world.names.index(COMPANIES[ROLE_FOR_STEP[exp_step]][0]),
                                           key=f"co_{batch}_{exp_step}")
                    temp = c1.number_input("Temperature (°C)", -20.0, 60.0, 5.0, 0.5,
                                           help="Insulin must stay at 2-8 °C (tolerance ±3 °C)")
                    with c2:
                        qr = st.checkbox("QR code verified", True)
                        seal = st.checkbox("Seal intact", True)
                        dup = st.checkbox("Scanner: serial seen before", False)
                        gps = st.checkbox("GPS position present", True)
                    sender = send_as("Gateway", "step_as")
                    if st.form_submit_button("Send step to blockchain", type="primary", icon=":material/send:"):
                        r = world.event(batch, world.leg_for(batch, step), step, actor=company, temp_c=temp,
                                        qr=qr, seal=seal, dup=dup, gps=gps, sender=sender)
                        remember("step", r, batch, action=STEPS[step], company=company,
                                 sent={"step": STEPS[step], "company": company, "temp": f"{temp:g} °C",
                                       "QR ok": qr, "seal intact": seal, "serial seen before": dup,
                                       "wallet": who(sender)})
                        st.rerun()       # refresh "expected next" and the status panel
                last_result("step")

        elif action == "Regulator actions":
            st.subheader("Register a company")
            with st.form("register", clear_on_submit=True):
                name = st.text_input("Company name", "New Pharmacy (KSA)")
                c1, c2 = st.columns(2)
                etype = c1.selectbox("Type", list(ETYPES), format_func=ETYPES.get, index=6)
                country = c2.selectbox("Country", list(COUNTRIES), format_func=COUNTRIES.get)
                importer = st.checkbox("Licensed importer (may receive goods from another country)")
                sender = send_as("Regulator", "reg_as")
                if st.form_submit_button("Register on blockchain", type="primary", icon=":material/domain_add:"):
                    remember("register", world.register(name.strip(), etype, country, importer, sender),
                             sent={"company": name.strip(), "type": ETYPES[etype], "country": COUNTRIES[country],
                                   "importer": importer, "wallet": who(sender)})
            last_result("register")

            st.subheader("Suspend a licence")
            with st.form("suspend", clear_on_submit=True):
                co = st.selectbox("Company", world.names, index=world.names.index(COMPANIES[9][0]))
                sender = send_as("Regulator", "sus_as")
                if st.form_submit_button("Suspend on blockchain", icon=":material/gpp_bad:"):
                    remember("suspend", world.suspend(co, sender), sent={"company": co, "wallet": who(sender)})
            last_result("suspend")

        else:  # Tamper test
            st.caption("The contract stores only a **hash** of each record and chains them into one fingerprint "
                       "(historyHead). Edit a stored off-chain record and check whether the fingerprint still "
                       "matches.")
            batch = ss.get("sel_batch") or (world.batches[-1] if world.batches else None)
            recs = world.records.get(batch, []) if batch else []
            if not recs:
                st.info("Record at least one step for the selected batch first.")
            else:
                st.dataframe(pd.DataFrame([{"#": i, "step": STEPS[r["step"]], "company": r["company"],
                                            "temperature °C": r["temp_c"], "QR": r["qr"], "seal": r["seal"]}
                                           for i, r in enumerate(recs)]), hide_index=True)
                with st.form("tamper_form"):
                    c1, c2 = st.columns(2)
                    idx = c1.selectbox("Record to edit", range(len(recs)),
                                       format_func=lambda i: f"#{i} {STEPS[recs[i]['step']]}")
                    new_t = c2.number_input("Change temperature to (°C)", -20.0, 60.0, 4.0, 0.5)
                    if st.form_submit_button("Edit the record and re-check", type="primary",
                                             icon=":material/fact_check:"):
                        ss.tamper_result = (batch, world.tamper_check(batch, idx, new_t), recs[idx]["temp_c"], new_t)
                if ss.get("tamper_result") and ss.tamper_result[0] == batch:
                    _, t, old, new = ss.tamper_result
                    if not t["edited_matches"] and old != new:
                        st.success(f"Temperature changed {old:g} → {new:g} °C, so the fingerprint no longer "
                                   "matches the one on the blockchain.", title="Tampering detected",
                                   icon=":material/verified:")
                    elif old == new:
                        st.info("The value was not changed, so the fingerprint still matches.")
                    with st.expander("Fingerprints"):
                        st.markdown("**On the blockchain (historyHead)**")
                        st.code(t["on_chain"], language=None)
                        st.markdown(f"**From the honest records** ({'matches' if t['honest_matches'] else 'differs'})")
                        st.code(t["honest"], language=None)
                        st.markdown(f"**From the edited records** ({'matches' if t['edited_matches'] else 'differs'})")
                        st.code(t["edited"], language=None)

    # ------------------------------------------------------------- batch status (right)
    with right:
        st.subheader("Batch on the blockchain")
        if not world.batches:
            st.info("No batches yet.")
        else:
            opts = world.batches[::-1]
            sel = st.selectbox("Batch", opts, key="sel_batch")
            b = world.batch_state(sel)
            qk, tk = con.call("qrThreshold", [])["value0"], con.call("tempThreshold", [])["value0"]
            with st.container(horizontal=True):
                st.metric("Events stored", b["eventCount"], border=True)
                st.metric("Violations", b["violationCount"], border=True)
                st.metric("Failed QR", f"{b['qrFailCount']} / {qk}", border=True)
                st.metric("Temp. excursions", f"{b['tempExcCount']} / {tk}", border=True)
            st.caption(f"Expected next step: **{STEPS[b['next_step']]}** (leg {b['next_leg']}) · manufacturer "
                       f"{who(b['manufacturer'])} · expiry {dt.datetime.fromtimestamp(b['expiry']).date()}")
            att = ss.attempts.get(sel, [])
            if att:
                st.markdown("**Everything you tried on this batch**")
                st.dataframe(pd.DataFrame(att[::-1]), hide_index=True)
            with st.expander("On-chain fingerprint (historyHead)"):
                st.code(b["historyHead"], language=None)

# ============================================================== contract functions
elif view == "Contract functions":
    st.caption("Like Remix: choose a function, type the inputs and press **transact** (write) or **call** (read).")
    with st.expander("Input help: demo companies, ids and numbers"):
        st.markdown("**bytes32 fields** (batch id, medicine id, serial, evidence hash): type any text, it is "
                    "hashed to bytes32. A `0x…` 64-hex value is used as it is. The batch ids you created above "
                    f"work directly (for example `{world.batches[-1] if world.batches else 'BATCH-001'}`).  \n"
                    f"Demo medicine id: `{MEDICINE[0]}`.  \n"
                    f"**Steps:** {', '.join(f'{i} = {s}' for i, s in enumerate(STEPS))}.  \n"
                    "**Temperature** is in tenths of a degree (5.0 °C = 50).")
        st.dataframe(pd.DataFrame([{"company": n, "address": world.addr[n]} for n in world.names]), hide_index=True)

    ADDRESS_CHOICES = list(world.names) + list(con.accounts) + ["Custom address…"]

    def address_input(label, key):
        pick = st.selectbox(label, ADDRESS_CHOICES, key=key)
        if pick == "Custom address…":
            return st.text_input(f"{label} (0x…)", key=key + "_custom").strip()
        return world.addr.get(pick) or con.accounts[pick]

    def value_input(p, key):
        """One input widget per ABI parameter (like Remix's argument boxes)."""
        name, typ = p["name"] or "value", p["type"]
        label = f"{name} ({typ})"
        if typ == "tuple":
            st.markdown(f"**{name}** (struct)")
            with st.container(border=True):
                return tuple(value_input(c, f"{key}_{c['name']}") for c in p["components"])
        if typ == "address":
            return address_input(label, key)
        if typ == "bool":
            return st.checkbox(label, value=name in {"qrVerified", "sealIntact", "gpsPresent", "licenceActive"},
                               key=key)
        if typ == "bytes32":
            return b32(st.text_input(label, value=MEDICINE[0] if "medicine" in name.lower() else "", key=key))
        if name == "etype":
            return st.selectbox(label, list(ETYPES), format_func=lambda k: f"{k} = {ETYPES[k]}", key=key)
        if name == "country":
            return st.selectbox(label, list(COUNTRIES), format_func=lambda k: f"{k} = {COUNTRIES[k]}", key=key)
        if name == "step":
            return st.selectbox(label, range(len(STEPS)), format_func=lambda k: f"{k} = {STEPS[k]}", key=key)
        if typ.startswith(("uint", "int")):
            defaults = {"licenceExpiry": 4102444800, "expiry": 4102444800, "timestamp": 1764000000,
                        "tempX10": 50, "minTempX10": 20, "maxTempX10": 80}
            return int(st.number_input(label, value=defaults.get(name, 0), step=1, key=key))
        return st.text_input(label, key=key)

    write_col, read_col = st.columns(2, gap="large")
    with write_col, st.container(border=True):
        st.subheader(":orange[:material/edit:] Write (transact)")
        fns = {f["name"]: f for f in con.functions("write")}
        fname = st.selectbox("Function", sorted(fns), index=sorted(fns).index("registerEntity"), key="wfn")
        needs = ("Regulator" if fname in {"registerEntity", "suspendEntity", "addMedicine", "setTempTolerance",
                                          "setThresholds", "setGpsThreshold"}
                 else "Gateway" if fname in {"mintBatch", "recordEvent"} else "Regulator (admin)")
        sender = send_as("Regulator", "fn_as")
        st.caption(f"Allowed caller: **{needs}**" + ("" if needs.startswith(who(sender))
                                                      else " → expect it to be blocked"))
        args = [value_input(p, f"w_{fname}_{p['name']}") for p in fns[fname]["inputs"]]
        if st.button("transact", type="primary", icon=":material/send:", key="do_transact"):
            remember(f"fn_{fname}", con.transact(fname, args, sender))
        last_result(f"fn_{fname}")

    with read_col, st.container(border=True):
        st.subheader(":blue[:material/visibility:] Read (call)")
        rfns = {f["name"]: f for f in con.functions("read")}
        rname = st.selectbox("Function", sorted(rfns), index=sorted(rfns).index("verifyBatch"), key="rfn")
        rargs = [value_input(p, f"r_{rname}_{p['name']}") for p in rfns[rname]["inputs"]]
        if st.button("call", icon=":material/search:", key="do_call"):
            try:
                st.json(con.call(rname, rargs))
            except Exception as e:  # bad input, e.g. empty address
                st.error(str(e)[:300], title="Call failed")

# ================================================================= transaction log
else:
    st.caption("Every transaction sent from this screen, newest first (like the Remix terminal).")
    rows = [{"time": r.get("time", ""), "from": who(r["from"]), "function": r["function"],
             "result": RESULT_WORD.get(r["status"], r["status"]),
             "reason / flags": r.get("reason") or ", ".join(flag_names(r.get("flags", 0))),
             "block": r.get("block"), "gas": r.get("gas"), "tx": r.get("tx", "")} for r in reversed(ss.log)]
    st.dataframe(pd.DataFrame(rows), hide_index=True)
