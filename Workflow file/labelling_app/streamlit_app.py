"""Labelling app for the human-label items of the house price and recommendation project.

Run it from this folder with:  streamlit run streamlit_app.py --server.port 8502

Every label shown here is entered by a person. The app reads the blinded sheets that the notebook
writes to ../osemn_outputs/labelling/ and saves the labels to DataSet/human_labels/, where the
notebook picks them up on its next run. It never shows which method or variant produced an item.
"""
import streamlit as st

st.set_page_config(page_title="Labelling", page_icon=":material/fact_check:", layout="wide")

older_study = [
    st.Page("app_pages/relevance.py", title="Listing relevance", icon=":material/format_list_numbered:",
            help="Older study: score how well each listing suits a request, 0 to 3. Not used by the report."),
    st.Page("app_pages/claims_author.py", title="Claims: author", icon=":material/rule:",
            help="Older study: label each claim against its evidence object. Not used by the report."),
    st.Page("app_pages/claims_second.py", title="Claims: second rater", icon=":material/group:",
            help="Older study: the claims task for a second person. Not used by the report."),
    st.Page("app_pages/ratings.py", title="Explanation ratings", icon=":material/star_rate:",
            help="Older study: rate the older explanations 1 to 5. Not used by the report."),
]
page = st.navigation(
    {
        "": [
            st.Page("app_pages/overview.py", title="Start here", icon=":material/home:", default=True,
                    help="What to label, how far each task has got, and where the labels are saved."),
        ],
        "For the report (notebook v2)": [
            st.Page("app_pages/freeform_check.py", title="Check free-form labels (RO2)", icon=":material/spellcheck:",
                    help="Read the 96 assistant-drafted queries, correct any gold value, and mark each as checked."),
            st.Page("app_pages/own_queries.py", title="Write your own queries (RO2)", icon=":material/edit_note:",
                    help="Write home-buying requests in your own words, with the correct value of every field."),
            st.Page("app_pages/v2_relevance.py", title="Rate listings (RO3)", icon=":material/format_list_numbered:",
                    help="Score 100 listings for 10 buyers from 0 to 3. Saves into the RO3 workbook."),
            st.Page("app_pages/v2_explanations.py", title="Rate explanations (RO4, your copy)",
                    icon=":material/star_rate:",
                    help="Rate 50 explanations on four criteria from 1 to 5. Saves into your RO4 workbook (R1)."),
            st.Page("app_pages/v2_explanations_round2.py", title="Re-rate explanations (RO4, second round)",
                    icon=":material/replay:",
                    help="Rate the same 50 explanations again with the full evidence. Saves into the second-round "
                         "workbook (05)."),
        ],
        "Older study (not used by the report)": older_study,
    },
    position="sidebar",
)

st.title(page.title, anchor=False)
if page.url_path in {p.url_path for p in older_study}:
    st.warning("This page belongs to the older version of the study. Notebook v2, which produces every number in "
               "the report, does not read these labels. Use the pages under “For the report” instead.",
               icon=":material/history:")
page.run()
