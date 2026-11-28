"""Shared look for app.py. Colours live in .streamlit/config.toml (hospital-green theme);
this only keeps sidebar captions readable on the dark-green sidebar."""
import streamlit as st

STYLE = """
<style>
[data-testid="stSidebar"] [data-testid="stCaptionContainer"],
[data-testid="stSidebar"] [data-testid="stCaptionContainer"] p { color: #D8F3DC !important; opacity: 1 !important; }
</style>
"""

# One icon per supply-chain entity, used across the app.
#   ENTITY_ICON: Material Symbols for titles, cards and buttons (rendered by Streamlit markdown)
#   ENTITY_EMOJI: plain emoji for places Material icons cannot render (selectbox options, table cells)
ENTITY_ICON = {"Regulator": ":material/account_balance:", "Manufacturer": ":material/factory:",
               "Quality lab": ":material/science:", "Packaging center": ":material/inventory_2:",
               "Warehouse": ":material/warehouse:", "Logistics": ":material/local_shipping:",
               "Distributor": ":material/conveyor_belt:", "Pharmacy": ":material/local_pharmacy:",
               "Hospital": ":material/local_hospital:", "Patient": ":material/person:"}
ENTITY_EMOJI = {"Manufacturer": "🏭", "Quality lab": "🧪", "Packaging center": "📦", "Warehouse": "🏬",
                "Logistics": "🚚", "Distributor": "🛒", "Pharmacy": "💊", "Hospital": "🏥"}
STEP_EMOJI = {"Manufacturing": "🏭", "Quality test": "🧪", "Packaging": "📦", "Warehouse in": "🏬",
              "Shipment": "🚚", "Distributor receipt": "🛒", "Pharmacy receipt": "💊", "Sale": "🧑‍⚕️"}


def apply():
    st.html(STYLE)
