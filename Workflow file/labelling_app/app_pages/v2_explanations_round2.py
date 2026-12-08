import workbooks as wb
from explanation_rater import evidence_lines, rating_page

rating_page(
    wb.RO4_ROUND2_BOOK, key_column="item_code", facts_column="evidence",
    facts_title="Full evidence the system was given", show_facts=evidence_lines, prefix="r2",
    caption=f"This page fills in **{wb.RO4_ROUND2_BOOK}** in the Finish the Project folder: your second rating of "
            "the same 50 explanations, now against the full evidence object, including the three largest "
            "contributions to the price estimate (SHAP). The items are in a new order with new codes, and your "
            "first-round scores are not shown. Do not open the first-round workbook while you rate, and rate each "
            "item as if you were seeing it for the first time. Each score is saved as soon as you pick it.",
    placeholder="For example: names longitude as a contribution, which the evidence does list")
