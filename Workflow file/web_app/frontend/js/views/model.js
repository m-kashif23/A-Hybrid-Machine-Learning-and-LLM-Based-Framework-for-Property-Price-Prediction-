// Model performance: the selected price model, every configuration it was compared with,
// where its error concentrates, and what drives its predictions. All values come from the notebook's manifest.

import { h, fmt, segmented, featureLabel, notice } from "../lib/dom.js";
import { get } from "../lib/api.js";
import { bars, diverging, dotPlot, chartFrame, dataTable, seriesColor, MUTED } from "../lib/charts.js";

const select = (options, value, onChange, label) => {
  const el = h("select", { class: "select select--sm", "aria-label": label, onchange: () => onChange(el.value) },
    options.map(([v, text]) => h("option", { value: v, selected: v === value }, text)));
  return el;
};
const GROUP_COLORS = { "coordinates and distances": seriesColor(0), "locality aggregates": seriesColor(1), structure: seriesColor(2) };

export default async function render(root) {
  const m = await get("/api/manifest", { cached: true });
  const f = m.final, test = f.test, v = m.validation;
  const panel = (child, delay = 0) => h("div", { class: "panel reveal", style: { "--delay": `${delay}ms` } }, child);
  const block = (eyebrow, title, lead, ...content) => root.append(h("section", { class: "section section--tight" }, h("div", { class: "container stack-lg" },
    h("div", { class: "stack reveal" }, eyebrow ? h("p", { class: "eyebrow" }, eyebrow) : null, h("h2", { class: "display-3" }, title), lead ? h("p", { class: "lead" }, lead) : null), ...content)));

  // ------------------------------------------------------------------ headline
  const tile = (value, label) => h("div", { class: "stat" }, h("div", { class: "stat__value" }, value), h("p", { class: "stat__label" }, label));
  root.append(h("div", { class: "container page-head" },
    h("h1", { class: "display-2 reveal" }, `${f.model}, tested once on ZIP codes it never saw.`),
    h("p", { class: "lead reveal", style: { "--delay": "80ms" } },
      `Selected by a rule fixed in advance, then scored on ${fmt.int(v.test_records)} sold homes in ${fmt.int(v.test_zips)} held-out ZIP codes. Settings: ${f.settings}; target: ${f.target_treatment} price; ${v.n_features} features.`),
    h("div", { class: "stats reveal", style: { marginTop: "48px", "--delay": "140ms" } },
      tile(fmt.usd(test.MAE), `mean absolute error (95% CI ${fmt.usdCompact(f.test_ci.MAE_ci[0])} to ${fmt.usdCompact(f.test_ci.MAE_ci[1])})`),
      tile(fmt.usd(test.RMSE), `root mean squared error (95% CI ${fmt.usdCompact(f.test_ci.RMSE_ci[0])} to ${fmt.usdCompact(f.test_ci.RMSE_ci[1])})`),
      tile(test.R2.toFixed(3), "R², share of price variance explained"),
      tile(fmt.pct(test.MdAPE), "median absolute percentage error, the typical miss"))));

  // ------------------------------------------------------------------ all configurations
  const cv = Object.fromEntries(m.results_table.map((r) => [r.configuration, r]));
  const metrics = { RMSE: ["RMSE (USD)", fmt.usd, fmt.usdCompact], MAE: ["MAE (USD)", fmt.usd, fmt.usdCompact], MdAPE: ["MdAPE (%)", (x) => fmt.pct(x), (x) => `${Math.round(x)}%`], R2: ["R²", (x) => x.toFixed(3), (x) => x.toFixed(2)] };
  let metric = "RMSE", stage = "all";
  const stages = { all: () => true, baseline: (r) => r.stage.startsWith("baseline"), untuned: (r) => r.stage.startsWith("untuned"), tuned: (r) => r.stage.startsWith("tuned") };
  const rowsFor = () => m.test_results_table.filter(stages[stage]).map((r) => ({ label: r.configuration, emphasis: Boolean(r.selected), values: [cv[r.configuration]?.[metric] ?? null, r[metric]] }))
    .sort((a, b) => (metric === "R2" ? b.values[1] - a.values[1] : a.values[1] - b.values[1]));
  const comparison = chartFrame({
    title: "Every configuration, cross-validated and on the test set",
    subtitle: "Two baselines, four model families under three target treatments, and two tuned configurations. The selected one is in bold.",
    csvName: "model_comparison",
    controls: [select(Object.entries(metrics).map(([k, [label]]) => [k, label]), metric, (x) => { metric = x; comparison.redraw(); }, "Metric"),
      segmented([{ value: "all", label: "All" }, { value: "baseline", label: "Baselines" }, { value: "untuned", label: "Untuned" }, { value: "tuned", label: "Tuned" }], stage, (x) => { stage = x; comparison.redraw(); }, { small: true, label: "Stage" })],
    draw: (el) => dotPlot(el, { rows: rowsFor(), format: metrics[metric][1], tickFormat: metrics[metric][2], labelWidth: "40%",
      series: [{ name: "Cross-validation (five ZIP-grouped folds)", color: MUTED }, { name: "Held-out test", color: seriesColor(0) }] }),
    table: () => ({ columns: ["Configuration", "Stage", "CV RMSE", "Test RMSE", "Test MAE", "Test R²", "Test MdAPE (%)", "Test rank"],
      rows: m.test_results_table.map((r) => [r.configuration, r.stage, fmt.int(r.CV_RMSE), fmt.int(r.RMSE), fmt.int(r.MAE), r.R2.toFixed(3), fmt.num(r.MdAPE, 1), r.rank_by_RMSE]) }),
    note: `Rank agreement between cross-validation and the test set: ${f.cv_test_rank_correlation.toFixed(2)} (Spearman). Source: notebook Sections 4.8 and 4.9.` });
  block("Comparison", "Twenty configurations on identical folds.",
    `The selected model lowers cross-validated RMSE by ${m.comparison.cv_rmse_reduction_vs_global_pct}% against the global median and ${m.comparison.cv_rmse_reduction_vs_locality_pct}% against the locality median. The four tree ensembles sit within ${m.comparison.ensemble_rmse_spread_pct}% of one another.`,
    panel(comparison),
    h("div", { class: "reveal" }, h("h3", { class: "panel__title", style: { marginBottom: "16px" } }, "Did tuning help?"),
      dataTable({ dense: true, columns: [{ key: "model", label: "Model" },
        { key: "untuned_RMSE", label: "Untuned RMSE", numeric: true, format: fmt.usd }, { key: "tuned_RMSE", label: "Tuned RMSE", numeric: true, format: fmt.usd },
        { key: "RMSE_change", label: "Change", numeric: true, format: fmt.signedUsd },
        { key: "ci", label: "95% CI of the change", sortable: false, format: (_, r) => `${fmt.signedUsd(r.ci_low)} to ${fmt.signedUsd(r.ci_high)}` },
        { key: "improvement_confirmed", label: "Improvement confirmed", format: (x) => (x ? "Yes" : "No") }],
      rows: m.tuning_effect, caption: `${m.tuning_protocol.method}, ${m.tuning.CatBoost.trials} trials per search, nested in ${m.tuning_protocol.outer_folds} outer and ${m.tuning_protocol.inner_folds} inner folds. Source: notebook Section 4.7.` })));

  // ------------------------------------------------------------------ error analysis
  const ea = m.error_analysis;
  const segments = {
    "price band": ["Price band", "price_band", ea["price band"]], "ZIP-volume tier": ["Sold records in the ZIP code", "zip_volume_tier", ea["ZIP-volume tier"]],
    "locality evidence available": ["Locality evidence available", "locality_evidence", ea["locality evidence available"]],
    "living area": ["Living area recorded", "living_area", ea["living area"]], relisting: ["Relisted property", "relisted", ea.relisting],
    worst: ["States with the largest error", "state", ea.state_highest_mdape], best: ["States with the smallest error", "state", ea.state_lowest_mdape] };
  const errorMetrics = { MdAPE: ["Median absolute percentage error", (x) => fmt.pct(x)], MAE: ["Mean absolute error", fmt.usd], mean_error: ["Mean signed error", fmt.signedUsd], share_of_squared_error_pct: ["Share of all squared error", (x) => fmt.pct(x)] };
  let segment = "price band", errorMetric = "MdAPE";
  const errors = chartFrame({ title: "Where the model misses", subtitle: "The selected model on the held-out test set, by segment.", csvName: "error_by_segment",
    controls: [select(Object.entries(segments).map(([k, [label]]) => [k, label]), segment, (x) => { segment = x; errors.redraw(); }, "Segment"),
      select(Object.entries(errorMetrics).map(([k, [label]]) => [k, label]), errorMetric, (x) => { errorMetric = x; errors.redraw(); }, "Metric")],
    draw: (el) => {
      const [, key, rows] = segments[segment];
      if (errorMetric === "mean_error") diverging(el, { format: fmt.signedUsd, positiveLabel: "predicts too high", negativeLabel: "predicts too low",
        rows: rows.map((r) => ({ label: r[key], sub: `${fmt.int(r.records)} homes`, value: r.mean_error, detail: "mean of prediction minus sold price" })) });
      else bars(el, { format: errorMetrics[errorMetric][1], labelWidth: "34%", valueWidth: "6rem",
        rows: rows.map((r) => ({ label: r[key], sub: `${fmt.int(r.records)} homes · ${fmt.pct(r.share_of_records_pct)} of the test set`, value: r[errorMetric], detail: errorMetrics[errorMetric][0] })) });
    },
    table: () => { const [label, key, rows] = segments[segment];
      return { columns: [label, "Records", "Share of records (%)", "Median price", "MAE", "RMSE", "MdAPE (%)", "Mean error", "Share of squared error (%)"],
        rows: rows.map((r) => [r[key], fmt.int(r.records), fmt.num(r.share_of_records_pct, 1), fmt.int(r.median_price), fmt.int(r.MAE), fmt.int(r.RMSE), fmt.num(r.MdAPE, 1), fmt.int(r.mean_error), fmt.num(r.share_of_squared_error_pct, 1)]) }; },
    note: "Source: notebook Section 5.2, tables 43a to 43f." });
  const top = [...ea["price band"]].sort((a, b) => b.share_of_squared_error_pct - a.share_of_squared_error_pct)[0];
  const cheap = ea["price band"][0];
  block("Error analysis", "Most of the squared error comes from very few homes.",
    `Homes in the ${top.price_band} band are ${fmt.pct(top.share_of_records_pct)} of the test set and ${fmt.pct(top.share_of_squared_error_pct, 0)} of its squared error. In percentage terms the weakest band is ${cheap.price_band}, where the typical miss is ${fmt.pct(cheap.MdAPE, 0)} of the price.`,
    panel(errors));

  // ------------------------------------------------------------------ feature evidence
  const fi = m.feature_importance;
  let measure = "rmse_increase_usd", showAll = false;
  const measures = { rmse_increase_usd: ["Permutation importance", "increase in RMSE when the feature is shuffled"], mean_abs_shap_usd: ["Mean absolute SHAP value", "average size of the feature's contribution to a prediction"] };
  const importance = chartFrame({ title: "What drives the predictions", subtitle: "Two independent measures, both in US dollars.", csvName: "feature_importance",
    controls: [segmented(Object.entries(measures).map(([k, [label]]) => ({ value: k, label })), measure, (x) => { measure = x; importance.redraw(); }, { small: true, label: "Measure" }),
      segmented([{ value: "top", label: "Top 12" }, { value: "all", label: `All ${fi.permutation.length}` }], "top", (x) => { showAll = x === "all"; importance.redraw(); }, { small: true, label: "Features shown" })],
    draw: (el) => bars(el, { format: fmt.usd, labelWidth: "42%", valueWidth: "6rem", legendItems: Object.entries(GROUP_COLORS).map(([label, color]) => ({ label: label[0].toUpperCase() + label.slice(1), color })),
      rows: [...fi.permutation].sort((a, b) => b[measure] - a[measure]).slice(0, showAll ? fi.permutation.length : 12)
        .map((r) => ({ label: featureLabel(r.feature), value: r[measure], color: GROUP_COLORS[r.group] || MUTED, detail: `${measures[measure][1]} (${r.feature})` })) }),
    table: () => ({ columns: ["Feature", "Column", "Group", "RMSE increase (USD)", "RMSE increase (%)", "Mean |SHAP| (USD)"],
      rows: fi.permutation.map((r) => [featureLabel(r.feature), r.feature, r.group, fmt.int(r.rmse_increase_usd), fmt.num(r.rmse_increase_pct, 1), fmt.int(r.mean_abs_shap_usd)]) }),
    note: `Permutation importance on ${fmt.int(fi.sample_rows)} test rows; SHAP values by ${fi.shap_method} on ${fi.shap_rows} rows. Source: notebook Section 5.3.` });
  const example = fi.local_example;
  const local = chartFrame({ title: "One prediction, taken apart", subtitle: `From the average estimate of ${fmt.usd(example.base)} to ${fmt.usd(example.predicted)} for one test home that sold for ${fmt.usd(example.actual)}.`, csvName: "local_explanation_example",
    draw: (el) => diverging(el, { positiveLabel: "raises the estimate", negativeLabel: "lowers the estimate",
      rows: example.contributions.map((c) => ({ label: featureLabel(c.feature), sub: `value ${fmt.num(c.value_in_model_matrix, Math.abs(c.value_in_model_matrix) < 100 ? 2 : 0)}`, value: c.contribution_usd, detail: c.feature })) }),
    table: () => ({ columns: ["Feature", "Value in the model matrix", "Contribution (USD)"], rows: example.contributions.map((c) => [featureLabel(c.feature), c.value_in_model_matrix, fmt.int(c.contribution_usd)]) }),
    note: "The eight largest contributions are shown; the remaining features account for the rest of the difference." });
  const shares = fi.group_shares;
  block("Feature evidence", "Where a home is matters more than what it is.",
    `Coordinates and distances carry ${shares["coordinates and distances"].share_of_permutation_importance_pct}% of the permutation importance and locality aggregates ${shares["locality aggregates"].share_of_permutation_importance_pct}%; the home's own structure carries ${shares.structure.share_of_permutation_importance_pct}%.`,
    panel(importance), panel(local, 80));

  // ------------------------------------------------------------------ robustness
  const sg = m.state_grouped_check;
  const transfer = chartFrame({ title: "New ZIP codes against new states", subtitle: "Cross-validated RMSE when whole states are held out instead of ZIP codes.", csvName: "state_grouped_transfer_check",
    draw: (el) => bars(el, { format: fmt.usd, labelWidth: "46%", valueWidth: "6rem", rows: sg.map((r) => ({ label: r.configuration, sub: r.grouping, value: r.RMSE, color: r.configuration === f.configuration ? seriesColor(0) : MUTED, emphasis: r.configuration === f.configuration, detail: `R² ${r.R2.toFixed(3)} · MdAPE ${fmt.pct(r.MdAPE)}` })) }),
    table: () => ({ columns: ["Configuration", "Grouping", "MAE", "RMSE", "R²", "MdAPE (%)"], rows: sg.map((r) => [r.configuration, r.grouping, fmt.int(r.MAE), fmt.int(r.RMSE), r.R2.toFixed(3), fmt.num(r.MdAPE, 1)]) }),
    note: "In an unseen state the locality median has no local records and falls back to the global median. Source: notebook Section 4.10." });
  const stateRow = sg.find((r) => r.configuration === f.configuration && r.grouping.startsWith("state"));
  block("Robustness", "It transfers to new ZIP codes, not to new states.",
    `Held out by state, R² falls from ${f.cv.R2.toFixed(3)} to ${stateRow.R2.toFixed(3)}: the model needs sold records from the same region. A forward-in-time check inside the ${m.sold_date_span_months_p01_p99}-month sales window shows no loss after the cut-off date (${m.time_check.cutoff}).`,
    h("div", { class: "grid-2" }, panel(transfer),
      panel(h("div", { class: "stack" }, h("h3", { class: "chart__title" }, "Trained on earlier sales, tested on later ones"),
        dataTable({ dense: true, columns: [{ key: "training data", label: "Training data" }, { key: "test period", label: "Test period" }, { key: "records", label: "Records", numeric: true, format: fmt.int },
          { key: "RMSE", label: "RMSE", numeric: true, format: fmt.usd }, { key: "R2", label: "R²", numeric: true }, { key: "MdAPE", label: "MdAPE (%)", numeric: true }], rows: m.time_check.rows_shown }),
        h("p", { class: "chart__note" }, "Source: notebook Section 4.11.")), 100)),
    h("div", { class: "reveal" }, notice("This is a regression model, so there is no confusion matrix. The equivalent view is the error by segment above: it shows which homes the model prices well and which it does not.")));
}
