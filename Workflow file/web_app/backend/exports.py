"""Files a visitor can download: CSV, Excel, PDF and ZIP.

Every export is built from the notebook's outputs or from the inventory the notebook wrote.
The workbook and the PDF are kept in the cache folder until the manifest changes.
"""
import csv
import io
import sqlite3
import zipfile
from datetime import date

import pandas as pd

from . import config, data_access

import services  # noqa: E402  (app_v2/services.py, put on sys.path by config)


EXPORT_FORMAT = "f2"          # change when the content of an export changes, so cached copies are rebuilt


def _cached(name, build):
    stem, _, suffix = name.rpartition(".")
    path = config.CACHE_DIR / f"{stem}_{config.MANIFEST_PATH.stat().st_mtime_ns}_{EXPORT_FORMAT}.{suffix}"
    if path.is_file():
        return path.read_bytes()
    content = build()
    try:
        for stale in config.CACHE_DIR.glob(f"{stem}_*.{suffix}"):          # copies of an earlier notebook run
            stale.unlink(missing_ok=True)
        path.write_bytes(content)
    except OSError:                              # the cache is an optimisation only
        pass
    return content


def _plain_cell(value):
    """Text typed by a visitor, made safe for a spreadsheet.

    Excel and similar programs run a cell that starts with =, +, - or @ as a formula. A leading apostrophe
    makes them show it as text instead."""
    if isinstance(value, str) and value.lstrip()[:1] in ("=", "+", "-", "@"):
        return "'" + value
    return value


PROVENANCE = ("Listed prices have no observation date; sold_status_proxy is a model estimate from 2021-2022 sold-status records (a proxy, not a verified transaction price). Neither is a current market price.")


def listings_csv(frame):
    """CSV text of a listings frame, yielded in blocks so a large export does not sit in memory twice.

    Two comment lines name the project and the provenance of the prices (read with comment="#")."""
    yield f"# {config.TITLE}\n# {PROVENANCE}\n"
    yield frame.iloc[:0].to_csv(index=False)
    for start in range(0, len(frame), 20_000):
        yield frame.iloc[start:start + 20_000].to_csv(index=False, header=False)


def listings_xlsx(frame, note):
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        frame.to_excel(writer, sheet_name="Listings", index=False)
        pd.DataFrame({"About this export": [config.TITLE, note, "Source: for-sale inventory written by the notebook (Section 9.1).",
                                            PROVENANCE,
                                            f"Exported on {date.today().isoformat()}."]}
                     ).to_excel(writer, sheet_name="About", index=False)
        sheet = writer.sheets["Listings"]
        sheet.freeze_panes = "A2"
        for column in sheet.columns:
            sheet.column_dimensions[column[0].column_letter].width = 18
    return buffer.getvalue()


def _summary_rows():
    o = data_access.overview()
    test, cv = o["model"]["test"], o["model"]["cv"]
    main = next(r for r in o["parser"]["template"] if "4.1-2025" in r["parser"] and "mini" not in r["parser"])
    ff = {("rules" if r["parser"].startswith("Rules") else r["parser"]): r for r in o["parser"].get("freeform_scores") or []}
    ff_rows = ([("Parser exact match, free-form queries with checked labels",
                 f"{ff[o['parser']['main']]['exact_match_pct']}% (rules {ff['rules']['exact_match_pct']}%)", "Section 6.7")]
               if o["parser"]["freeform_verified"]["reportable"] and o["parser"]["main"] in ff and "rules" in ff else [])
    nc, prop = o["ranking"].get("no_cap"), o["ranking"]["proposed"]
    nc_rows = ([("Proposed ranker without the per-ZIP cap, NDCG@10 (distinct ZIP codes per list)",
                 f"{nc['ndcg_at_10']:.3f} ({nc['distinct_zip_codes']:.1f}, against {prop['distinct_zip_codes']:.1f} with the cap)",
                 "Section 7.6")] if nc else [])
    return [
        ("Raw records profiled", f"{o['records']['raw']:,}", "Section 1"),
        ("Records kept after cleaning", f"{o['records']['cleaned']:,} ({o['records']['retained_pct']}%)", "Section 2"),
        ("For-sale records (listed price, observation date unknown)", f"{o['records']['for_sale']:,}", "Section 2"),
        (f"Searchable for-sale listings (listed price ${o['records']['for_sale_outside_band']['band'][0]:,} to "
         f"${o['records']['for_sale_outside_band']['band'][1]:,}; {o['records']['for_sale_outside_band']['below']:,} "
         f"below and {o['records']['for_sale_outside_band']['above']:,} above left out)",
         f"{o['records']['inventory']:,}", "Section 9.1"),
        ("Sold records in the price-model population", f"{o['records']['modelling']:,}", "Section 2"),
        ("Selected price model", f"{o['model']['name']} on the {o['model']['treatment']} target, "
                                  f"{'tuned' if o['model']['tuned'] else 'untuned'}", "Section 4.9"),
        ("Held-out test MAE", f"${test['MAE']:,.0f}", "Section 4.9"),
        ("Held-out test RMSE", f"${test['RMSE']:,.0f}", "Section 4.9"),
        ("Held-out test R²", f"{test['R2']:.3f}", "Section 4.9"),
        ("Held-out test median absolute percentage error", f"{test['MdAPE']:.1f}%", "Section 4.9"),
        (f"Cross-validated RMSE ({o['model']['cv_folds']} ZIP-grouped folds)", f"${cv['RMSE']:,.0f}", "Section 4.8"),
        ("Parser exact match, template queries", f"{main['exact_match_pct']}%", "Section 6.4"),
        ("Free-form queries with researcher-verified labels",
         f"{o['parser']['freeform_verified']['verified']} of {o['parser']['freeform_verified']['total']}", "Section 6.7"),
        *ff_rows,
        (f"Proposed ranker NDCG@10 (relevance: {o['ranking']['relevance']})", f"{o['ranking']['proposed']['ndcg_at_10']:.3f}", "Section 7.6"),
        *nc_rows,
        (f"Strongest baseline ({o['ranking']['best_baseline']}) NDCG@10", f"{o['ranking']['best']['ndcg_at_10']:.3f}", "Section 7.6"),
        ("Grounded explanations passing the deterministic check", f"{o['explanations']['grounded']['faithful_pct']:.0f}%", "Section 8.3"),
        ("Ungrounded explanations passing the deterministic check", f"{o['explanations']['ungrounded']['faithful_pct']:.0f}%", "Section 8.3"),
        ("Unsupported claims, grounded explanations (LLM judge, supplement)",
         f"{o['explanations']['grounded_judge']['unsupported_claim_rate_pct']}%", "Section 8.2"),
    ]


def results_workbook():
    """One Excel workbook: a summary sheet and every notebook table on its own sheet."""
    def build():
        buffer = io.BytesIO()
        with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
            pd.DataFrame(_summary_rows(), columns=["Result", "Value", "Notebook source"]).to_excel(
                writer, sheet_name="Summary", index=False)
            pd.DataFrame({"About": [config.TITLE, PROVENANCE,
                                    "Every figure is copied from the notebook House_Price_OSEMN_Workflow_v2.ipynb."]}
                         ).to_excel(writer, sheet_name="About", index=False)
            contents = pd.DataFrame([{"Sheet": e["name"][:31], "Table": e["title"], "Notebook section": e["section"],
                                      "Rows": e["rows"]} for e in data_access.table_index()])
            contents.to_excel(writer, sheet_name="Contents", index=False)
            for entry in data_access.table_index():
                pd.read_csv(config.TABLES_DIR / f"{entry['name']}.csv").to_excel(
                    writer, sheet_name=entry["name"][:31], index=False)
            for sheet in writer.sheets.values():
                sheet.freeze_panes = "A2"
                for column in sheet.columns:
                    width = max((len(str(c.value)) for c in column[:60] if c.value is not None), default=8)
                    sheet.column_dimensions[column[0].column_letter].width = min(60, max(10, width + 2))
        return buffer.getvalue()
    return _cached("groundwork_results.xlsx", build)


def tables_zip():
    def build():
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for entry in data_access.table_index():
                archive.write(config.TABLES_DIR / f"{entry['name']}.csv", f"tables/{entry['name']}.csv")
            archive.write(config.MANIFEST_PATH, "results_manifest.json")
            archive.writestr("README.txt", f"{config.TITLE}\n\nResult tables of the notebook "
                                           f"House_Price_OSEMN_Workflow_v2.ipynb.\n{PROVENANCE}\n")
        return buffer.getvalue()
    return _cached("groundwork_tables.zip", build)


def figures_zip():
    def build():
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
            for figure in data_access.figure_index():
                archive.write(config.FIGURES_DIR / f"{figure['name']}.png", f"figures/{figure['name']}.png")
            archive.writestr("README.txt", f"{config.TITLE}\n\nFigures of the notebook "
                                           f"House_Price_OSEMN_Workflow_v2.ipynb.\n{PROVENANCE}\n")
        return buffer.getvalue()
    return _cached("groundwork_figures.zip", build)


def audit_csv():
    """Requests answered by this web app's recommendation pipeline, from its own audit log."""
    path = services.audit_path()                 # the log the pipeline writes to, wherever it is configured
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["received_at", "query_id", "text", "parser_mode", "status", "follow_up", "candidates",
                     "parse_s", "filter_s", "score_s", "rank_s", "evidence_s", "explain_s", "total_s"])
    if path.is_file():
        with sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True) as con:
            rows = con.execute(
                "SELECT q.received_at, q.query_id, q.text, p.parser_mode, p.status, p.follow_up, l.candidates, "
                "l.parse_s, l.filter_s, l.score_s, l.rank_s, l.evidence_s, l.explain_s, l.total_s "
                "FROM user_query q LEFT JOIN parsed_profile p USING (query_id) LEFT JOIN latency_log l USING (query_id) "
                "ORDER BY q.received_at").fetchall()
        writer.writerows([_plain_cell(cell) for cell in row] for row in rows)
    return buffer.getvalue()


def summary_pdf():
    """A short PDF report of the headline results, written from the manifest."""
    def build():
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

        o, m = data_access.overview(), data_access.manifest()
        ink, muted, line = colors.HexColor("#1d1d1f"), colors.HexColor("#6e6e73"), colors.HexColor("#d2d2d7")
        base = getSampleStyleSheet()["BodyText"]
        body = ParagraphStyle("body", parent=base, fontName="Helvetica", fontSize=10, leading=14.5, textColor=ink)
        small = ParagraphStyle("small", parent=body, fontSize=8.5, leading=12, textColor=muted)
        h1 = ParagraphStyle("h1", parent=body, fontName="Helvetica-Bold", fontSize=22, leading=27, spaceAfter=4)
        h2 = ParagraphStyle("h2", parent=body, fontName="Helvetica-Bold", fontSize=13, leading=17, spaceBefore=14, spaceAfter=6)

        def table(rows, widths, header=True):
            cells = [[Paragraph(str(c), small if header and i == 0 else body) for c in row] for i, row in enumerate(rows)]
            style = [("LINEBELOW", (0, 0), (-1, -1), 0.4, line), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                     ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                     ("LEFTPADDING", (0, 0), (-1, -1), 0)]
            return Table(cells, colWidths=widths, style=TableStyle(style), repeatRows=1 if header else 0)

        def figure(name, caption):
            path = config.FIGURES_DIR / f"{name}.png"
            if not path.is_file():
                return []
            from PIL import Image as PILImage
            with PILImage.open(path) as image:
                ratio = image.height / image.width
            width = 170 * mm
            return [Image(str(path), width=width, height=min(width * ratio, 110 * mm), kind="proportional"),
                    Paragraph(caption, small), Spacer(1, 8)]

        test = o["model"]["test"]
        rq, labels = o["parser"].get("researcher_queries"), o.get("researcher_labels") or {}
        parser_text = (f"The parser was scored on template-generated queries and on free-form queries "
                       f"({o['parser']['freeform_source']})"
                       + (f"; the researcher also wrote {rq['queries']} requests" if rq else "") + "."
                       if o["parser"]["freeform_verified"]["reportable"] else
                       f"The parser was scored on template-generated queries; free-form queries "
                       f"({o['parser']['freeform_source']}) are reported once enough labels are verified.")
        cap_text = (" Without the per-ZIP cap the ranker scores a higher NDCG@10 but each list spans fewer ZIP codes, so "
                    "the cap trades some relevance for locality diversity."
                    if o["ranking"].get("no_cap") and o["ranking"]["no_cap"]["ndcg_at_10"] > o["ranking"]["proposed"]["ndcg_at_10"]
                    else "")
        rating_text = (" The author, the only human rater, also rated the grounded explanations twice."
                       if labels.get("ratings") else "")
        story = [
            Paragraph(config.TITLE, h1),
            Paragraph("Summary of results · WQD7025 research project, Universiti Malaya", small),
            Paragraph(f"Generated on {date.today().isoformat()} from the notebook run with analysis reference date "
                      f"{o['run']['reference_date']} (random seed {o['run']['seed']}). Every figure in this report is "
                      "copied from the notebook's results manifest.", small),
            Spacer(1, 10),
            Paragraph("Headline results", h2),
            table([("Result", "Value", "Source")] + _summary_rows(), [95 * mm, 50 * mm, 25 * mm]),
            Paragraph("How to read these results", h2),
            Paragraph(
                f"The price model was scored on {o['model']['test_records']:,} sold records from "
                f"{o['model']['test_zips']:,} ZIP codes that took no part in training or model selection. Its test RMSE of "
                f"${test['RMSE']:,.0f} compares with ${o['model']['test_locality_median']['RMSE']:,.0f} for the "
                f"locality-median reference and ${o['model']['test_global_median']['RMSE']:,.0f} for the global-median "
                f"baseline. {parser_text} Ranking relevance: {o['ranking']['relevance']}.{cap_text} Explanations were "
                f"checked deterministically against their evidence, with an LLM judge as a supplement.{rating_text} The "
                f"last page lists what still needs people.", body),
            PageBreak(),
            Paragraph("Price model: all configurations on the held-out test set", h2),
            table([("Configuration", "MAE (USD)", "RMSE (USD)", "R²", "MdAPE (%)")] + [
                (("<b>%s</b>" % r["configuration"]) if r.get("selected") else r["configuration"],
                 f"{r['MAE']:,.0f}", f"{r['RMSE']:,.0f}", f"{r['R2']:.3f}", f"{r['MdAPE']:.1f}")
                for r in m["test_results_table"]], [70 * mm, 27 * mm, 27 * mm, 20 * mm, 26 * mm]),
            Paragraph("The selected configuration is shown in bold. Source: notebook Section 4.9, table 41.", small),
            PageBreak(),
            Paragraph("Figures from the notebook", h2),
            *figure("fig_5_1_model_comparison", "All configurations: cross-validation and held-out test (Section 5.1)."),
            *figure("fig_6_1_parser_exact_match", "Parser exact match by query category, template queries (Section 6.4)."),
            *figure("fig_8_1_explanation_faithfulness", "Unsupported claims by explanation variant, LLM judge, a supplement (Section 8.2)."),
            PageBreak(),
            Paragraph("What still needs people", h2),
            table([("Item", "Status in this run", "What is still needed")] + [
                (r["item"], r["status in this run"], r["what is still needed"]) for r in o["remaining_work"]],
                [45 * mm, 62 * mm, 63 * mm]),
            Spacer(1, 10),
            Paragraph(PROVENANCE + " This report gives no legal, mortgage, tax or financial advice.", small),
        ]
        buffer = io.BytesIO()

        def footer(canvas, document):
            canvas.setFont("Helvetica", 8)
            canvas.setFillColor(muted)
            canvas.drawString(20 * mm, 12 * mm, f"{config.TITLE} · summary of notebook results")
            canvas.drawRightString(190 * mm, 12 * mm, f"Page {document.page}")

        SimpleDocTemplate(buffer, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm,
                          bottomMargin=20 * mm, title=f"{config.TITLE}: summary",
                          author="Groundwork").build(story, onFirstPage=footer, onLaterPages=footer)
        return buffer.getvalue()
    return _cached("groundwork_summary.pdf", build)
