"""
PharmaChain DApp - Streamlit front end for the PharmaChain smart contract.

Run (from the repo root; uses `npx hardhat node` if it is running, otherwise an in-memory chain):
    streamlit run dapp/app.py
"""
import datetime as dt
import threading

import pandas as pd
import streamlit as st

from backend import COUNTRIES, ETYPES, FLAGS, STEPS, DApp

st.set_page_config(page_title="PharmaChain DApp", page_icon="💊", layout="wide")
import style  # noqa: E402
from style import ENTITY_EMOJI, ENTITY_ICON, STEP_EMOJI  # noqa: E402
style.apply()


# ------------------------------------------------------------------ connection
@st.cache_resource
def get_dapp():
    return DApp()


try:
    dapp = get_dapp()
except Exception as err:                       # node not running
    st.error(f"Cannot reach the blockchain: {err}")
    st.code('npx hardhat node', language="powershell")
    st.stop()

# re-check the contract each run (the node may have been restarted)
if dapp.pc is not None and not dapp.w3.eth.get_code(dapp.pc.address):
    dapp.pc = None

# ------------------------------------------------------------------ sidebar
st.sidebar.title(":material/medication: PharmaChain")
st.sidebar.caption("Medicine traceability on Ethereum (TRACE-X)")
PAGES = [":material/home: Home", ":material/account_balance: Regulator", ":material/local_shipping: Supply chain",
         ":material/verified: Verify a batch"]
page = st.sidebar.radio("Go to", PAGES)
st.sidebar.divider()
st.sidebar.write(f"**Network:** {dapp.network}")
st.sidebar.write(f"**Block:** {dapp.w3.eth.block_number}")
if dapp.is_ready():
    st.sidebar.success(f"Contract: `{dapp.pc.address[:10]}…`")
else:
    st.sidebar.warning("Contract not deployed")

@st.cache_resource
def setup_lock():                              # one lock for all visitors: only one setup runs at a time
    return threading.Lock()


def set_up_network(fresh=False):
    """Deploy PharmaChain and register the TRACE-X companies and medicines (about a minute).
    Runs by itself when no contract exists, so visitors never have to click anything."""
    st.title("Setting up the network")
    st.write("Deploying **PharmaChain** and registering the TRACE-X companies (1,020) and medicines (238). "
             "This takes about a minute and happens only once; everyone after you uses the same network.")
    lock = setup_lock()
    if lock.acquire(blocking=False):
        try:
            if fresh or not dapp.is_ready():   # another visitor may have just finished it
                bar = st.progress(0.0, text="Registering companies and medicines …")
                dapp.setup_network(progress=lambda f: bar.progress(f, text=f"Registering … {int(f * 100)} %"))
                bar.progress(1.0, text="Done")
        finally:
            lock.release()
    else:
        with st.spinner("Another visitor is setting up the network. It will be ready in a moment …"):
            with lock:
                pass
    st.rerun()


if not dapp.is_ready() or setup_lock().locked():   # no contract yet, or a setup is still running
    set_up_network()
if st.sidebar.button("Reset network", icon=":material/restart_alt:",
                     help="Deploy a fresh contract (removes all batches, for every visitor)"):
    set_up_network(fresh=True)


def company_label(c):
    tag = " · importer" if c["importer"] else ""
    lic = "" if c["licence_active"] else " · ⛔ licence inactive"
    return f'{ENTITY_EMOJI.get(ETYPES[c["etype"]], "")} {c["name"]} ({ETYPES[c["etype"]]}, {COUNTRIES[c["country"]].split()[0]}{tag}{lic})'


def show_result(status, reason, warnings=None, ok_text="Recorded on the blockchain"):
    if status != "ok":
        st.error(f"Rejected by the smart contract: **{reason}**", icon=":material/block:")
    elif warnings:
        st.warning(f"Recorded, but flagged: **{', '.join(warnings)}**", icon=":material/flag:")
    else:
        st.success(ok_text, icon=":material/check_circle:")


# ------------------------------------------------------------------ pages
if page == PAGES[0]:
    st.title(":material/medication: PharmaChain DApp")
    st.write("Every movement of a medicine batch is written to a blockchain. The **smart contract** checks each "
             "movement against the rules. It **rejects** actions that should never happen and **flags** "
             "suspicious evidence.")
    st.subheader("Who is on the chain")
    roles = ["Manufacturer", "Quality lab", "Warehouse", "Logistics", "Distributor", "Pharmacy", "Patient"]
    journey = st.container(horizontal=True, gap="small")
    for role in roles:
        with journey.container(border=True, width=150):
            st.markdown(f"## :green[{ENTITY_ICON[role]}]", text_alignment="center")
            st.markdown(f"**{role}**", text_alignment="center")
    c1, c2, c3 = st.columns(3)
    for col, (icon, head, text) in zip((c1, c2, c3), [
            (ENTITY_ICON["Regulator"], "Regulator", "SFDA / DRAP register companies, set the rule limits and see all flagged batches."),
            (":material/local_shipping:", "Supply chain", "Manufacturers create batches. Each company records its step (QR scan, seal, temperature)."),
            (":material/verified:", "Verify", "A pharmacy or patient enters a batch ID and sees its full history and any warnings.")]):
        with col.container(border=True, height="stretch"):
            st.markdown(f"#### :green[{icon}] {head}")
            st.write(text)
    st.divider()
    s = dapp.settings()
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Companies", len(dapp.companies()))
    m2.metric("Batches", len(dapp.batch_names()))
    m3.metric("QR threshold", s["qr_threshold"])
    m4.metric("Temp. tolerance", f'{s["temp_tolerance_c"]} °C')
    st.subheader("Rules in the contract")
    st.table(pd.DataFrame([
        ["Only a registered manufacturer can create a batch", "Reject", "unauthorized manufacturer"],
        ["A serial number can be used only once; expiry is fixed", "Reject", "duplicate batch, relabel"],
        ["Steps must follow the order; each step needs the right role", "Reject", "unauthorized transfer"],
        ["Another country's company must be a licensed importer", "Reject", "diversion"],
        ["No event after the batch's expiry date", "Reject", "selling expired medicine"],
        ["Seal broken / duplicate serial scanned", "Flag", "tampering, theft, counterfeit"],
        [f'QR fails ≥ {s["qr_threshold"]} times in a batch', "Flag", "fake QR, counterfeit"],
        [f'Temperature > {s["temp_tolerance_c"]} °C outside range ≥ {s["temp_threshold"]} times', "Flag",
         "temperature abuse"],
        ["Company licence not active", "Alert to regulator (batch not marked failed)", "regulatory"],
    ], columns=["Rule", "Action", "Fraud it stops"]))

elif page == PAGES[1]:
    st.title(f"{ENTITY_ICON['Regulator']} Regulator (SFDA / DRAP)")
    tab1, tab2, tab3 = st.tabs([":material/flag: Flagged batches", ":material/domain: Companies", ":material/tune: Rule settings"])

    with tab1:
        df = dapp.flagged_batches()
        if df.empty:
            st.info("No warnings yet.")
        else:
            summary = df.groupby("batch").agg(warnings=("warnings", lambda s: ", ".join(sorted(set(
                w for x in s for w in x.split(", "))))), flagged_steps=("step", "size")).reset_index()
            st.metric("Flagged batches", len(summary))
            st.dataframe(summary, width="stretch", hide_index=True)
            with st.expander("Every warning"):
                st.dataframe(df, width="stretch", hide_index=True)

    with tab2:
        st.subheader("Register a company")
        with st.form("register"):
            name = st.text_input("Company ID", "NEW_PHARMACY_01")
            c1, c2 = st.columns(2)
            etype = c1.selectbox("Type", list(ETYPES), format_func=ETYPES.get, index=6)
            country = c2.selectbox("Country", list(COUNTRIES), format_func=COUNTRIES.get)
            importer = st.checkbox("Licensed importer (may receive goods from another country)")
            if st.form_submit_button("Register", type="primary"):
                show_result(*dapp.register_company(name.strip(), etype, country, True, importer),
                            ok_text=f"{name} registered")
        st.subheader("Suspend a licence")
        names = [c["name"] for c in dapp.companies()]
        who = st.selectbox("Company", names, key="suspend")
        if st.button("Suspend licence"):
            show_result(*dapp.suspend_company(who), ok_text=f"{who} suspended")
        st.subheader("Registered companies")
        cdf = pd.DataFrame(dapp.companies())
        cdf["type"] = cdf.etype.map(lambda t: f"{ENTITY_EMOJI.get(ETYPES[t], '')} {ETYPES[t]}")
        cdf["country"] = cdf.country.map(COUNTRIES)
        st.dataframe(cdf[["name", "type", "country", "importer", "licence_active", "address"]],
                     width="stretch", hide_index=True)

    with tab3:
        s = dapp.settings()
        st.write("These limits were tuned on the TRACE-X **train** split. Changing them affects new events only.")
        with st.form("rules"):
            qr = st.number_input("Flag a batch after this many failed QR scans", 1, 20, s["qr_threshold"])
            tk = st.number_input("Flag a batch after this many temperature excursions", 1, 20, s["temp_threshold"])
            tol = st.number_input("Allowed temperature excursion (°C)", 0.0, 10.0, float(s["temp_tolerance_c"]), 0.5)
            if st.form_submit_button("Save on blockchain", type="primary"):
                ok, reason = dapp.set_rules(qr, tk, tol)
                show_result("ok" if ok else "reverted", reason, ok_text="Rules updated")

elif page == PAGES[2]:
    st.title(":material/local_shipping: Supply chain")
    tab1, tab2, tab3 = st.tabs([":material/factory: Create a batch", ":material/inventory_2: Record a step", ":material/dataset: Load a TRACE-X batch"])

    with tab1:
        st.write("Only a **registered manufacturer** can create a batch. Each serial number can be used **once**.")
        with st.form("mint"):
            c1, c2 = st.columns(2)
            bname = c1.text_input("Batch ID", "DEMO_BATCH_01")
            serial = c2.text_input("Serial number", "SN-DEMO-01")
            mans = dapp.companies([1])
            man = st.selectbox("Manufacturer", [c["name"] for c in mans],
                               format_func=lambda n: company_label(dapp.company(n)))
            meds = {m["medicine_id"]: m for m in dapp.state["medicines"]}
            med = st.selectbox("Medicine", list(meds), format_func=lambda m: (
                f'{m} (store {meds[m]["min_x10"] / 10:g}–{meds[m]["max_x10"] / 10:g} °C)'))
            expiry = st.date_input("Expiry date", dt.date.today() + dt.timedelta(days=730))
            if st.form_submit_button("Create batch", type="primary"):
                show_result(*dapp.create_batch(bname.strip(), med, man, serial.strip(), expiry),
                            ok_text=f"Batch {bname} created")

    with tab2:
        batches = dapp.batch_names()
        if not batches:
            st.info("Create a batch first, or load one from TRACE-X.")
        else:
            bname = st.selectbox("Batch", batches[::-1])
            if "last_step" in st.session_state:          # result of the step just recorded
                show_result(**st.session_state.pop("last_step"))
            info = dapp.batch_info(bname)
            nxt = info["next"]
            med = next(m for m in dapp.state["medicines"] if m["medicine_id"] == info["medicine"])
            st.info(f'Next step: **leg {nxt["leg"]} · {nxt["step_name"]}** · '
                    f'safe temperature {med["min_x10"] / 10:g}–{med["max_x10"] / 10:g} °C · '
                    f'failed QR so far: {info["qr_fails"]} · excursions so far: {info["temp_excursions"]}')
            only_valid = st.toggle("Show only companies allowed for this step", value=True,
                                   help="Switch off to try an unauthorized company and watch the contract reject it")
            pool = dapp.companies(nxt["roles"], nxt["country"]) if only_valid else dapp.companies()
            with st.form("step", clear_on_submit=True):
                actor = st.selectbox("Company performing this step", [c["name"] for c in pool],
                                     format_func=lambda n: company_label(dapp.company(n)))
                c1, c2 = st.columns(2)
                temp = c1.number_input("Temperature (°C)", -20.0, 60.0,
                                       float((med["min_x10"] + med["max_x10"]) / 20), 0.5)
                qr = c2.checkbox("QR code verified", True)
                seal = c2.checkbox("Seal intact", True)
                dup = c2.checkbox("Scanner: serial seen before", False)
                if st.form_submit_button("Record step on blockchain", type="primary"):
                    status, reason, warnings = dapp.record_step(bname, actor, temp, qr, seal, dup)
                    # keep the message, then rerun so the "Next step" banner refreshes
                    st.session_state["last_step"] = {"status": status, "reason": reason, "warnings": warnings,
                                                     "ok_text": f'{nxt["step_name"]} recorded'}
                    st.rerun()

    with tab3:
        st.write("Replay a real batch from the TRACE-X test set: it is created, then all its recorded events are "
                 "sent to the contract.")
        ds = dapp.dataset_batches()
        loaded = set(dapp.batch_names())
        ds = ds[~ds.batch_id.isin(loaded)]
        ftype = st.selectbox("Fraud type (ground truth, for the demo)", sorted(ds.fraud_type.unique()))
        bid = st.selectbox("Batch", ds[ds.fraud_type == ftype].batch_id)
        if st.button("Load and replay", type="primary"):
            with st.spinner("Sending transactions …"):
                status, reason, ok, total = dapp.load_dataset_batch(bid)
            show_result(status, reason, ok_text=f"{bid}: {ok}/{total} events recorded. Open 'Verify a batch' to see it.")

elif page == PAGES[3]:
    st.title(":material/verified: Verify a batch")
    st.write("For pharmacies and patients: check where a batch has been and whether anything went wrong.")
    batches = dapp.batch_names()
    if not batches:
        st.info("No batches on the blockchain yet.")
        st.stop()
    bname = st.selectbox("Batch ID", batches[::-1])
    info = dapp.batch_info(bname)
    if info["events"] == 0:
        st.info(f"**{bname}** is registered, but no steps have been recorded yet.")
    elif info["violations"] == 0:
        st.success(f"**{bname}** has a clean record ({info['events']} steps).", icon=":material/check_circle:")
    else:
        st.error(f"**{bname}** has **{info['violations']}** flagged step(s). Do not dispense without checking.", icon=":material/warning:")
    c1, c2 = st.columns(2)
    c1.markdown(f":material/medication: **Medicine:** {info['medicine']}  \n{ENTITY_ICON['Manufacturer']} **Manufacturer:** {info['manufacturer']}")
    c2.markdown(f":material/public: **Country:** {info['country']}  \n:material/event: **Expiry (fixed at creation):** {info['expiry']}")
    hist = dapp.history(bname)
    st.subheader("History")
    if hist.empty:
        st.info("No steps recorded yet.")
    else:
        if "step" in hist.columns:
            hist["step"] = hist["step"].map(lambda x: f"{STEP_EMOJI.get(x, '')} {x}")
        st.dataframe(hist, width="stretch", hide_index=True)
    with st.expander("Tamper evidence", icon=":material/lock:"):
        st.write("Each step adds `keccak256(previous head, evidence hash)` to this value. If anyone edits the "
                 "off-chain records, recomputing the chain no longer gives this head.")
        st.code(info["history_head"])
