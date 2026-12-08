"""The claim-labelling view shared by the author page and the second-rater page."""
import pandas as pd
import streamlit as st

import labels_io as io

FILE, COLUMNS, KEYS = "claim_labels.csv", ["claim_id", "author_label", "second_rater_label"], ["claim_id"]


def show(column):
    """Label claims into `column` ("author_label" or "second_rater_label"). The other rater's labels are never read."""
    sheet = io.read_sheet("claims_to_label.csv")
    evidence = io.evidence_objects()
    if sheet is None or not evidence:
        st.warning("The notebook has not written the claim sheet yet. Run the notebook first.", icon=":material/info:")
        st.stop()
    sheet["claim_id"] = sheet["claim_id"].astype(str)
    if column == "second_rater_label":
        if "second_rater_sample" not in sheet.columns:
            st.warning("This claim sheet has no second-rater sample. Run the notebook again to write one.",
                       icon=":material/info:")
            st.stop()
        sheet = sheet[sheet["second_rater_sample"].eq(1)]

    st.caption("Check each claim against the evidence object on the left: the only facts the explanation was "
               "allowed to use. Label what the sentence says, not whether it is true in the world.")
    with st.expander("The three labels", icon=":material/help:"):
        st.markdown("\n".join(f"- **{label}**: {meaning}" for label, meaning in io.CLAIM_HELP.items()))

    labels = io.read_labels(FILE, COLUMNS, KEYS)[["claim_id", column]].astype({"claim_id": str})
    saved = labels.dropna(subset=[column]).set_index("claim_id")[column]
    examples = sorted(sheet["example"].unique())
    totals = sheet.groupby("example").size()
    done = {e: int(sheet.loc[sheet["example"].eq(e), "claim_id"].isin(saved.index).sum()) for e in examples}
    # The labels show progress, so they change as claims are saved, and the browser identifies the choice by its
    # label. Store the choice again first, or the old label matches nothing and the box falls back to the first one.
    st.session_state[f"{column}_example"] = st.session_state.get(f"{column}_example", examples[0])
    choice = st.selectbox("Recommendation", examples, key=f"{column}_example",
                          format_func=lambda e: f"Recommendation {e + 1}  ({done[e]} of {totals[e]} claims labelled)")

    left, right = st.columns([2, 3], gap="medium")
    with left:
        st.markdown("**Evidence object**")
        with st.container(height=560, border=True):
            st.json(evidence.get(f"example {choice}", {}), expanded=True)
    with right:
        rows = sheet[sheet["example"].eq(choice)].copy()
        rows["label"] = [saved.get(c) for c in rows["claim_id"]]
        view = rows[["claim_id", "claim", "label"]].reset_index(drop=True)
        edited = st.data_editor(
            view, key=f"{column}_editor_{choice}", hide_index=True, width="stretch", height=560,
            disabled=["claim_id", "claim"], alt=f"Claims of recommendation {choice + 1}",
            column_config={
                "claim_id": st.column_config.TextColumn("Claim", width="small"),
                "claim": st.column_config.TextColumn("Sentence", width="large"),
                "label": st.column_config.SelectboxColumn("Label", options=io.CLAIM_LABELS, width="small"),
            })
    updates = edited[["claim_id", "label"]].rename(columns={"label": column})
    updates[column] = updates[column].where(updates[column].isin(io.CLAIM_LABELS))
    if io.merge_labels(FILE, COLUMNS, KEYS, updates):
        st.toast("Saved", icon=":material/save:")
    left_to_do = int(updates[column].isna().sum())
    if left_to_do:
        st.caption(f"{left_to_do} claim(s) of this recommendation still need a label.")
    else:
        st.success("Every claim of this recommendation is labelled. Pick the next recommendation above.",
                   icon=":material/check_circle:")
