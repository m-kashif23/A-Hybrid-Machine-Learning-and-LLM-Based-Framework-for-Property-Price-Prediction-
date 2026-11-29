import streamlit as st

import claims_view

st.warning("This page is for a second person, not the author. Do not look at the author's labels before or "
           "while you label: the point is to measure whether two people agree independently.",
           icon=":material/group:")
claims_view.show("second_rater_label")
