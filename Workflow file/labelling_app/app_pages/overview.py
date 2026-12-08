import pandas as pd
import streamlit as st

import labels_io as io
import workbooks as wb
from relevance_requests import COLUMNS as RELEVANCE_COLUMNS
from relevance_requests import KEYS as RELEVANCE_KEYS
from relevance_requests import LABEL_FILE as RELEVANCE_FILE
from relevance_requests import refine_requests

st.caption("Labels from people for the parts of the research the notebook cannot measure by itself. Every change "
           "is saved as you make it. Only the tasks ticked under “Used by the report” feed notebook v2.")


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
    database = io.labelling_dir().parent / "prototype" / "property.db"
    if database.is_file():
        refined = refine_requests(relevance, database)
        ids = set(zip(refined["request_id"].astype(str), refined["listing_id"].astype(str)))
        done, total = count(RELEVANCE_FILE, RELEVANCE_COLUMNS, RELEVANCE_KEYS, ids, "relevance_0_to_3")
        rows.append(("Listing relevance (0 to 3)", done, total, "Every listing matching a more specific request"))
    else:
        st.warning("Listing relevance needs the study’s location database to show progress.")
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

relevance_book = wb.read_ratings(wb.RO3_BOOK)
if relevance_book is not None:
    rated = int(pd.to_numeric(relevance_book["human_relevance_0_3"], errors="coerce").notna().sum())
    rows.append(("Rate listings (RO3)", rated, len(relevance_book), "You, in the RO3 workbook"))
explanation_book = wb.read_ratings(wb.RO4_R1_BOOK)
if explanation_book is not None:
    criteria = ["clarity_1_5", "usefulness_1_5", "faithfulness_1_5", "hallucination_1_5"]
    complete = int(explanation_book[criteria].apply(pd.to_numeric, errors="coerce").notna().all(axis=1).sum())
    rows.append(("Rate explanations (RO4, your copy)", complete, len(explanation_book), "You (R1), in your RO4 workbook"))
second_round = wb.read_ratings(wb.RO4_ROUND2_BOOK)
if second_round is not None:
    criteria = ["clarity_1_5", "usefulness_1_5", "faithfulness_1_5", "hallucination_1_5"]
    complete = int(second_round[criteria].apply(pd.to_numeric, errors="coerce").notna().all(axis=1).sum())
    rows.append(("Re-rate explanations (RO4, second round)", complete, len(second_round),
                 "You (R1) again, with the full evidence, in workbook 05"))

table = pd.DataFrame(rows, columns=["Task", "Done", "Total", "Who"])
table["Progress"] = [d / t if t else None for d, t in zip(table["Done"], table["Total"])]
REPORT_TASKS = {"Free-form gold labels checked", "Your own queries", "Rate listings (RO3)",
                "Rate explanations (RO4, your copy)", "Re-rate explanations (RO4, second round)"}
table.insert(1, "Used by the report", table["Task"].isin(REPORT_TASKS))
table = table.sort_values("Used by the report", ascending=False, kind="stable")
st.dataframe(table, hide_index=True, alt="Progress of each labelling task, and whether the report uses it",
             column_config={"Used by the report": st.column_config.CheckboxColumn(
                                help="Ticked when notebook v2, which produces the report's numbers, reads this task"),
                            "Done": st.column_config.NumberColumn(format="%d"),
                            "Total": st.column_config.NumberColumn(format="%d"),
                            "Progress": st.column_config.ProgressColumn(min_value=0.0, max_value=1.0, format="percent")})
st.caption("The second rater's RO4 ratings are done in Excel, in “03 RO4 Explanation ratings - second rater "
           "(R2).xlsx”, by another person. They are not shown here.")

with st.container(border=True):
    st.markdown("**How to work**")
    st.markdown(
        "- Pick a task in the sidebar. Each change is saved as soon as you make it, so you can stop at any time.\n"
        "- Judge each item on its own. The app never shows which ranking method or explanation variant produced "
        "an item, and you should not try to guess it.\n"
        "- The second rater must be a different person from the author, and must not look at the author's labels.\n"
        "- The RO3 and RO4 pages write into the workbooks in the Finish the Project folder; close them in Excel "
        "while you rate here. When they are complete, run convert_ratings.py (Part 7 of the guide).")
st.caption(f"Sheets read from {io.labelling_dir()}  \nLabels saved to {io.human_label_dir()}  \n"
           f"Rating workbooks in {wb.finish_dir()}")
