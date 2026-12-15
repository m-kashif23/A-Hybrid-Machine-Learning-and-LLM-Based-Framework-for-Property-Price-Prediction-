"""A Hybrid Machine Learning and LLM-Based Framework for Property Price Prediction and Locality Recommendation.

Run it from this folder with:  streamlit run app.py

The page holds no business logic. Parsing, filtering, ranking and explanation are services in
`services.py`, which takes its ranking rules from `recsys_core.py` (the module the notebook evaluates).
The price model (CatBoost) estimates prices; the language model only reads the request and writes the
explanation. A research prototype for decision support: it gives no legal, mortgage, tax or financial advice.
"""
import datetime
import hashlib
import os
import uuid

import pandas as pd
import streamlit as st

import recsys_core as core
import services

TITLE = ("A Hybrid Machine Learning and LLM-Based Framework for Property Price Prediction and "
         "Locality Recommendation")
st.set_page_config(page_title="Hybrid property framework", page_icon=":material/home_work:", layout="wide")


def configured_key():
    """The key in .streamlit/secrets.toml, else the OPENAI_API_KEY environment variable, else None."""
    try:
        key = st.secrets.get("OPENAI_API_KEY")
    except Exception:                       # no secrets file
        key = None
    return services.usable_key(key) or services.usable_key(os.environ.get("OPENAI_API_KEY"))


@st.cache_resource(show_spinner="Loading the inventory and the price model", max_entries=1)
def load_prototype(key_fingerprint, _key):
    # Keyed on a fingerprint of the key, so a key pasted into secrets.toml is picked up on the next page load.
    return services.Prototype(api_key=_key)


_key = configured_key()
proto = load_prototype(hashlib.sha256(_key.encode()).hexdigest()[:16] if _key else "", _key)
state = st.session_state
state.setdefault("turns", [])
state.setdefault("profile", None)
state.setdefault("session_id", uuid.uuid4().hex)

STATUS_TEXT = {
    "out_of_scope": "I can only help with finding a home to buy in the United States. I cannot help with "
                    "rentals, mortgages, legal or tax questions, or price forecasts.",
    "parser_unavailable": "The language model is not available, so I could not read the request. "
                          "You can enter the requirements by hand in the sidebar.",
}
SLOT_LABELS = {"city": "City", "state": "State", "zip_code": "ZIP code", "budget_min": "Minimum budget (USD)",
               "budget_max": "Maximum budget (USD)", "bed_min": "Minimum bedrooms", "bath_min": "Minimum bathrooms",
               "property_type": "Property type (not applied: the data has no property-type field)",
               "distance_km": "Distance limit (km, approximate ZIP-level)", "purchase_intent": "Purchase intent"}
COMPONENT_SHORT = {"benchmark_fit": "Benchmark fit", "feature_fit": "Feature fit", "locality_fit": "Locality fit",
                   "confidence": "Data confidence", "space_fit": "Space fit"}


def listing_table(frame, with_score=True):
    """Listings with provenance labels, the estimate range and the confidence flag."""
    error_pct = proto.bundle["typical_error_pct"]
    t = frame.copy()
    t["estimate_range"] = [f"${p * (1 - error_pct / 100):,.0f} to ${p * (1 + error_pct / 100):,.0f}"
                           for p in t["sold_status_proxy"].round(-3)]
    flags = core.high_error_flag(t, proto.flag_rule)
    t["note"] = [core.CONFIDENCE_FLAG_TEXT if f else (core.BELOW_ESTIMATE_NOTE if g < 0 else "")
                 for f, g in zip(flags, 100 * (t["price"] / t["sold_status_proxy"] - 1))]
    t["vs_estimate"] = 100 * (t["price"] / t["sold_status_proxy"] - 1)
    columns = ["city", "state", "zip_code", "price", "sold_status_proxy", "estimate_range", "vs_estimate", "note",
               "bed", "bath", "house_size", "approx_zip_distance_km"] + (["score"] if with_score else [])
    if t["approx_zip_distance_km"].isna().all():
        columns.remove("approx_zip_distance_km")
    shown = t[columns].reset_index(drop=True)
    shown.index = shown.index + 1
    return shown, {
        "city": "City", "state": "State", "zip_code": "ZIP code",
        "price": st.column_config.NumberColumn("Listed price (observation date unknown)", format="dollar"),
        "sold_status_proxy": st.column_config.NumberColumn("Model estimate (sold-status proxy, 2021–2022)", format="dollar"),
        "estimate_range": st.column_config.TextColumn(
            "Indicative range (estimate ± typical error)", help=f"An indicative range, not a statistically validated "
            f"prediction interval: the estimate plus and minus the model's overall median absolute percentage error "
            f"({error_pct}%) on ZIP codes it never saw. Half of those held-out estimates missed the sold price by more "
            f"than {error_pct}%, and errors are larger in low-confidence segments."),
        "vs_estimate": st.column_config.NumberColumn("Listed vs estimate", format="%.1f%%"),
        "note": st.column_config.TextColumn("Note", width="large"),
        "bed": "Bedrooms", "bath": "Bathrooms",
        "house_size": st.column_config.NumberColumn("Living area (sq ft)", format="localized"),
        "approx_zip_distance_km": st.column_config.NumberColumn("Approx. distance (ZIP-level, km)", format="%.1f"),
        "score": st.column_config.ProgressColumn("Score", min_value=0.0, max_value=1.0, format="%.2f"),
    }


def show_result(result):
    """Render one answer. Everything shown comes from the services."""
    slots = result["effective_slots"] or result["slots"]
    if slots is not None:
        stated = {SLOT_LABELS[k]: (f"{v:,.0f}" if isinstance(v, (int, float)) and k.startswith("budget") else str(v))
                  for k, v in slots.items()
                  if k in SLOT_LABELS and v is not None and not (k == "purchase_intent" and v == "unspecified")}
        if stated:
            with st.expander("Requirements as understood" + (" (updated from your follow-up)" if result["follow_up"]
                                                              else ""), expanded=result["status"] != "ok"):
                st.table(pd.DataFrame({"Value": stated}))
                if result.get("constraint_flags"):
                    st.caption("How each requirement is used: " + "; ".join(
                        f"{k}: {v}" for k, v in result["constraint_flags"].items()))
    status = result["status"]
    if status == "needs_clarification":
        st.warning(result["message"], icon=":material/help:")
        return
    if status in STATUS_TEXT:
        st.warning(result["message"] if status == "parser_unavailable" and result.get("message") else STATUS_TEXT[status],
                   icon=":material/info:")
        return
    if status in ("conflict", "no_suitable"):
        st.warning(result["message"], icon=":material/report:")
        if result["suggestions"]:
            st.markdown("**You could:**\n" + "\n".join(f"- {s}" for s in result["suggestions"]))
        alt = result.get("alternatives")
        if alt is not None and len(alt):
            st.markdown("**Closest listings in this place (they do not meet every requirement):**")
            table, config = listing_table(alt, with_score=False)
            st.dataframe(table, column_config=config, alt="Closest listings that do not meet every requirement")
        return
    top = result["top"]
    profile = result["profile"]
    st.info(f"Ranking profile: **{profile}**. {core.INTENT_PROFILES[profile]['summary']}"
            + ("" if not result["profile_notes"] else " Added: " + "; ".join(result["profile_notes"]) + "."),
            icon=":material/tune:")
    st.markdown(result["explanation"])
    st.caption(f"Explanation of the first listing, written by: {result['explanation_mode']}. "
               "The model estimate is a sold-status proxy, not a valuation or a current market price.")
    table, config = listing_table(top)
    st.dataframe(table, column_config=config, alt="Recommended listings, best first")
    with st.expander("Why these listings are ranked in this order"):
        weights = core.normalised(proto.profiles[profile]["weights"])
        parts = top[["city", "zip_code", *weights, "score"]].reset_index(drop=True)
        parts.index = parts.index + 1
        st.dataframe(parts, alt="Score components of each recommended listing", column_config={
            "city": "City", "zip_code": "ZIP code",
            **{name: st.column_config.NumberColumn(f"{COMPONENT_SHORT[name]} (×{w:.2f})", format="%.2f")
               for name, w in weights.items()},
            "score": st.column_config.NumberColumn("Score", format="%.2f")})
        st.caption(
            "Each component is scaled to 0-1 across the candidates (min-max) and the score is their weighted sum. "
            "Benchmark fit: listed price against the model estimate (no reward for a low-confidence estimate). "
            "Feature fit: living area, bedrooms beyond the minimum, bathrooms. Locality fit: the ZIP code's median "
            "listed price against the budget, and approximate ZIP-level distance. Data confidence: sold records "
            "behind the ZIP code and listing completeness. Space fit (family profile): living area and lot size. "
            f"At most {proto.max_per_zip} listings per ZIP code enter the top {proto.top_k}.")
    located = top.dropna(subset=["latitude", "longitude"])
    left, right = st.columns(2)
    with left:
        if not located.empty:
            st.map(located, latitude="latitude", longitude="longitude", height=320,
                   alt="Approximate locations of the recommended listings (ZIP centroids)")
            st.caption("Locations are ZIP-code centroids, not street addresses; distances are approximate.")
    with right:
        with st.expander("Evidence behind the explanation"):
            st.json(result["evidence"])
        t = result["timings"]
        st.caption(
            f"{result['candidates']:,} of {proto.inventory_rows:,} listings satisfied the request. "
            f"Parse {t.get('parse_s', 0):.2f} s, filter {t.get('filter_s', 0):.2f} s, "
            f"score and rank {t.get('score_s', 0) + t.get('rank_s', 0):.2f} s, evidence {t.get('evidence_s', 0):.2f} s, "
            f"explanation {t.get('explain_s', 0):.2f} s, total {t.get('total_s', 0):.2f} s.")


def answer(text, manual_slots=None, household_family=None):
    result = proto.respond(text, previous_profile=state.profile, manual_slots=manual_slots,
                           session_id=state.session_id, household_family=household_family)
    if result["status"] in ("ok", "conflict", "no_suitable") and result["slots"] is not None:
        state.profile = result["slots"]
    state.turns.append({"text": text, "result": result})
    return result


# ---------------------------------------------------------------- sidebar
with st.sidebar:
    st.header("About this prototype")
    run = proto.bundle.get("model_run", {})
    built = datetime.date.fromtimestamp((services.artifact_dir() / "bundle.json").stat().st_mtime)
    st.caption(
        f"Inventory: {proto.inventory_rows:,} for-sale listings (observation dates unknown). Price model: "
        f"{run.get('model', 'n/a')} on the {run.get('target_treatment', 'n/a')} target, typical error "
        f"{proto.bundle['typical_error_pct']}%. Artefacts built by the notebook on {built}.")
    sha = run.get("dataset_sha256") or ""
    st.caption(f"Data: USA Real Estate Dataset (realtor.com listings, published on Kaggle) and the US Census "
               f"Bureau ZCTA gazetteer. Listing file SHA-256 {sha[:16]}…; model run {proto.model_run_id}.")
    if proto.llm_ready:
        st.success("Language model configured: requests are parsed and explanations are written by "
                   f"{proto.bundle['llm_model']}. Prices are estimated by the price model, not by the language model.",
                   icon=":material/check_circle:")
    else:
        st.info("No language-model key is configured. Enter the requirements below; explanations use the "
                "fixed template.", icon=":material/key_off:")
    with st.form("manual", border=False):
        st.subheader("Enter requirements by hand")
        city = st.text_input("City", key="m_city")
        state_name = st.text_input("State (full name)", key="m_state")
        zip_code = st.text_input("ZIP code (optional)", key="m_zip", max_chars=5)
        budget_max = st.number_input("Maximum budget (USD)", min_value=0, value=0, step=25_000, key="m_budget")
        bed_min = st.number_input("Minimum bedrooms", min_value=0, value=0, step=1, key="m_bed")
        bath_min = st.number_input("Minimum bathrooms", min_value=0, value=0, step=1, key="m_bath")
        distance_km = st.number_input("Distance limit (km, optional)", min_value=0, value=0, step=5, key="m_distance")
        intent = st.selectbox("Purpose", ["unspecified", "owner_occupier", "investment"], key="m_intent",
                              format_func={"unspecified": "Not stated", "owner_occupier": "To live in",
                                           "investment": "Investment"}.get)
        family = st.checkbox("Buying for a family", key="m_family")
        submitted = st.form_submit_button("Search", icon=":material/search:", width="stretch")
    if st.button("Start a new search", icon=":material/restart_alt:", key="reset", width="stretch"):
        state.turns, state.profile = [], None
        st.rerun()

# ---------------------------------------------------------------- conversation
st.title(TITLE)
st.warning(core.DATA_NOTICE, icon=":material/history:")
st.caption("Describe what you need in plain English, for example: "
           "*a three-bedroom house under $450,000 within 15 km of downtown Houston, Texas, to live in*.")
st.caption("A research prototype for decision support. It gives no legal, mortgage, tax, investment or financial "
           "advice. Each request and answer is stored in a local audit log for research evaluation, so please do "
           "not enter names, contact details or other personal information.")

for turn in state.turns:
    with st.chat_message("user"):
        st.write(turn["text"])
    with st.chat_message("assistant"):
        show_result(turn["result"])

prompt = st.chat_input("Describe the home you want to buy", key="request")
manual, household = None, None
if submitted:
    manual = {slot: None for slot in proto.slots}
    manual.update(city=city.strip() or None, state=state_name.strip() or None, zip_code=zip_code.strip() or None,
                  budget_max=float(budget_max) if budget_max else None, bed_min=int(bed_min) if bed_min else None,
                  bath_min=int(bath_min) if bath_min else None,
                  distance_km=float(distance_km) if distance_km else None, purchase_intent=intent,
                  needs_clarification=False, in_scope=True)
    household = bool(family)
    prompt = "Requirements entered by hand"

if prompt:
    with st.chat_message("user"):
        st.write(prompt)
    with st.chat_message("assistant"):
        with st.spinner("Reading the request, filtering and ranking listings"):
            result = answer(prompt, manual_slots=manual, household_family=household)
        show_result(result)
