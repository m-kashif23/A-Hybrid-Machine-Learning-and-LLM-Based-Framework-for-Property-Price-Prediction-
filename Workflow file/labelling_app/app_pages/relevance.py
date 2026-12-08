import pandas as pd
import streamlit as st

import labels_io as io
from relevance_requests import COLUMNS, KEYS, LABEL_FILE, RADIUS_REQUEST, refine_requests, request_distances


sheet = io.read_sheet("relevance_to_label.csv")
if sheet is None:
    st.warning("The notebook has not written the relevance sheet yet. Run the notebook first.", icon=":material/info:")
    st.stop()
sheet["request_id"], sheet["listing_id"] = sheet["request_id"].astype(str), sheet["listing_id"].astype(str)

st.caption("Read the request, then score every listing for how well it suits that request. Judge each listing on "
           "its own; the order is random and the method that proposed it is hidden. Every listing of a request "
           "needs a score before that request counts.")
with st.expander("The scale", icon=":material/help:"):
    st.markdown("\n".join(f"- **{label}**" for label in io.RELEVANCE_SCALE.values()))

database = io.labelling_dir().parent / "prototype" / "property.db"
if not database.is_file():
    st.warning("The study’s location database is needed to apply the request distance limits.")
    st.stop()
sheet = refine_requests(sheet, database)
if sheet.empty:
    st.info("No listings match the more specific requests.")
    st.stop()

labels = io.read_labels(LABEL_FILE, COLUMNS, KEYS)
labels = labels.astype({"request_id": str, "listing_id": str})
saved = labels.dropna(subset=["relevance_0_to_3"]).set_index(KEYS)["relevance_0_to_3"]
requests = sheet.drop_duplicates("request_id").set_index("request_id")["request"]
totals = sheet.groupby("request_id").size()
done = {r: sum((r, l) in saved.index for l in sheet.loc[sheet["request_id"].eq(r), "listing_id"]) for r in requests.index}

# The labels show progress and change on save; store the choice again so the browser's old label cannot reset it.
st.session_state["relevance_request"] = st.session_state.get("relevance_request", requests.index[0])
choice = st.selectbox("Request", list(requests.index), key="relevance_request",
                      format_func=lambda r: f"{r}  ({done[r]} of {totals[r]} judged)")
request = requests[choice]
st.info(request, title=f"Request {choice}", icon=":material/person_search:")

rows = sheet[sheet["request_id"].eq(choice)].copy()
rows["within_radius"] = "Unknown"
radius = RADIUS_REQUEST.search(request)
area_label = "Within requested radius"
if radius is not None:
    limit = float(radius["limit"])
    city, state = radius["city"].strip(), radius["state"].strip()
    area_label = f"Within {limit:g} km"
    distances = request_distances(rows, database, city, state)
    rows.loc[distances.le(limit), "within_radius"] = "Yes"
    rows.loc[distances.gt(limit), "within_radius"] = "No"
    st.caption(f"Area check uses the approximate straight-line distance from each listing’s ZIP centroid "
               f"to the study’s centre for {city}, {state}.")
facilities_file = io.PROJECT_DIR / "DataSet" / "usgs_zip_facilities.csv"
rows["facilities"] = "Lookup unavailable"
if facilities_file.is_file():
    facilities = pd.read_csv(facilities_file, dtype={"zip_code": str})
    facilities["description"] = facilities["category"] + ": " + facilities["name"]
    by_zip = facilities.groupby("zip_code")["description"].agg(" · ".join)
    rows["facilities"] = rows["zip_code"].map(by_zip).fillna("No mapped facilities found")
    st.caption("Up to three mapped public facilities per ZIP code. "
               "[USGS National Structures Dataset](https://cartowfs.nationalmap.gov/arcgis/rest/services/structures/FeatureServer/0), "
               "accessed 4 December 2026.")
rows["relevance"] = [pd.to_numeric(saved.get((choice, l)), errors="coerce") for l in rows["listing_id"]]
view = rows[["listing_id", "city", "state", "zip_code", "within_radius", "asking_price_usd", "bedrooms", "bathrooms",
             "living_area_sqft", "lot_acres", "facilities", "relevance"]].reset_index(drop=True)
edited = st.data_editor(
    view, key=f"relevance_editor_{choice}", hide_index=True, width="stretch",
    disabled=[c for c in view.columns if c != "relevance"],
    alt=f"Listings, area checks, reported facilities, and editable relevance scores for request {choice}",
    column_config={
        "listing_id": st.column_config.TextColumn("Listing"),
        "city": "City", "state": "State", "zip_code": "ZIP code",
        "within_radius": area_label,
        "asking_price_usd": st.column_config.NumberColumn("Asking price", format="dollar"),
        "bedrooms": st.column_config.NumberColumn("Bedrooms", format="%d"),
        "bathrooms": st.column_config.NumberColumn("Bathrooms", format="%g"),
        "living_area_sqft": st.column_config.NumberColumn("Living area (sq ft)", format="localized"),
        "lot_acres": st.column_config.NumberColumn("Lot (acres)", format="%.2f"),
        "facilities": st.column_config.TextColumn(
            "Facilities in ZIP", width="large", help="Examples of public facilities mapped to this ZIP code by USGS.",
        ),
        "relevance": st.column_config.SelectboxColumn("Relevance (0 to 3)", options=[0, 1, 2, 3],
                                                       help="0 does not suit, 1 weak, 2 good, 3 excellent"),
    })

updates = edited[["listing_id", "relevance"]].rename(columns={"relevance": "relevance_0_to_3"}).assign(request_id=choice)
updates["relevance_0_to_3"] = pd.to_numeric(updates["relevance_0_to_3"], errors="coerce").astype("Int64")
if io.merge_labels(LABEL_FILE, COLUMNS, KEYS, updates):
    st.toast("Saved", icon=":material/save:")

left = int(updates["relevance_0_to_3"].isna().sum())
if left:
    st.caption(f"{left} listing(s) of this request still need a score.")
else:
    st.success("Every listing of this request is judged. Pick the next request above.", icon=":material/check_circle:")
