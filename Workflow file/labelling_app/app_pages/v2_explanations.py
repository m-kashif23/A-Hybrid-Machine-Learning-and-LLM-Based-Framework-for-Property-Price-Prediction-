import workbooks as wb
from explanation_rater import first_round_facts, rating_page

rating_page(
    wb.RO4_R1_BOOK, key_column="item_id", facts_column="listing_facts", facts_title="Listing facts",
    show_facts=first_round_facts, prefix="v2",
    caption=f"This page fills in **{wb.RO4_R1_BOOK}** in the Finish the Project folder: your own copy (rater code R1) "
            "of the sheet the report uses for RO4. Each score is saved into the workbook as soon as you pick it. Work "
            "on your own, and do not look at the second rater's file or the LLM judge's scores until both of you "
            "have finished.",
    placeholder="For example: mentions good schools, which is not in the facts")
