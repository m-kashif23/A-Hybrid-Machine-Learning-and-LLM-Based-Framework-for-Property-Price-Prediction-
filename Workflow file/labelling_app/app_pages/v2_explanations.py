import re

import pandas as pd
import streamlit as st

import workbooks as wb

BOOK = wb.RO4_R1_BOOK
CRITERIA = {"clarity_1_5": "Clarity", "usefulness_1_5": "Usefulness", "faithfulness_1_5": "Faithfulness",
            "hallucination_1_5": "Hallucination (5 = none)"}
SCALE = [1, 2, 3, 4, 5]

sheet = wb.read_ratings(BOOK)
if sheet is None:
    st.warning(f"The workbook “{BOOK}” was not found in {wb.finish_dir()}.", icon=":material/info:")
    st.stop()
sheet["item_id"] = sheet["item_id"].astype(str)
ids = sheet["item_id"].tolist()

st.caption(f"This page fills in **{BOOK}** in the Finish the Project folder: your own copy (rater code R1) of the "
           "sheet the report uses for RO4. Each score is saved into the workbook as soon as you pick it. Work on "
           "your own, and do not look at the second rater's file or the LLM judge's scores until both of you "
           "have finished.")
if wb.open_in_excel(BOOK):
    st.warning("The workbook is open in Excel. Close it there first, or your scores cannot be saved.",
               icon=":material/warning:")
with st.expander("How to rate (from the workbook)", icon=":material/help:"):
    wb.show_guide(st, BOOK)

# The rubric anchors, read from the workbook's own table, become each criterion's help text.
anchors = {}
for kind, content in wb.guide_blocks(BOOK):
    if kind == "table" and content[0][0] == "Criterion":
        for cells in content[1:]:
            name = cells[0].split()[0].lower()
            anchors[name] = "  \n".join(f"**{n}**: {text}" for n, text in zip(content[0][1:], cells[1:]))

scores = sheet[list(CRITERIA)].apply(pd.to_numeric, errors="coerce")
entered = scores.notna().sum(axis=1)
complete = int(entered.eq(len(CRITERIA)).sum())
st.progress(complete / len(ids), text=f"{complete} of {len(ids)} explanations complete "
                                      f"({int(entered.sum())} of {len(CRITERIA) * len(ids)} scores)")
count = dict(zip(ids, entered))


def status(item):
    n = count[item]
    return "complete" if n == len(CRITERIA) else "not rated" if n == 0 else f"{n} of {len(CRITERIA)} scores"


def item_of(value):
    """The item a drop-down value names. A label from before the latest save matches no option any more, so the item
    is read from the start of the label."""
    item = str(value).split("  (")[0]
    return item if item in ids else None


def remember_choice():
    st.session_state[ITEM] = item_of(st.session_state["v2_explanation"]) or st.session_state[ITEM]


def go_to_next_unrated():
    current = ids.index(st.session_state[ITEM])
    for item in ids[current + 1:] + ids[:current]:
        if count[item] < len(CRITERIA):
            st.session_state[ITEM] = item
            return


# Each label shows the item's progress, so it changes when a score is saved. A click made before the browser has the
# new labels sends the old one, which matches no option, and the drop-down would fall back to E01. So the page keeps
# the item on screen under a key of its own and hands it to the drop-down on every run.
ITEM = "v2_explanation_item"
if item_of(st.session_state.get(ITEM)) is None:
    st.session_state[ITEM] = next((i for i in ids if count[i] < len(CRITERIA)), ids[0])
st.session_state["v2_explanation"] = st.session_state[ITEM]
choice = st.selectbox("Explanation", ids, key="v2_explanation", format_func=lambda i: f"{i}  ({status(i)})",
                      on_change=remember_choice)
row = sheet.set_index("item_id").loc[choice]

facts = re.split(r"(?<=\.)\s+(?=[A-Z])", str(row["listing_facts"]))
st.info("\n".join(f"- {sentence}" for sentence in facts).replace("$", r"\$"), title="Listing facts",
        icon=":material/home:")
with st.container(border=True):
    st.markdown("**The explanation**")
    st.markdown(str(row["explanation"]).replace("$", r"\$"))


def stored(column):
    value = pd.to_numeric(row[column], errors="coerce")
    return int(value) if pd.notna(value) else None


chosen = {}
with st.container(horizontal=True, vertical_alignment="bottom"):
    for column, label in CRITERIA.items():
        chosen[column] = st.segmented_control(label, SCALE, key=f"v2_{column}_{choice}", default=stored(column),
                                              help=anchors.get(column.split("_")[0]))
old_comment = "" if pd.isna(row["comments"]) else str(row["comments"])
comment = st.text_input("Comment (optional)", value=old_comment, key=f"v2_comment_{choice}",
                        placeholder="For example: mentions good schools, which is not in the facts")
st.button("Next unrated", icon=":material/arrow_forward:", on_click=go_to_next_unrated,
          disabled=complete == len(ids))

update = {column: value for column, value in chosen.items() if value != stored(column)}
if comment.strip() != old_comment.strip():
    update["comments"] = comment.strip() or None
if update:
    try:
        wb.write_ratings(BOOK, "item_id", {choice: update})
    except wb.WorkbookBusy:
        st.error("The score could not be saved because the workbook is open in Excel. Close it there and pick "
                 "the score again.", icon=":material/error:")
    else:
        st.session_state["v2_saved"] = True  # shown after the rerun that refreshes the progress counts
        st.rerun()
if st.session_state.pop("v2_saved", False):
    st.toast("Saved to the workbook", icon=":material/save:")
