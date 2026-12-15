// Reports and exports: every file the site can hand over, each built from the notebook's own outputs.

import { h, fmt, notice, download, toast } from "../lib/dom.js";
import { get } from "../lib/api.js";
import { dataTable } from "../lib/charts.js";

async function fetchDownload(button, url, filename) {
  const label = button.textContent;
  button.disabled = true; button.textContent = "Preparing";
  try {
    const response = await fetch(url);
    if (!response.ok) throw new Error((await response.json().catch(() => null))?.error?.message || `The server answered with status ${response.status}.`);
    const blob = await response.blob();
    if (blob.size) { download(filename, blob); toast(`${filename} downloaded`); }
    else {                                   // a download manager took the request: hand the browser the link instead
      const link = Object.assign(document.createElement("a"), { href: url, download: filename });
      document.body.append(link); link.click(); link.remove();
    }
  } catch (error) {
    toast(`Download failed: ${error.message}`, 5000);
  }
  button.disabled = false; button.textContent = label;
}

export default async function render(root) {
  const o = await get("/api/overview", { cached: true });
  const test = o.model.test;
  const main = (rows) => rows.find((r) => r.parser.includes("4.1-2025") && !r.parser.includes("mini"));

  root.append(h("div", { class: "container page-head" },
    h("p", { class: "eyebrow reveal" }, "A Hybrid Machine Learning and LLM-Based Framework for Property Price Prediction and Locality Recommendation"),
    h("h1", { class: "display-2 reveal" }, "Take the results with you."),
    h("p", { class: "lead reveal", style: { "--delay": "80ms" } }, `Reports and data files generated from the notebook run of ${o.run.reference_date}. Nothing in them is typed by hand: each file is rebuilt from the results manifest whenever the notebook is rerun.`)));

  const files = [
    { title: "Summary report", format: "PDF", text: "Four pages under the project title: headline results, all model configurations on the test set, three notebook figures, and what still needs people.", url: "/api/export/summary.pdf", name: "groundwork_summary_report.pdf", preview: "/api/export/summary.pdf?inline=true" },
    { title: "Results workbook", format: "Excel", text: `A summary sheet and all ${o.run.tables} notebook tables, one per sheet, with a contents page.`, url: "/api/export/results.xlsx", name: "groundwork_notebook_results.xlsx" },
    { title: "Result tables", format: "ZIP of CSV", text: `The ${o.run.tables} tables exactly as the notebook wrote them, with the results manifest.`, url: "/api/export/tables.zip", name: "groundwork_notebook_tables.zip" },
    { title: "Notebook figures", format: "ZIP of PNG", text: `The ${o.run.figures} figures at full resolution.`, url: "/api/export/figures.zip", name: "groundwork_notebook_figures.zip" },
    { title: "Results manifest", format: "JSON", text: "Every number the report and this site quote, in one machine-readable file.", url: "/api/manifest", name: "results_manifest.json" },
    { title: "Request log of this site", format: "CSV", text: "Each home search answered here: the request, how it was parsed, its status and the time per stage.", url: "/api/export/audit.csv", name: "groundwork_request_log.csv" },
  ];
  root.append(h("section", { class: "container", style: { paddingBottom: "64px" } }, h("ul", { class: "hairline-list reveal" }, files.map((file) => {
    const button = h("button", { class: "button button--sm", type: "button", onclick: () => fetchDownload(button, file.url, file.name) }, "Download");
    return h("li", { class: "report" },
      h("div", null, h("h2", { class: "report__title" }, file.title, " ", h("span", { class: "badge" }, file.format)), h("p", { class: "caption" }, file.text)),
      h("div", { class: "report__actions" }, file.preview ? h("a", { class: "button button--quiet button--sm", href: file.preview, target: "_blank", rel: "noopener" }, "Preview") : null, button));
  }), h("li", { class: "report" },
    h("div", null, h("h2", { class: "report__title" }, "Listings from the inventory ", h("span", { class: "badge" }, "CSV or Excel")), h("p", { class: "caption" }, "Filter the for-sale inventory in the data explorer, then export exactly the rows you see.")),
    h("div", { class: "report__actions" }, h("a", { class: "button button--quiet button--sm", href: "#/data" }, "Open the explorer"))))));

  const tpl = main(o.parser.template), fv = o.parser.freeform_verified;
  const headline = [
    ["Raw records profiled", fmt.int(o.records.raw), "Section 1"], ["Records kept after cleaning", `${fmt.int(o.records.cleaned)} (${o.records.retained_pct}%)`, "Section 2"],
    ["Sold records in the price-model population", fmt.int(o.records.modelling), "Section 2"], ["For-sale records kept after cleaning", fmt.int(o.records.for_sale), "Section 2"],
    ["Listings in the searchable inventory (listed price within the plausible band)", fmt.int(o.records.inventory), "Section 9.1"],
    ["Selected price model", `${o.model.name}, ${o.model.treatment} target, ${o.model.tuned ? "tuned" : "untuned"}`, "Section 4.9"],
    ["Held-out test MAE", fmt.usd(test.MAE), "Section 4.9"], ["Held-out test RMSE", fmt.usd(test.RMSE), "Section 4.9"], ["Held-out test R²", test.R2.toFixed(3), "Section 4.9"],
    ["Typical error (MdAPE)", fmt.pct(test.MdAPE), "Section 4.9"],
    ["Parser exact match, template queries", fmt.pct(tpl.exact_match_pct), "Section 6.4"], ["Free-form queries with researcher-verified labels", `${fv.verified} of ${fv.total}`, "Section 6.7"],
    [`Proposed ranker NDCG@10 (relevance: ${o.ranking.relevance})`, o.ranking.proposed.ndcg_at_10.toFixed(3), "Section 7.6"], [`Strongest baseline, ${o.ranking.best_baseline} (NDCG@10)`, o.ranking.best.ndcg_at_10.toFixed(3), "Section 7.6"],
    ["Grounded explanations passing the deterministic check", fmt.pct(o.explanations.grounded.faithful_pct, 0), "Section 8.3"], ["Ungrounded explanations passing the deterministic check", fmt.pct(o.explanations.ungrounded.faithful_pct, 0), "Section 8.3"],
    ["Unsupported claims, grounded (LLM judge, supplement)", fmt.pct(o.explanations.grounded_judge.unsupported_claim_rate_pct), "Section 8.2"],
  ].map(([result, value, source]) => ({ result, value, source }));
  root.append(h("section", { class: "section section--tight band" }, h("div", { class: "container stack-lg" },
    h("div", { class: "report__head reveal" }, h("div", { class: "stack" }, h("h2", { class: "display-3" }, "Headline results"), h("p", { class: "caption" }, "The same figures the PDF and the workbook open with, each traced to a notebook section.")),
      h("button", { class: "button button--quiet button--sm", type: "button", onclick: () => window.print() }, "Print this page")),
    h("div", { class: "reveal" }, dataTable({ sort: null, columns: [{ key: "result", label: "Result", sortable: false }, { key: "value", label: "Value", sortable: false }, { key: "source", label: "Notebook source", sortable: false }], rows: headline })))));

  root.append(h("section", { class: "section section--tight" }, h("div", { class: "container stack-lg" },
    h("div", { class: "stack reveal" }, h("h2", { class: "display-3" }, "What still needs people"), h("p", { class: "caption" }, "Copied from the notebook's own list of open items (Section 10.1, table 60).")),
    h("div", { class: "reveal" }, dataTable({ sort: null, columns: [{ key: "item", label: "Item", sortable: false }, { key: "status in this run", label: "Status in this run", sortable: false }, { key: "what is still needed", label: "What is still needed", sortable: false }], rows: o.remaining_work })),
    h("div", { class: "reveal" }, notice("The sold-status estimate is a model output with a typical error, not a market value. Nothing on this site is legal, mortgage, tax or financial advice.")))));
}
