"""OpenQuote: instant CNC quotes from STEP/STL. Run: streamlit run app.py

Customers see only the quote form. The cost model comes from a YAML file on the
server (OPENQUOTE_CONFIG, default: the bundled one). Set OPENQUOTE_ADMIN_PASSWORD
to unlock a password-protected sidebar for trying out changes.
"""
import copy
import hashlib
import hmac
import logging
import os

import streamlit as st
import yaml

from openquote import __version__
from openquote.geometry import STL_UNITS, GeometryError, analyze_isolated
from openquote.pricing import ConfigError, load_config, parse_config, quote

log = logging.getLogger("openquote")
MAX_UPLOAD_BYTES = int(os.environ.get("OPENQUOTE_MAX_UPLOAD_MB", "50")) * 1024 * 1024
MAX_CONFIG_BYTES = 100 * 1024

st.set_page_config(page_title="OpenQuote", page_icon="🔩", layout="wide")


def show_config_error(e: ConfigError):
    st.error("The cost model has problems:")
    for prob in e.problems:
        st.write(f"- {prob}")


@st.cache_data(max_entries=32, ttl=3600, show_spinner=False)
def read_geometry(data: bytes, name: str, unit: str):
    """Parse once per (file, unit); changing quantity or finish must not re-parse."""
    return analyze_isolated(data, name, unit)


def admin_unlocked() -> bool:
    pw = os.environ.get("OPENQUOTE_ADMIN_PASSWORD")
    if not pw:
        return False
    if st.session_state.get("admin_ok"):
        return True
    with st.sidebar.expander("Shop admin"):
        typed = st.text_input("Password", type="password", key="admin_pw")
        if typed:
            if hmac.compare_digest(typed.encode(), pw.encode()):
                st.session_state.admin_ok = True
                st.rerun()
            st.error("Wrong password.")
    return False


# ---- cost model -----------------------------------------------------------
try:
    server_cfg = load_config(os.environ.get("OPENQUOTE_CONFIG") or None)
except (ConfigError, OSError) as e:
    st.title("OpenQuote")
    if isinstance(e, ConfigError):
        show_config_error(e)
    else:
        st.error(f"Couldn't read the cost model file: {e}")
    st.stop()

cfg = server_cfg
is_admin = admin_unlocked()
if is_admin:
    with st.sidebar:
        st.header("Shop admin")
        st.caption("Changes here apply to this browser session only. "
                   "Download the config and replace the file on the server to publish them.")
        up = st.file_uploader("Load a config (YAML)", type=["yaml", "yml"])
        if up is not None:
            raw = up.getvalue()
            tag = hashlib.sha256(raw).hexdigest()[:12]
            if len(raw) > MAX_CONFIG_BYTES:
                st.error("Config file is too large.")
            elif st.session_state.get("admin_cfg_tag") != tag:
                try:
                    st.session_state.admin_cfg = parse_config(raw)
                    st.session_state.admin_cfg_tag = tag
                except ConfigError as e:
                    show_config_error(e)
        if st.session_state.get("admin_cfg"):
            cfg = st.session_state.admin_cfg
        tag = st.session_state.get("admin_cfg_tag", "server")
        if st.button("Reset to server config"):
            st.session_state.pop("admin_cfg", None)
            st.session_state.pop("admin_cfg_tag", None)
            st.rerun()
        cfg = copy.deepcopy(cfg)
        s = cfg["shop"]
        s["machine_rate_per_hour"] = st.number_input(
            "Machine rate per hour", min_value=0.01, value=float(s["machine_rate_per_hour"]),
            step=1.0, key=f"rate-{tag}")
        s["setup_cost"] = st.number_input(
            "Setup cost per order", min_value=0.0, value=float(s["setup_cost"]),
            step=5.0, key=f"setup-{tag}")
        s["margin_pct"] = st.number_input(
            "Margin %", min_value=0.0, max_value=1000.0, value=float(s["margin_pct"]),
            step=0.5, key=f"margin-{tag}")
        st.download_button("Download config", yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True),
                           file_name="openquote_config.yaml")

st.sidebar.caption(f"OpenQuote v{__version__}")
cur = cfg["shop"]["currency"]
st.title("OpenQuote")
st.caption("Upload a part, get a price and lead time.")

left, right = st.columns([1, 1.2])
with left:
    f = st.file_uploader("Part file", type=["step", "stp", "stl"])
    stl_unit = "mm"
    if f is not None and f.name.lower().endswith(".stl"):
        stl_unit = st.selectbox("STL units", list(STL_UNITS), help="STL files don't say what unit they use. "
                                "STEP files do, so this only applies to STL.")
    material = st.selectbox("Material", list(cfg["materials"]))
    finish = st.selectbox("Finish", list(cfg["finishes"]))
    qty = st.number_input("Quantity", min_value=1, max_value=100000, value=1, step=1)
    rush = st.toggle("Rush order")

with right:
    if not f:
        st.info("Upload a .step, .stp or .stl file to get a quote.")
        st.stop()
    data = f.getvalue()
    if len(data) > MAX_UPLOAD_BYTES:
        st.error(f"That file is larger than {MAX_UPLOAD_BYTES // 2**20} MB. "
                 "Please contact the shop for a manual quote.")
        st.stop()
    try:
        with st.spinner("Reading geometry..."):
            geo = read_geometry(data, f.name, stl_unit)
    except GeometryError as e:
        st.error(f"Couldn't read this file: {e}")
        st.stop()
    except Exception:
        log.exception("unexpected failure analyzing %s", f.name)
        st.error("Something went wrong reading this file. Please try again or contact the shop.")
        st.stop()

    q = quote(geo, material, int(qty), finish, cfg, rush)

    if q.needs_manual_review:
        st.warning("This part needs a manual quote.")
        for r in q.review_reasons:
            st.write(f"- {r}")
        contact = cfg["shop"].get("contact", "").strip()
        if contact:
            st.write(f"Please contact **{contact}** and attach your file.")
        shown = st.expander("Rough reference estimate (not a quote)")
    else:
        shown = st.container()

    with shown:
        c1, c2, c3 = st.columns(3)
        c1.metric("Unit price", f"{cur}{q.unit_price:,.2f}")
        c2.metric("Total", f"{cur}{q.total_price:,.2f}")
        c3.metric("Lead time", f"{q.lead_days} days")
        if cfg["ui"]["show_breakdown"]:
            st.subheader("Where the price comes from")
            st.bar_chart(q.breakdown, horizontal=True)
            st.table({"Item": list(q.breakdown),
                      f"Per part ({cur})": [f"{v:,.2f}" for v in q.breakdown.values()]})

    for n in q.notes:
        st.info(n)

    with st.expander("Geometry read from your file"):
        st.write({
            "Part size (mm)": " x ".join(f"{d:.1f}" for d in geo.bbox_mm),
            "Stock size (mm)": " x ".join(f"{d:.1f}" for d in q.stock_mm),
            "Volume (cm3)": round(geo.volume_mm3 / 1000, 2),
            "Surface area (cm2)": round(geo.surface_area_mm2 / 100, 1),
            "Holes found": geo.hole_count,
            "Setups (estimated)": geo.setups,
            "Machine time per part (min)": q.machine_minutes_per_part,
            "Source": geo.source,
        })
    st.caption("Estimates only. Final price is confirmed by the shop after review.")
