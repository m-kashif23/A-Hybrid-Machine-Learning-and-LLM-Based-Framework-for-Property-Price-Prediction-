import pandas as pd
import streamlit as st

import labels_io as io

FILE = "human_queries.csv"

st.caption("Write a request for a home to buy in your own words, the way you would type it to a property site. "
           "Then fill in the correct value of every field the request states, and leave the others empty. Vary "
           "the wording, the places and what is asked; a few requests may omit the place, give conflicting "
           "budgets, or ask for something out of scope (for example a mortgage question).")

queries = io.read_labels(FILE, io.QUERY_COLUMNS, ["query_id"])

with st.form("new_query", clear_on_submit=True, border=True):
    text = st.text_area("Your request", placeholder="e.g. We need a 3 bed house near downtown Denver, CO, max 600k")
    category = st.text_input("Category (any short label)", value="written by a person")
    a, b, c = st.columns(3)
    city = a.text_input("City")
    state = b.text_input("State (full name)")
    zip_code = c.text_input("ZIP code", max_chars=5)
    a, b, c = st.columns(3)
    budget_min = a.number_input("Minimum budget (USD)", value=None, min_value=0.0, step=10_000.0, format="%.0f")
    budget_max = b.number_input("Maximum budget (USD)", value=None, min_value=0.0, step=10_000.0, format="%.0f")
    distance = c.number_input("Distance limit (km; 1 mile = 1.609344 km)", value=None, min_value=0.0, step=0.1,
                              format="%.1f")
    a, b, c, d = st.columns(4)
    bed = a.number_input("Minimum bedrooms", value=None, min_value=0.0, step=1.0, format="%.0f")
    bath = b.number_input("Minimum bathrooms", value=None, min_value=0.0, step=1.0, format="%.0f")
    property_type = c.selectbox("Property type", ["(not stated)"] + io.PROPERTY_TYPES)
    intent = d.selectbox("Purchase intent", io.INTENTS)
    a, b = st.columns(2)
    needs_clarification = a.checkbox("Needs clarification",
                                     help="For a request to buy a home: ticked when there is no city and no ZIP "
                                          "code, or the minimum budget is above the maximum")
    in_scope = b.checkbox("In scope", value=True, help="Unticked when the text is not a request to find a home to buy. "
                                                       "Then leave every other field empty and Needs clarification "
                                                       "unticked.")
    added = st.form_submit_button("Add this request", icon=":material/add:", type="primary")

if added:
    has_place = bool(city.strip() or zip_code.strip())
    conflicting = budget_min is not None and budget_max is not None and budget_min > budget_max
    if not text.strip():
        st.error("Write the request first.", icon=":material/error:")
    elif in_scope and needs_clarification != (not has_place or conflicting):
        st.error("Needs clarification should be ticked exactly when there is no city and no ZIP code, or when the "
                 "minimum budget is above the maximum. The request was not added; enter it again with the box "
                 "set accordingly.", icon=":material/error:")
    elif not in_scope and needs_clarification:
        st.error("An out-of-scope request keeps Needs clarification unticked. The request was not added; enter it "
                 "again with the box unticked.", icon=":material/error:")
    else:
        numbers = pd.to_numeric(queries["query_id"].astype(str).str.lstrip("H"), errors="coerce")
        next_number = int(numbers.max()) + 1 if numbers.notna().any() else 1
        row = {"query_id": f"H{next_number:03d}", "category": category.strip() or "written by a person",
               "text": " ".join(text.split()), "gold_city": city.strip() or None, "gold_state": state.strip() or None,
               "gold_zip_code": zip_code.strip() or None, "gold_budget_min": budget_min, "gold_budget_max": budget_max,
               "gold_bed_min": bed, "gold_bath_min": bath,
               "gold_property_type": None if property_type == "(not stated)" else property_type,
               "gold_distance_km": distance, "gold_purchase_intent": intent,
               "gold_needs_clarification": str(bool(needs_clarification)), "gold_in_scope": str(bool(in_scope))}
        queries = pd.concat([queries, pd.DataFrame([row])], ignore_index=True)
        for column in ("gold_budget_min", "gold_budget_max", "gold_bed_min", "gold_bath_min"):
            queries[column] = pd.to_numeric(queries[column], errors="coerce").astype("Int64")
        io.save_csv(queries[io.QUERY_COLUMNS], io.human_label_dir() / FILE)
        st.toast(f"{row['query_id']} added", icon=":material/save:")

st.subheader(f"Your requests ({len(queries)})", anchor=False)
if queries.empty:
    st.caption("None yet.")
else:
    st.caption("Select rows and press Delete to remove a request. Edits here are saved at once.")
    edited = st.data_editor(
        queries, key="own_queries_editor", hide_index=True, width="stretch", num_rows="delete",
        disabled=["query_id"], alt="Requests written by a person, with their gold values",
        column_config={"text": st.column_config.TextColumn("Request", width="large"),
                       "gold_property_type": st.column_config.SelectboxColumn(options=io.PROPERTY_TYPES),
                       "gold_purchase_intent": st.column_config.SelectboxColumn(options=io.INTENTS, required=True),
                       "gold_needs_clarification": st.column_config.SelectboxColumn(options=["True", "False"]),
                       "gold_in_scope": st.column_config.SelectboxColumn(options=["True", "False"])})
    if not edited.reset_index(drop=True).astype(str).equals(queries.reset_index(drop=True).astype(str)):
        io.save_csv(edited[io.QUERY_COLUMNS], io.human_label_dir() / FILE)
        st.toast("Saved", icon=":material/save:")
