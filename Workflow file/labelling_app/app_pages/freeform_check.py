import pandas as pd
import streamlit as st

import labels_io as io

frame = io.read_freeform()
if frame is None:
    st.warning(f"The free-form query file was not found at {io.freeform_file()}.", icon=":material/info:")
    st.stop()
if "gold_checked_by_researcher" not in frame.columns:
    frame["gold_checked_by_researcher"] = pd.NA
ids = frame["query_id"].astype(str).tolist()
checked = frame.set_index("query_id")["gold_checked_by_researcher"].map(io.is_true)

st.caption("An AI assistant drafted these queries and their correct (gold) values. Read each query, correct any "
           "value you disagree with, then save it as checked. Leave a field empty when the query does not state it. "
           "The first save keeps a copy of the original file in DataSet/human_labels/.")
with st.expander("Rules for the gold values", icon=":material/help:"):
    st.markdown(
        "- **State**: full name (Texas, not TX). Leave it empty when the query does not give it, even if you know it.\n"
        "- **Budgets**: plain US dollars. **Distance**: kilometres, one decimal (1 mile = 1.609344 km).\n"
        "- **Property type**: house, apartment, condo or townhouse; empty for 'home' or 'place'.\n"
        "- **Needs clarification**: for a request to buy a home, ticked when no city and no ZIP code is given, or "
        "the minimum budget is above the maximum.\n"
        "- **In scope**: unticked when the text is not a request to find a home to buy. Then leave every other "
        "field empty and Needs clarification unticked.")


def go_to_next_unchecked():
    current = ids.index(st.session_state["freeform_choice"])
    for query_id in ids[current + 1:] + ids[:current]:
        if not checked.get(query_id, False):
            st.session_state["freeform_choice"] = query_id
            return


if "freeform_choice" not in st.session_state:
    st.session_state["freeform_choice"] = next((q for q in ids if not checked.get(q, False)), ids[0])
else:  # store it again: its label changes on save, and the browser's old label would send the box back to F001
    st.session_state["freeform_choice"] = st.session_state["freeform_choice"]
done = int(checked.sum())
st.progress(done / len(ids), text=f"{done} of {len(ids)} queries checked")
choice = st.selectbox("Query", ids, key="freeform_choice",
                      format_func=lambda q: f"{q}  ({'checked' if checked.get(q, False) else 'not checked'})")
row = frame.loc[frame["query_id"].astype(str).eq(choice)].iloc[0]
st.info(row["text"], title=f"{choice} · {row['category']}", icon=":material/chat:")


def text_or_none(value):
    return None if pd.isna(value) or str(value).strip() == "" else str(value).strip()


def number_or_none(value):
    number = pd.to_numeric(value, errors="coerce")
    return None if pd.isna(number) else float(number)


def number_box(container, label, column, **options):
    """A number box that can be emptied. Streamlit lets a box be cleared only when it starts empty, so it starts
    empty and the saved value is put in through Session State."""
    key = f"freeform_{column}_{choice}"
    if key not in st.session_state:
        st.session_state[key] = number_or_none(row[column])
    return container.number_input(label, value=None, key=key, min_value=0.0, **options)


with st.form(f"freeform_form_{choice}", border=True):
    a, b, c = st.columns(3)
    city = a.text_input("City", value=text_or_none(row["gold_city"]) or "")
    state = b.text_input("State (full name)", value=text_or_none(row["gold_state"]) or "")
    zip_code = c.text_input("ZIP code", value=text_or_none(row["gold_zip_code"]) or "", max_chars=5)
    a, b, c = st.columns(3)
    budget_min = number_box(a, "Minimum budget (USD)", "gold_budget_min", step=10_000.0, format="%.0f")
    budget_max = number_box(b, "Maximum budget (USD)", "gold_budget_max", step=10_000.0, format="%.0f")
    distance = number_box(c, "Distance limit (km)", "gold_distance_km", step=0.1, format="%.1f")
    a, b, c, d = st.columns(4)
    bed = number_box(a, "Minimum bedrooms", "gold_bed_min", step=1.0, format="%.0f")
    bath = number_box(b, "Minimum bathrooms", "gold_bath_min", step=1.0, format="%.0f")
    types = ["(not stated)"] + io.PROPERTY_TYPES
    current_type = text_or_none(row["gold_property_type"])
    property_type = c.selectbox("Property type", types, index=types.index(current_type) if current_type in types else 0)
    current_intent = text_or_none(row["gold_purchase_intent"]) or "unspecified"
    intent = d.selectbox("Purchase intent", io.INTENTS,
                         index=io.INTENTS.index(current_intent) if current_intent in io.INTENTS else 0)
    a, b = st.columns(2)
    needs_clarification = a.checkbox("Needs clarification", value=io.is_true(row["gold_needs_clarification"]))
    in_scope = b.checkbox("In scope", value=io.is_true(row["gold_in_scope"]))
    submitted = st.form_submit_button("Save as checked", icon=":material/check:", type="primary")

if submitted:
    has_place = bool(city.strip() or zip_code.strip())
    conflicting = budget_min is not None and budget_max is not None and budget_min > budget_max
    if in_scope and needs_clarification != (not has_place or conflicting):
        st.error("Needs clarification should be ticked exactly when there is no city and no ZIP code, or when the "
                 "minimum budget is above the maximum. Correct it and save again.", icon=":material/error:")
    elif not in_scope and needs_clarification:
        st.error("An out-of-scope query keeps Needs clarification unticked. Correct it and save again.",
                 icon=":material/error:")
    else:
        index = frame.index[frame["query_id"].astype(str).eq(choice)][0]
        frame.loc[index, ["gold_city", "gold_state", "gold_zip_code"]] = [city.strip() or pd.NA,
                                                                        state.strip() or pd.NA,
                                                                        zip_code.strip() or pd.NA]
        frame.loc[index, ["gold_budget_min", "gold_budget_max", "gold_distance_km", "gold_bed_min", "gold_bath_min"]] = [
            budget_min, budget_max, distance, bed, bath]
        frame.loc[index, "gold_property_type"] = pd.NA if property_type == "(not stated)" else property_type
        frame.loc[index, "gold_purchase_intent"] = intent
        frame.loc[index, "gold_needs_clarification"] = str(bool(needs_clarification))
        frame.loc[index, "gold_in_scope"] = str(bool(in_scope))
        frame.loc[index, "gold_checked_by_researcher"] = "True"
        for column in ("gold_budget_min", "gold_budget_max", "gold_bed_min", "gold_bath_min"):
            frame[column] = pd.to_numeric(frame[column], errors="coerce").astype("Int64")
        io.save_freeform(frame)
        checked[choice] = True
        st.toast(f"{choice} saved as checked", icon=":material/save:")

st.button("Next unchecked query", icon=":material/arrow_forward:", on_click=go_to_next_unchecked)
