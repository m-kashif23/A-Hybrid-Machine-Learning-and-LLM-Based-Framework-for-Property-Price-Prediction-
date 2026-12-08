import pandas as pd
import streamlit as st

import workbooks as wb

BOOK = wb.RO3_BOOK
SHOWN = ["item_code", "city", "zip_code", "listed_price_usd", "bedrooms", "bathrooms", "living_area_sqft", "lot_acres",
         "approx_zip_distance_km", "human_relevance_0_3", "notes"]

sheet = wb.read_ratings(BOOK)
if sheet is None:
    st.warning(f"The workbook “{BOOK}” was not found in {wb.finish_dir()}.", icon=":material/info:")
    st.stop()

st.caption(f"This page fills in **{BOOK}** in the Finish the Project folder: the sheet the report uses for RO3. "
           "Each score is saved into the workbook as soon as you pick it, so you can stop at any time. "
           "Judge as the buyer would; do not try to recreate a formula.")
if wb.open_in_excel(BOOK):
    st.warning("The workbook is open in Excel. Close it there first, or your scores cannot be saved.",
               icon=":material/warning:")
with st.expander("How to rate (from the workbook)", icon=":material/help:"):
    wb.show_guide(st, BOOK)

sheet["buyer"] = sheet["item_code"].str.split("-").str[0]
scores = pd.to_numeric(sheet["human_relevance_0_3"], errors="coerce")
requests = sheet.drop_duplicates("buyer").set_index("buyer")["request"]
done = scores.notna().groupby(sheet["buyer"]).sum()
totals = sheet.groupby("buyer").size()
rated = int(scores.notna().sum())
st.progress(rated / len(sheet), text=f"{rated} of {len(sheet)} listings rated")


def buyer_of(value):
    """The buyer a drop-down value names. A label from before the latest save matches no option any more, so the
    buyer is read from the start of the label."""
    buyer = str(value).split("  (")[0]
    return buyer if buyer in requests.index else None


def remember_choice():
    st.session_state[BUYER] = buyer_of(st.session_state["v2_relevance_buyer"]) or st.session_state[BUYER]


def go_to_next_buyer():
    buyers = list(requests.index)
    current = buyers.index(st.session_state[BUYER])
    for buyer in buyers[current + 1:] + buyers[:current]:
        if done[buyer] < totals[buyer]:
            st.session_state[BUYER] = buyer
            return


# Each label shows the buyer's progress, so it changes when a score is saved. A click made before the browser has the
# new labels sends the old one, which matches no option, and the drop-down would fall back to B01. So the page keeps
# the buyer on screen under a key of its own and hands it to the drop-down on every run.
BUYER = "v2_relevance_buyer_shown"
if buyer_of(st.session_state.get(BUYER)) is None:
    st.session_state[BUYER] = next((b for b in requests.index if done[b] < totals[b]), requests.index[0])
st.session_state["v2_relevance_buyer"] = st.session_state[BUYER]
choice = st.selectbox("Buyer", list(requests.index), key="v2_relevance_buyer",
                      format_func=lambda b: f"{b}  ({done[b]} of {totals[b]} rated)", on_change=remember_choice)
st.info(requests[choice].replace("$", r"\$"), title=f"Buyer {choice}", icon=":material/person_search:")

view = sheet.loc[sheet["buyer"].eq(choice), SHOWN].reset_index(drop=True)
view["human_relevance_0_3"] = pd.to_numeric(view["human_relevance_0_3"], errors="coerce").astype("Int64")
view["notes"] = view["notes"].astype("string").fillna("")
edited = st.data_editor(
    view, key=f"v2_relevance_editor_{choice}", hide_index=True, width="stretch",
    disabled=[c for c in view.columns if c not in ("human_relevance_0_3", "notes")],
    alt=f"The listings for buyer {choice}, with an editable score from 0 to 3 and notes",
    column_config={
        "item_code": st.column_config.TextColumn("Listing"),
        "city": "City", "zip_code": "ZIP code",
        "listed_price_usd": st.column_config.TextColumn("Listed price"),
        "bedrooms": st.column_config.NumberColumn("Bedrooms", format="%d"),
        "bathrooms": st.column_config.NumberColumn("Bathrooms", format="%d"),
        "living_area_sqft": st.column_config.NumberColumn("Living area (sq ft)", format="localized"),
        "lot_acres": st.column_config.NumberColumn("Lot (acres)", format="%.2f"),
        "approx_zip_distance_km": st.column_config.NumberColumn(
            "Distance (km)", format="%.1f",
            help="Approximate straight-line distance from the listing's ZIP centre to the city in the request"),
        "human_relevance_0_3": st.column_config.SelectboxColumn(
            "Your score (0 to 3)", options=[0, 1, 2, 3],
            help="0 breaks a must-have · 1 acceptable but weak · 2 good match · 3 excellent match"),
        "notes": st.column_config.TextColumn("Notes", width="medium"),
    })

updates = {}
for before, after in zip(view.itertuples(index=False), edited.itertuples(index=False)):
    score = None if pd.isna(after.human_relevance_0_3) else int(after.human_relevance_0_3)
    old_score = None if pd.isna(before.human_relevance_0_3) else int(before.human_relevance_0_3)
    note = "" if pd.isna(after.notes) else str(after.notes).strip()
    if score != old_score or note != before.notes:
        updates[after.item_code] = {"human_relevance_0_3": score, "notes": note or None}
if updates:
    try:
        wb.write_ratings(BOOK, "item_code", updates)
    except wb.WorkbookBusy:
        st.error("The score could not be saved because the workbook is open in Excel. Close it there and pick "
                 "the score again.", icon=":material/error:")
    else:
        st.session_state["v2_saved"] = True  # shown after the rerun that refreshes the progress counts
        st.rerun()
if st.session_state.pop("v2_saved", False):
    st.toast("Saved to the workbook", icon=":material/save:")

left = int(view["human_relevance_0_3"].isna().sum())
if left:
    st.caption(f"{left} listing(s) for this buyer still need a score.")
else:
    st.success("Every listing for this buyer is rated.", icon=":material/check_circle:")
st.button("Next buyer with listings left", icon=":material/arrow_forward:", on_click=go_to_next_buyer,
          disabled=rated == len(sheet))
