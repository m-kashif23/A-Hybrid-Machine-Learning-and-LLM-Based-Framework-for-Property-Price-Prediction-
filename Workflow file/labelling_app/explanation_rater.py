"""One RO4 rating page: rate 50 explanations on four criteria from 1 to 5, saving each score into a workbook.

Used by the first-round page (your copy, listing facts) and the second-round page (the same explanations again,
with the full evidence object, new order and new codes). `prefix` keeps each page's widget state apart.
"""
import re

import pandas as pd
import streamlit as st

import workbooks as wb

CRITERIA = {"clarity_1_5": "Clarity", "usefulness_1_5": "Usefulness", "faithfulness_1_5": "Faithfulness",
            "hallucination_1_5": "Hallucination (5 = none)"}
SCALE = [1, 2, 3, 4, 5]


def first_round_facts(text):
    """The first sheet's listing facts, one sentence per bullet."""
    return "\n".join(f"- {sentence}" for sentence in re.split(r"(?<=\.)\s+(?=[A-Z])", text))


def evidence_lines(text):
    """The second sheet's evidence, one labelled line per bullet ('REQUEST: ...' -> '**Request:** ...')."""
    lines = []
    for line in text.splitlines():
        label, sep, rest = line.partition(": ")
        label = label.capitalize().replace("(shap)", "(SHAP)")
        lines.append(f"- **{label}:** {rest}" if sep and label[0].isupper() and line.split(":")[0].isupper()
                     else f"- {line}")
    return "\n".join(lines)


def rating_page(book, key_column, facts_column, facts_title, show_facts, prefix, caption, placeholder):
    sheet = wb.read_ratings(book)
    if sheet is None:
        st.warning(f"The workbook “{book}” was not found in {wb.finish_dir()}.", icon=":material/info:")
        st.stop()
    sheet[key_column] = sheet[key_column].astype(str)
    ids = sheet[key_column].tolist()

    st.caption(caption)
    if wb.open_in_excel(book):
        st.warning("The workbook is open in Excel. Close it there first, or your scores cannot be saved.",
                   icon=":material/warning:")
    with st.expander("How to rate (from the workbook)", icon=":material/help:"):
        wb.show_guide(st, book)

    # The rubric anchors, read from the workbook's own table, become each criterion's help text.
    anchors = {}
    for kind, content in wb.guide_blocks(book):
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
    item_key, box_key, saved_key = f"{prefix}_explanation_item", f"{prefix}_explanation", f"{prefix}_saved"

    def status(item):
        n = count[item]
        return "complete" if n == len(CRITERIA) else "not rated" if n == 0 else f"{n} of {len(CRITERIA)} scores"

    def item_of(value):
        """The item a drop-down value names. A label from before the latest save matches no option any more, so the
        item is read from the start of the label."""
        item = str(value).split("  (")[0]
        return item if item in ids else None

    def remember_choice():
        st.session_state[item_key] = item_of(st.session_state[box_key]) or st.session_state[item_key]

    def go_to_next_unrated():
        current = ids.index(st.session_state[item_key])
        for item in ids[current + 1:] + ids[:current]:
            if count[item] < len(CRITERIA):
                st.session_state[item_key] = item
                return

    # Each label shows the item's progress, so it changes when a score is saved. A click made before the browser has
    # the new labels sends the old one, which matches no option, and the drop-down would fall back to the first item.
    # So the page keeps the item on screen under a key of its own and hands it to the drop-down on every run.
    if item_of(st.session_state.get(item_key)) is None:
        st.session_state[item_key] = next((i for i in ids if count[i] < len(CRITERIA)), ids[0])
    st.session_state[box_key] = st.session_state[item_key]
    choice = st.selectbox("Explanation", ids, key=box_key, format_func=lambda i: f"{i}  ({status(i)})",
                          on_change=remember_choice)
    row = sheet.set_index(key_column).loc[choice]

    st.info(show_facts(str(row[facts_column])).replace("$", r"\$"), title=facts_title, icon=":material/home:")
    with st.container(border=True):
        st.markdown("**The explanation**")
        st.markdown(str(row["explanation"]).replace("$", r"\$"))

    def stored(column):
        value = pd.to_numeric(row[column], errors="coerce")
        return int(value) if pd.notna(value) else None

    chosen = {}
    with st.container(horizontal=True, vertical_alignment="bottom"):
        for column, label in CRITERIA.items():
            chosen[column] = st.segmented_control(label, SCALE, key=f"{prefix}_{column}_{choice}",
                                                  default=stored(column), help=anchors.get(column.split("_")[0]))
    old_comment = "" if pd.isna(row["comments"]) else str(row["comments"])
    comment = st.text_input("Comment (optional)", value=old_comment, key=f"{prefix}_comment_{choice}",
                            placeholder=placeholder)
    st.button("Next unrated", icon=":material/arrow_forward:", on_click=go_to_next_unrated,
              disabled=complete == len(ids))

    update = {column: value for column, value in chosen.items() if value != stored(column)}
    if comment.strip() != old_comment.strip():
        update["comments"] = comment.strip() or None
    if update:
        try:
            wb.write_ratings(book, key_column, {choice: update})
        except wb.WorkbookBusy:
            st.error("The score could not be saved because the workbook is open in Excel. Close it there and pick "
                     "the score again.", icon=":material/error:")
        else:
            st.session_state[saved_key] = True  # shown after the rerun that refreshes the progress counts
            st.rerun()
    if st.session_state.pop(saved_key, False):
        st.toast("Saved to the workbook", icon=":material/save:")
