import pandas as pd
import streamlit as st

import labels_io as io

st.caption("Labels from people for the parts of the research the notebook cannot measure by itself. "
           "Everything you enter is saved at once to DataSet/human_labels/; run the notebook again afterwards "
           "and it scores whatever has been labelled.")


def count(name, columns, keys, sheet_ids, value_column):
    """(labelled items that are on the current sheet, items on the sheet)."""
    labels = io.read_labels(name, columns, keys)
    labels = labels[labels[value_column].notna()]
    done = (set(zip(*(labels[k].astype(str) for k in keys))) if len(keys) > 1
            else set(labels[keys[0]].astype(str)))
    return len(done & sheet_ids), len(sheet_ids)


relevance = io.read_sheet("relevance_to_label.csv")
claims = io.read_sheet("claims_to_label.csv")
ratings = io.read_sheet("explanations_to_rate.csv")
freeform = io.read_freeform()
queries = io.read_labels("human_queries.csv", io.QUERY_COLUMNS, ["query_id"])

if relevance is None or claims is None or ratings is None:
    st.warning("The notebook has not written the labelling sheets yet. Run House_Price_OSEMN_Workflow.ipynb "
               "first; it writes them to osemn_outputs/labelling/.", icon=":material/info:")

rows = []
if relevance is not None:
    ids = set(zip(relevance["request_id"].astype(str), relevance["listing_id"].astype(str)))
    done, total = count("relevance_labels.csv", ["request_id", "listing_id", "relevance_0_to_3"],
                        ["request_id", "listing_id"], ids, "relevance_0_to_3")
    rows.append(("Listing relevance (0 to 3)", done, total, "Needed for every listing of a request"))
if claims is not None:
    columns = ["claim_id", "author_label", "second_rater_label"]
    ids = set(claims["claim_id"].astype(str))
    done, total = count("claim_labels.csv", columns, ["claim_id"], ids, "author_label")
    rows.append(("Claims: author", done, total, "Every claim"))
    if "second_rater_sample" in claims.columns:
        sample = set(claims.loc[claims["second_rater_sample"].eq(1), "claim_id"].astype(str))
        done, total = count("claim_labels.csv", columns, ["claim_id"], sample, "second_rater_label")
        rows.append(("Claims: second rater", done, total, "A different person, without the author's labels"))
if ratings is not None:
    ids = set(ratings["blind_id"].astype(str))
    rubric = ["clarity_1_to_5", "usefulness_1_to_5", "grounding_1_to_5", "uncertainty_1_to_5"]
    labels = io.read_labels("explanation_ratings.csv", ["blind_id", *rubric], ["blind_id"])
    complete = labels[labels[rubric].notna().all(axis=1)]
    rows.append(("Explanation ratings (1 to 5)", int(complete["blind_id"].astype(str).isin(ids).sum()), len(ids),
                 "Clarity, usefulness, grounding and uncertainty for every explanation"))
if freeform is not None:
    checked = int(freeform["gold_checked_by_researcher"].map(io.is_true).sum()) \
        if "gold_checked_by_researcher" in freeform.columns else 0
    rows.append(("Free-form gold labels checked", checked, len(freeform), "The researcher"))
rows.append(("Your own queries", len(queries), None, "As many as you like; 20 or more is useful"))

table = pd.DataFrame(rows, columns=["Task", "Done", "Total", "Who"])
table["Progress"] = [d / t if t else None for d, t in zip(table["Done"], table["Total"])]
st.dataframe(table, hide_index=True, alt="Progress of each labelling task",
             column_config={"Done": st.column_config.NumberColumn(format="%d"),
                            "Total": st.column_config.NumberColumn(format="%d"),
                            "Progress": st.column_config.ProgressColumn(min_value=0.0, max_value=1.0, format="percent")})

with st.container(border=True):
    st.markdown("**How to work**")
    st.markdown(
        "- Pick a task in the sidebar. Each change is saved as soon as you make it, so you can stop at any time.\n"
        "- Judge each item on its own. The app never shows which ranking method or explanation variant produced "
        "an item, and you should not try to guess it.\n"
        "- The second rater must be a different person from the author, and must not look at the author's labels.\n"
        "- When you have finished a batch, run the notebook from the first cell. Sections 6.5, 6.6, 7.5 and 8.4 "
        "then report the results from your labels; until then they are reported as pending.")
st.caption(f"Sheets read from {io.labelling_dir()}  \nLabels saved to {io.human_label_dir()}")
