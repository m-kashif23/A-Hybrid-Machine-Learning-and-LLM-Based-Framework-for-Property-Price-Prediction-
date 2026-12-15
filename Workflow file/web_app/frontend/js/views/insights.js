// Notebook insights: the OSEMN journey and the three LLM components, section by section.
// Charts are drawn from the notebook's results manifest and tables; the original figures are shown as they are.

import { h, clear, fmt, segmented, loading, notice, reveal } from "../lib/dom.js";
import { get } from "../lib/api.js";
import { bars, groupedBars, segmentedBar, chartFrame, dataTable, seriesColor, MUTED } from "../lib/charts.js";

const SECTIONS = [["data", "Data"], ["explore", "Explore"], ["parser", "Parser"], ["ranking", "Ranking"], ["explanation", "Explanation"],
  ["prototype", "Prototype"], ["figures", "Figures"], ["tables", "Tables"], ["method", "Method"]];
const short = (parser) => parser.replace(/ ?gpt-/, " gpt-").replace("-2025-04-14", "").replace("LLM gpt", "GPT").replace("Rules (regular expressions)", "Rules");
const select = (options, value, onChange, label) => {
  const el = h("select", { class: "select select--sm", "aria-label": label, onchange: () => onChange(el.value) },
    options.map(([v, text]) => h("option", { value: v, selected: v === value }, text)));
  return el;
};

export default async function render(root, ctx) {
  const m = await get("/api/manifest", { cached: true });

  root.append(h("div", { class: "container page-head" },
    h("h1", { class: "display-2 reveal" }, "What the notebook found."),
    h("p", { class: "lead reveal", style: { "--delay": "80ms" } },
      `One notebook runs the whole study: it obtains, scrubs and explores ${fmt.int(m.obtain.raw_records)} listing records, models sold prices, and then measures the parser, the ranker and the explanations built around that model.`)));

  const links = SECTIONS.map(([id, label]) => h("a", { href: `#/insights/${id}`, dataset: { id } }, label));
  root.append(h("nav", { class: "subnav", "aria-label": "Insight sections" }, h("div", { class: "container subnav__inner" }, links)));

  const section = (id, eyebrow, title, lead, ...content) => {
    const el = h("section", { class: "section section--tight", id: `s-${id}`, dataset: { id } }, h("div", { class: "container stack-lg" },
      h("div", { class: "stack reveal" }, h("p", { class: "eyebrow" }, eyebrow), h("h2", { class: "display-3" }, title), lead ? h("p", { class: "lead" }, lead) : null),
      ...content));
    root.append(el);
    return el;
  };
  const panel = (child, delay = 0) => h("div", { class: "panel reveal", style: { "--delay": `${delay}ms` } }, child);

  // ------------------------------------------------------------------ data
  const s = m.scrub, missing = Object.entries(m.raw_missing_pct).filter(([, v]) => v > 0);
  const band = m.extreme_prices.band, outside = m.extreme_prices.for_sale, searchable = m.prototype_artefacts.listings;
  const reconciles = s.for_sale_records - outside.flagged_extreme === searchable;
  section("data", "Obtain and scrub", `${fmt.pct(s.retained_pct, 2)} of the records survive cleaning.`,
    `The raw download holds ${fmt.int(s.raw_records)} records. ${fmt.int(s.excluded_records)} are removed for a stated reason and every step is logged; listed prices and sold-status prices are kept apart from here on.${reconciles ? ` Of the ${fmt.int(s.for_sale_records)} for-sale records, the ${fmt.int(searchable)} whose listed price lies within ${fmt.usd(band[0])} to ${fmt.usd(band[1])} form the searchable inventory; ${fmt.int(outside.below_band)} below and ${fmt.int(outside.above_band)} above that band are left out.` : ""}`,
    h("div", { class: "stats stats--compact reveal" },
      ...[[s.raw_records, "raw records"], [s.cleaned_records, "records after cleaning"], [s.for_sale_records, "for-sale records (listed price, date unknown)"],
        ...(reconciles ? [[searchable, `searchable for-sale listings (listed price ${fmt.usd(band[0])} to ${fmt.usd(band[1])})`]] : []),
        [s.sold_records, "sold-status records (price proxy, 2021–2022)"], [s.modelling_records, "sold records in the price-model population"]]
        .map(([v, label]) => h("div", { class: "stat" }, h("div", { class: "stat__value" }, fmt.int(v)), h("p", { class: "stat__label" }, label)))),
    h("div", { class: "grid-2" },
      panel(chartFrame({ title: "Listing status in the raw download", subtitle: "The status decides what the price means: a listed price or a sold-status price.", csvName: "raw_status_counts",
        draw: (el) => segmentedBar(el, { parts: [
          { label: "For sale", value: m.raw_status_counts.for_sale, color: seriesColor(0) },
          { label: "Sold", value: m.raw_status_counts.sold, color: seriesColor(1) },
          { label: "Ready to build", value: m.raw_status_counts.ready_to_build, color: MUTED, ink: "dark" }] }),
        table: () => ({ columns: ["Status", "Records"], rows: Object.entries(m.raw_status_counts).map(([k, v]) => [k, fmt.int(v)]) }) })),
      panel(chartFrame({ title: "Missing values by field", subtitle: "Share of raw records with no value. Missing fields are imputed later, inside each training fold.", csvName: "raw_missing_pct",
        draw: (el) => bars(el, { format: (v) => fmt.pct(v), valueWidth: "4rem", labelWidth: "32%", rows: missing.map(([k, v]) => ({ label: k, value: v })) }),
        table: () => ({ columns: ["Field", "Missing (%)"], rows: missing.map(([k, v]) => [k, fmt.num(v, 3)]) }) }), 100)),
    h("div", { class: "reveal" }, h("h3", { class: "panel__title", style: { marginBottom: "16px" } }, "Where every record went"),
      dataTable({ dense: true, columns: [
        { key: "step", label: "Step" }, { key: "population", label: "Population" },
        { key: "records_after", label: "Records after", numeric: true, format: fmt.int },
        { key: "removed", label: "Removed", numeric: true, format: fmt.int }, { key: "reason", label: "Reason", sortable: false }],
      rows: s.data_flow, caption: "Source: notebook Section 2.8, table 14." })));

  // ------------------------------------------------------------------ explore
  const dist = m.price_distribution, asking = dist["for_sale: asking price"], sold = dist["sold: RO1 modelling population"];
  const quantiles = [["25%", "25th percentile"], ["median", "Median"], ["75%", "75th percentile"], ["95%", "95th percentile"]];
  let scale = "price";
  const variance = chartFrame({ title: "How much of the price variation is geographic?",
    subtitle: "Share of variance explained by grouping sold homes at each level.", csvName: "geographic_variance_share",
    controls: [segmented([{ value: "price", label: "Price" }, { value: "log", label: "Log price" }], scale, (v) => { scale = v; variance.redraw(); }, { small: true, label: "Scale" })],
    draw: (el) => bars(el, { format: (v) => fmt.pct(v), max: 100, valueWidth: "4rem", labelWidth: "42%", rows: m.geographic_variance_share.map((r) => ({
      label: r.level, sub: `${fmt.int(r.groups)} groups`, value: r[scale === "price" ? "variance_explained_price_pct" : "variance_explained_log1p(price)_pct"] })) }),
    table: () => ({ columns: ["Level", "Groups", "Price variance explained (%)", "Log-price variance explained (%)"],
      rows: m.geographic_variance_share.map((r) => [r.level, fmt.int(r.groups), r.variance_explained_price_pct, r["variance_explained_log1p(price)_pct"]]) }) });

  const stateHost = h("div", null, loading("Loading state profiles"));
  section("explore", "Explore", "Location carries most of the price signal.",
    `The median listed price sits ${fmt.num(Math.abs(m.asking_vs_sold_median_gap_pct), 1)}% ${m.asking_vs_sold_median_gap_pct < 0 ? "below" : "above"} the median sold-status price, so the two are never pooled. State medians span a factor of ${fmt.num(m.geography.state_median_ratio, 1)}, from ${m.geography.state_median_min[0]} to ${m.geography.state_median_max[0]}.`,
    h("div", { class: "grid-2" },
      panel(chartFrame({ title: "Listed prices and sold-status prices", subtitle: "Quantiles of the two populations, in US dollars.", csvName: "price_quantiles",
        draw: (el) => groupedBars(el, { format: fmt.usd, labelWidth: "30%", valueWidth: "6rem", categories: quantiles.map(([, label]) => label),
          series: [{ name: "For sale (listed)", color: seriesColor(0), values: quantiles.map(([k]) => asking[k]) }, { name: "Sold-status (model population)", color: seriesColor(1), values: quantiles.map(([k]) => sold[k]) }] }),
        table: () => ({ columns: ["Quantile", "For sale: listed (USD)", "Sold-status: model population (USD)"], rows: quantiles.map(([k, label]) => [label, fmt.int(asking[k]), fmt.int(sold[k])]) }) })),
      panel(variance, 100)),
    panel(stateHost),
    panel(chartFrame({ title: "Structural fields and price", subtitle: "Correlation with sold price. A rank correlation well above the linear one signals a non-linear relationship.", csvName: "correlation_with_price",
      draw: (el) => groupedBars(el, { format: (v) => v.toFixed(3), max: 1, labelWidth: "26%", valueWidth: "4rem", categories: m.correlation.with_price.map((r) => r.feature),
        series: [{ name: "Pearson (linear)", color: seriesColor(0), values: m.correlation.with_price.map((r) => r.pearson_vs_price) }, { name: "Spearman (rank)", color: seriesColor(1), values: m.correlation.with_price.map((r) => r.spearman_vs_price) }] }),
      table: () => ({ columns: ["Field", "Complete records", "Pearson", "Spearman"], rows: m.correlation.with_price.map((r) => [r.feature, fmt.int(r.n_complete), r.pearson_vs_price, r.spearman_vs_price]) }),
      note: "Negative correlations are drawn at zero length; their values are printed." })));

  get("/api/tables/21_state_profile_sold", { cached: true }).then((t) => {
    const col = (name) => t.column_names.indexOf(name);
    const states = t.data.map((r) => ({ state: r[col("state")], records: Number(r[col("records")]), median_price: Number(r[col("median_price")]),
      median_price_per_sqft: Number(r[col("median_price_per_sqft")]), median_house_size: Number(r[col("median_house_size")]) }));
    const measures = { median_price: ["Median sold price", fmt.usd], median_price_per_sqft: ["Median price per sq ft", (v) => fmt.usd(v)], records: ["Sold records", fmt.int], median_house_size: ["Median living area (sq ft)", fmt.int] };
    let measure = "median_price", all = false;
    const frame = chartFrame({ title: "Sold homes by state", subtitle: "The price-model population, state by state.", csvName: "state_profile_sold",
      controls: [select(Object.entries(measures).map(([k, [label]]) => [k, label]), measure, (v) => { measure = v; frame.redraw(); }, "Measure"),
        segmented([{ value: "top", label: "Top 12" }, { value: "all", label: `All ${states.length}` }], "top", (v) => { all = v === "all"; frame.redraw(); }, { small: true, label: "States shown" })],
      draw: (el) => bars(el, { format: measures[measure][1], labelWidth: "28%", valueWidth: "6rem",
        rows: [...states].sort((a, b) => b[measure] - a[measure]).slice(0, all ? states.length : 12).map((r) => ({ label: r.state, sub: `${fmt.int(r.records)} sold records`, value: r[measure], detail: `${measures[measure][0]} · ${fmt.int(r.records)} sold records` })) }),
      table: () => ({ columns: ["State", "Sold records", "Median price (USD)", "Median price per sq ft (USD)", "Median living area (sq ft)"],
        rows: states.map((r) => [r.state, fmt.int(r.records), fmt.int(r.median_price), fmt.num(r.median_price_per_sqft, 0), fmt.int(r.median_house_size)]) }),
      note: "Source: notebook Section 3.6, table 21." });
    clear(stateHost, frame);
  }).catch((error) => clear(stateHost, notice(error.message, { error: true })));

  // ------------------------------------------------------------------ parser
  const parserMetrics = { exact_match_pct: ["Exact match (%)", (v) => fmt.pct(v), 100], slot_F1: ["Slot F1", (v) => v.toFixed(3), 1], clarification_F1: ["Clarification F1", (v) => v.toFixed(3), 1],
    scope_accuracy_pct: ["Scope accuracy (%)", (v) => fmt.pct(v), 100], median_latency_s: ["Median latency (s)", (v) => fmt.seconds(v), null] };
  const sets = { template: { scores: m.parser.scores_shown, categories: m.parser.category_exact_match, label: `Template queries (${m.benchmark.queries})` },
    freeform: { scores: m.freeform.scores_shown, categories: m.freeform.category_exact_match, label: `Free-form queries (${m.freeform.queries})` } };
  const parsers = m.parser.scores_shown.map((r) => r.parser);
  // colour follows the parser, not its position: the rules baseline is grey and the main parser is always blue
  const others = parsers.filter((p) => p !== m.parser.main && !p.startsWith("Rules"));
  const parserColor = (p) => (p.startsWith("Rules") ? MUTED : p === m.parser.main ? seriesColor(0) : seriesColor(1 + others.indexOf(p)));
  let set = "template", metric = "exact_match_pct";
  const redrawParser = () => { parserScores.redraw(); parserCategories.redraw(); };
  const setControl = () => segmented([{ value: "template", label: "Template" }, { value: "freeform", label: "Free-form" }], set, (v) => { set = v; redrawParser(); document.querySelectorAll("[data-set-control]").forEach((c) => c.setValue(v)); }, { small: true, label: "Query set" });
  const marked = (control) => { control.dataset.setControl = ""; return control; };
  const freeformShown = m.freeform_verified.reportable && (m.freeform.scores_shown || []).length > 0;
  // the requests the researcher wrote are scored beside the free-form set (report Section 4.3)
  const researcherQueries = () => {
    const hq = m.human_queries, rows = (hq && hq.provided && hq.scores_shown) || [];
    const main = rows.find((r) => r.parser === m.parser.main), rules = rows.find((r) => r.parser.startsWith("Rules"));
    return main && rules ? `The researcher also wrote ${hq.queries} requests: the main parser read ${fmt.pct(main.exact_match_pct)} of them exactly, against ${fmt.pct(rules.exact_match_pct)} for the rules. With so few requests this describes cases rather than estimating accuracy.`
      : "No query in either set was written by a person.";
  };
  const parserScores = chartFrame({ title: "Four parsers, one benchmark", subtitle: "The rules baseline against three language-model configurations.", csvName: "parser_scores",
    controls: [...(freeformShown ? [marked(setControl())] : []), select(Object.entries(parserMetrics).map(([k, [label]]) => [k, label]), metric, (v) => { metric = v; parserScores.redraw(); }, "Metric")],
    draw: (el) => bars(el, { format: parserMetrics[metric][1], max: parserMetrics[metric][2] ?? undefined, labelWidth: "44%", valueWidth: "5rem",
      rows: sets[set].scores.map((r) => ({ label: short(r.parser), value: r[metric], emphasis: r.parser === m.parser.main, color: parserColor(r.parser), detail: `${parserMetrics[metric][0]} · ${sets[set].label}` })) }),
    table: () => ({ columns: ["Parser", "Exact match (%)", "Slot precision", "Slot recall", "Slot F1", "Clarification F1", "Scope accuracy (%)", "Median latency (s)"],
      rows: sets[set].scores.map((r) => [r.parser, r.exact_match_pct, r.slot_precision, r.slot_recall, r.slot_F1, r.clarification_F1, r.scope_accuracy_pct, r.median_latency_s ?? "–"]) }),
    note: "The rules parser makes no model call, so it has no latency to report." });
  const parserCategories = chartFrame({ title: "Exact match by kind of request", subtitle: freeformShown ? "Where each parser holds up and where it breaks, in the query set chosen." : "Where each parser holds up and where it breaks (template queries).", csvName: "parser_exact_match_by_category",
    controls: freeformShown ? [marked(setControl())] : undefined,
    draw: (el) => {
      const rows = sets[set].categories, categories = [...new Set(rows.map((r) => r.category))];
      groupedBars(el, { format: (v) => fmt.pct(v, 0), max: 100, labelWidth: "30%", valueWidth: "3.5rem", categories: categories.map((c) => `${c} (${rows.find((r) => r.category === c).queries})`),
        series: parsers.map((p) => ({ name: short(p), color: parserColor(p), values: categories.map((c) => { const hit = rows.find((r) => r.parser === p && r.category === c); return hit ? hit.exact_match * 100 : null; }) })) });
    },
    table: () => ({ columns: ["Parser", "Category", "Queries", "Exact match (%)"], rows: sets[set].categories.map((r) => [r.parser, r.category, r.queries, fmt.num(r.exact_match * 100, 1)]) }) });
  section("parser", "Intent parser · RO2", `A strict schema is worth ${Math.round(m.parser.schema_effect_exact_match[0] * 100)} points of exact match.`,
    `${m.parser.llm_vs_rules_reading[0].toUpperCase()}${m.parser.llm_vs_rules_reading.slice(1)} on template queries, and ${m.parser.schema_reading}. ${freeformShown ? `On the ${m.freeform.queries} free-form queries ${m.freeform.llm_vs_rules_reading}; switch the query set to see them.` : `Free-form scores are not shown: ${m.freeform_verified.verified} of ${m.freeform_verified.total} label sets are verified so far.`}`,
    panel(parserScores), panel(parserCategories),
    h("div", { class: "reveal" }, notice(`The template benchmark is generated, with gold answers known by construction. The free-form set was ${m.freeform.source}. ${researcherQueries()}`)));

  // ------------------------------------------------------------------ ranking
  const PROPOSED = "Proposed (this study)", rk = m.ranking, sd = Object.fromEntries(rk.std.map((r) => [r.method, r]));
  const flagRule = m.ro1_extra.confidence_flag_rule;
  const rankMetrics = { ndcg_at_10: ["NDCG@10", (v) => v.toFixed(3), 1], precision_at_10: ["Precision@10", (v) => v.toFixed(3), 1], mrr: ["MRR", (v) => v.toFixed(3), 1],
    distinct_zip_codes: ["Distinct ZIP codes in the top ten", (v) => fmt.num(v, 1), 10], flagged_estimate_pct: ["Low-confidence estimates (%)", (v) => fmt.pct(v), null],
    constraint_satisfaction: ["Constraint satisfaction", (v) => fmt.pct(v * 100, 0), 1] };
  let rankMetric = "ndcg_at_10";
  const rankChart = chartFrame({ title: "Seven ways to order the same candidates", subtitle: `${rk.requests} requests from ${rk.personas} simulated buyers; mean across buyers. Relevance from ${rk.relevance}.`, csvName: "ranking_scores",
    controls: [select(Object.entries(rankMetrics).map(([k, [label]]) => [k, label]), rankMetric, (v) => { rankMetric = v; rankChart.redraw(); }, "Metric")],
    draw: (el) => bars(el, { format: rankMetrics[rankMetric][1], max: rankMetrics[rankMetric][2] ?? undefined, labelWidth: "46%", valueWidth: "4.5rem",
      rows: rk.mean.map((r) => ({ label: r.method, value: r[rankMetric], emphasis: r.method === PROPOSED, color: r.method === PROPOSED ? seriesColor(0) : MUTED,
        detail: `${rankMetrics[rankMetric][0]} · SD ${rankMetrics[rankMetric][1](sd[r.method][rankMetric])} across buyers` })) }),
    table: () => ({ columns: ["Method", "NDCG@10", "SD", "Precision@10", "MRR", "Constraint satisfaction", "Distinct ZIP codes", "Low-confidence estimates (%)"],
      rows: rk.mean.map((r) => [r.method, r.ndcg_at_10.toFixed(3), sd[r.method].ndcg_at_10.toFixed(3), r.precision_at_10.toFixed(3), r.mrr.toFixed(3), r.constraint_satisfaction.toFixed(2), fmt.num(r.distinct_zip_codes, 1), fmt.num(r.flagged_estimate_pct, 1)]) }),
    note: `A low-confidence estimate is one below ${fmt.usd(flagRule.low_proxy_below)}, one without a living area, or one in a ZIP code with fewer than ${flagRule.min_sold_records_in_zip} sold training records; such listings get no price reward. Content-based similarity applies no budget or room filter.` });
  const sens = m.sensitivity, rkMean = Object.fromEntries(rk.mean.map((r) => [r.method, r]));
  const proposedRow = rkMean[PROPOSED], noCapRow = rkMean["Proposed, no per-ZIP cap"];
  const capCosts = Boolean(noCapRow) && noCapRow.ndcg_at_10 > proposedRow.ndcg_at_10;
  section("ranking", "Recommendation · RO3", capCosts ? "Every listing meets the request; the per-ZIP cap trades some relevance for more localities." : "Every listing meets the request; the margin over the best baseline is not yet confirmed.",
    `${capCosts ? `Without the per-ZIP cap NDCG@10 was ${noCapRow.ndcg_at_10.toFixed(3)}, the highest, but each list spanned ${fmt.num(noCapRow.distinct_zip_codes, 1)} ZIP codes; with a cap of two the proposed ranker scored ${proposedRow.ndcg_at_10.toFixed(3)} across ${fmt.num(proposedRow.distinct_zip_codes, 1)}. ` : ""}${rk.proposed_vs_best_reading[0].toUpperCase()}${rk.proposed_vs_best_reading.slice(1)} against ${rk.best_baseline.toLowerCase()}; ${rk.proposed_vs_base_reading}. Across eleven weight sets NDCG@10 ranged from ${sens.ndcg_range_cap2[0].toFixed(3)} to ${sens.ndcg_range_cap2[1].toFixed(3)}; ${sens.declared_vs_best_reading}.`,
    panel(rankChart),
    h("div", { class: "reveal" }, h("h3", { class: "panel__title", style: { marginBottom: "16px" } }, "What the per-ZIP cap changes (declared weights)"),
      dataTable({ dense: true, columns: [{ key: "cap", label: "Listings allowed per ZIP code" }, { key: "ndcg_at_10", label: "NDCG@10", numeric: true, format: (v) => v.toFixed(3) },
        { key: "precision_at_10", label: "Precision@10", numeric: true, format: (v) => v.toFixed(3) }, { key: "distinct_zip_codes", label: "Distinct ZIP codes", numeric: true, format: (v) => fmt.num(v, 1) },
        { key: "constraint_satisfaction", label: "Constraint satisfaction", numeric: true, format: (v) => v.toFixed(2) }],
      rows: sens.declared_by_cap, caption: "No cap gives the highest NDCG@10 and the fewest ZIP codes; a cap of two shows a buyer several localities without the larger relevance loss of a cap of one. Source: notebook Section 7.6." })),
    h("div", { class: "reveal" }, notice(`Relevance comes from an independent rule that reads only each buyer's requirements and the raw listing attributes, never the ranker's components or weights. ${m.human_relevance?.provided ? `The author graded a sample of ${m.human_relevance.labelled} proposed listings: ${fmt.pct(m.human_relevance.exact_agreement_pct, 0)} matched the rule's grade exactly and ${fmt.pct(m.human_relevance.within_one_pct, 0)} within one grade (weighted kappa ${m.human_relevance.weighted_kappa.toFixed(2)}), so the rule is a reproducible proxy, not a substitute for buyers' judgement.` : "A sample of 100 listings is set aside for labels by people."}`)));

  // ------------------------------------------------------------------ explanation
  const ex = m.explanations, au = m.explanation_auto;
  section("explanation", "Grounded explanation · RO4", `Grounding lifts the share of explanations that pass the evidence check to ${fmt.pct(au.rows.find((r) => r.variant === "Grounded LLM").faithful_pct, 0)}.`,
    `${ex.recommendations} recommendations were explained three ways by ${ex.writer_model}. The primary measure is a deterministic check of every number, room count, direction and low-confidence note against the evidence object; as a supplement, ${fmt.int(ex.claims_judged)} atomic claims were judged by ${ex.judge_model}.`,
    h("div", { class: "grid-2" },
      panel(chartFrame({ title: "Explanations passing the deterministic check", subtitle: "Share of the explanations whose every checked statement matches the evidence.", csvName: "explanation_auto_faithfulness",
        draw: (el) => bars(el, { format: (v) => fmt.pct(v, 0), max: 100, labelWidth: "36%", valueWidth: "4rem",
          rows: au.rows.map((r) => ({ label: r.variant, sub: `${r.hallucination_phrases} unsupported phrases`, value: r.faithful_pct, color: r.variant === "Ungrounded LLM" ? "var(--diverge-neg)" : seriesColor(0) })) }),
        table: () => ({ columns: ["Variant", "Explanations", "Pass (%)", "Numbers not in evidence", "Wrong room counts", "Missing low-confidence note", "Unsupported phrases"],
          rows: au.rows.map((r) => [r.variant, r.explanations, r.faithful_pct, r.numbers_not_in_evidence, r.wrong_room_counts, r.missing_low_confidence_note, r.hallucination_phrases]) }) })),
      panel(chartFrame({ title: "Unsupported claims (LLM judge, supplement)", subtitle: "Share of factual claims the evidence object does not support.", csvName: "explanation_faithfulness",
        draw: (el) => bars(el, { format: (v) => fmt.pct(v), max: 100, labelWidth: "36%", valueWidth: "4rem",
          rows: ex.scores_shown.map((r) => ({ label: r.variant, sub: `${r.unsupported_claims} of ${r.factual_claims} claims`, value: r.unsupported_claim_rate_pct, color: r.variant === "Ungrounded LLM" ? "var(--diverge-neg)" : seriesColor(0) })) }),
        table: () => ({ columns: ["Variant", "Explanations", "Mean words", "Factual claims", "Unsupported claims", "Unsupported rate (%)", "Explanations with an unsupported claim (%)"],
          rows: ex.scores_shown.map((r) => [r.variant, r.explanations, r.mean_words, r.factual_claims, r.unsupported_claims, r.unsupported_claim_rate_pct, r.explanations_with_an_unsupported_claim_pct]) }) }), 100)),
    panel(h("div", { class: "stack" }, h("h3", { class: "chart__title" }, "What the explanation is allowed to say"),
      h("p", { class: "caption" }, "One evidence object from the notebook. The grounded writer receives this and nothing else."),
      h("pre", { class: "code-block", tabindex: 0 }, JSON.stringify(ex.example_evidence, null, 2)))),
    h("div", { class: "reveal" }, notice(m.human_ratings?.provided
      ? `The author rated all ${m.human_ratings.author_rated} grounded explanations on clarity, usefulness, faithfulness and hallucination, twice: mean faithfulness was ${m.human_ratings.author_means.faithfulness.toFixed(2)} in the first round and ${m.human_ratings.round2_means.faithfulness.toFixed(2)} in the second, which showed the full evidence object. These are repeated assessments by one person, not independent ratings; no second rater took part, so inter-rater reliability is not established and the LLM judge stands only as a supplement.`
      : "Clarity and usefulness will be rated by the author and a second rater, independently and blind, with agreement measured by weighted kappa. Those ratings are not yet collected, so the LLM judge stands only as a supplement.")));

  // ------------------------------------------------------------------ prototype
  const p = m.prototype, stages = p.stages_shown.filter((r) => /^\d/.test(r.stage));
  section("prototype", "Running prototype", `${fmt.num(p.llm_share_of_median_pct, 0)}% of the waiting time is the language model.`,
    `Measured on ${p.measured_on} against the running prototype application: ${p.queries} requests with real language-model calls, all answered, median ${fmt.seconds(p.stages_shown[0].median_s)} end to end. The app returned the same lists as the notebook in ${p.parity_identical_lists} of ${p.parity_compared} comparisons.`,
    h("div", { class: "grid-2" },
      panel(chartFrame({ title: "Median time per stage", subtitle: "One user at a time, in seconds.", csvName: "prototype_response_time",
        draw: (el) => bars(el, { format: fmt.seconds, labelWidth: "50%", valueWidth: "4rem", rows: stages.map((r) => ({ label: r.stage.replace(/^\d+\.\s*/, ""), value: r.median_s, detail: `p95 ${fmt.seconds(r.p95_s)} · max ${fmt.seconds(r.max_s)}`, color: /LLM/.test(r.stage) ? seriesColor(0) : MUTED })) }),
        table: () => ({ columns: ["Stage", "Median (s)", "p95 (s)", "Max (s)"], rows: p.stages_shown.map((r) => [r.stage, r.median_s, r.p95_s, r.max_s]) }),
        note: "Blue bars are language-model calls." })),
      panel(h("div", { class: "stack" }, h("h3", { class: "chart__title" }, "One user and five at once"),
        dataTable({ dense: true, columns: [{ key: "setting", label: "Setting" }, { key: "requests", label: "Requests", numeric: true }, { key: "median_s", label: "Median (s)", numeric: true },
          { key: "p95_s", label: "p95 (s)", numeric: true }, { key: "requests_per_minute", label: "Requests per minute", numeric: true }], rows: p.concurrency.rows_shown }),
        h("p", { class: "chart__note" }, `Embedded ${p.database} on one machine; not a production load test.`)), 100)));

  // ------------------------------------------------------------------ figures
  const gallery = h("div", { class: "gallery" }, loading("Loading figures"));
  section("figures", "Notebook figures", "The original charts, as the notebook drew them.", "Open a figure to see it at full size or download the PNG.", gallery);
  get("/api/figures", { cached: true }).then((figures) => {
    const dialog = lightbox(figures);
    root.append(dialog);
    clear(gallery, figures.map((f, i) => h("button", { class: "gallery__item reveal", type: "button", style: { "--delay": `${(i % 3) * 60}ms` }, onclick: () => dialog.openAt(i) },
      h("span", { class: "gallery__frame" }, h("img", { src: `/api/figures/${f.name}?w=640`, alt: f.caption, loading: "lazy", decoding: "async", width: 640, height: 400 })),
      h("span", { class: "gallery__caption" }, h("span", { class: "micro" }, `Section ${f.section}`), f.caption))));
    reveal(gallery);
  }).catch((error) => clear(gallery, notice(error.message, { error: true })));

  // ------------------------------------------------------------------ tables
  const browser = h("div", { class: "table-browser" }, loading("Loading tables"));
  section("tables", "Result tables", "Every table the notebook wrote.", "Pick a table to read, sort or download it.", h("div", { class: "reveal" }, browser));
  get("/api/tables", { cached: true }).then((tables) => tableBrowser(browser, tables)).catch((error) => clear(browser, notice(error.message, { error: true })));

  // ------------------------------------------------------------------ method
  const detail = (title, ...body) => h("details", { class: "details" }, h("summary", null, title), h("div", { class: "details__body prose" }, ...body));
  const list = (...items) => h("ul", null, items.map((t) => h("li", null, t)));
  section("method", "Methodology", "The controls that hold in every cell.", null, h("div", { class: "reveal" },
    detail("Listed prices and sold-status prices are never pooled", h("p", null, "Only sold-status records (2021 to 2022) train and test the price model. For-sale records keep their listed price, whose observation date is unknown, and serve as the recommendation inventory. The model's output for a listing is a sold-status proxy: an estimate, not a market value, and a listing below it is not a bargain.")),
    detail("Validation that cannot leak", list(
      `${fmt.int(m.validation.test_zips)} ZIP codes (${m.validation.test_size * 100}% of them) are held out and opened once, after model selection.`,
      `The other ${fmt.int(m.validation.dev_zips)} ZIP codes form ${m.validation.outer_folds} grouped folds; hyperparameters are searched on ${m.validation.inner_folds} inner folds inside each.`,
      `Relisted properties share a group, and every split is by ZIP code: ${m.validation.zip_overlap_dev_test} ZIP codes and ${m.validation.property_groups_crossing_any_boundary} property groups cross a boundary.`,
      "Imputation medians, locality aggregates, scaling and the smearing factor are fitted on the training part of each fold only.")),
    detail("How records are cleaned", list("A missing or non-positive price removes the row; a target is never imputed, capped or winsorised.",
      "Impossible bedroom, bathroom, size or lot values are set to missing and the row is kept.",
      `Sold prices below ${fmt.usd(m.extreme_prices.band[0])} or above ${fmt.usd(m.extreme_prices.band[1])} are flagged and left out of the price-model population only; the rule was fixed before any model was fitted.`,
      "Missing structural fields are kept and imputed later, inside each training fold.")),
    detail("How a model is selected", h("p", null, `The primary metric is grouped-fold RMSE in US dollars. Added complexity is kept only when a paired bootstrap confirms a lower error than every simpler configuration. Outcome: ${m.final.selection_reason}.`),
      h("p", null, `Tuning used ${m.tuning_protocol.method} on ${fmt.int(m.tuning_protocol.rows_per_search)} rows per search. ${m.final.tuned ? "The tuned settings were selected." : `It did not confirm an improvement for ${m.final.model}, so the untuned settings were kept.`}`)),
    detail("What is real and what is simulated", list("Language-model calls are real, at temperature 0 with pinned model snapshots, and every response is cached on disk.",
      "The main query benchmark is generated from templates; the free-form set was drafted by an AI assistant, and the researcher checked every gold label.",
      "Ranking relevance comes from an independent rule over simulated personas, never from the ranker's own components. Explanations are checked deterministically against their evidence; an LLM judge is a supplement only.",
      ["human_queries", "human_relevance", "human_claims", "human_ratings"].some((k) => m[k]?.provided) ? "Labels from the researcher, the only human rater, were entered for this run; the open-items list on the overview gives the status of each." : "No human rater has labelled anything yet; the labelling sheets and the labelling app are ready.")),
    detail("Limits of the data", list("The dataset has no property-type field, so a requested type is parsed but cannot be enforced.",
      `Sold dates span about ${m.sold_date_span_months_p01_p99} months of 2021 and 2022, and listings have no observation date, so drift over years cannot be tested and no price is current.`,
      "Locations are ZIP-code centroids from the Census gazetteer, not street addresses, so every distance is an approximate ZIP-level distance."))));

  // ------------------------------------------------------------------ sub-navigation
  const sections = [...root.querySelectorAll("section[data-id]")];
  const setCurrent = (id) => links.forEach((a) => { if (a.dataset.id === id) a.setAttribute("aria-current", "true"); else a.removeAttribute("aria-current"); });
  const spy = new IntersectionObserver((entries) => {
    const visible = entries.filter((e) => e.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top)[0];
    if (visible) setCurrent(visible.target.dataset.id);
  }, { rootMargin: "-120px 0px -60% 0px" });
  sections.forEach((el) => spy.observe(el));
  setCurrent("data");
  const scrollToSection = (id) => {
    const target = root.querySelector(`#s-${CSS.escape(id)}`);
    if (!target) return;
    const smooth = !matchMedia("(prefers-reduced-motion: reduce)").matches;
    window.scrollTo({ top: target.getBoundingClientRect().top + window.scrollY - 100, behavior: smooth ? "smooth" : "auto" });
  };
  return { onSub: (sub) => sub && scrollToSection(sub), cleanup: () => spy.disconnect() };
}

function lightbox(figures) {
  let index = 0;
  const image = h("img", { alt: "" }), caption = h("p"), original = h("a", { class: "button button--quiet button--sm" }, "Download PNG");
  const dialog = h("dialog", { class: "lightbox", "aria-label": "Notebook figure" });
  const show = (i) => {
    index = (i + figures.length) % figures.length;
    const f = figures[index];
    image.src = `/api/figures/${f.name}?w=1600`; image.alt = f.caption;
    caption.textContent = `${f.caption} · figure ${index + 1} of ${figures.length}`;
    original.href = `/api/figures/${f.name}?original=true`;
  };
  dialog.append(h("div", { class: "lightbox__card" }, h("div", { class: "lightbox__image" }, image), h("div", { class: "lightbox__bar" }, caption,
    h("div", { class: "chips" },
      h("button", { class: "button button--quiet button--sm", type: "button", onclick: () => show(index - 1) }, "Previous"),
      h("button", { class: "button button--quiet button--sm", type: "button", onclick: () => show(index + 1) }, "Next"),
      original,
      h("button", { class: "button button--sm", type: "button", onclick: () => dialog.close() }, "Close")))));
  dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); });
  dialog.addEventListener("keydown", (e) => { if (e.key === "ArrowRight") show(index + 1); if (e.key === "ArrowLeft") show(index - 1); });
  dialog.openAt = (i) => { show(i); dialog.showModal(); };   // `open` is the dialog's own boolean property
  return dialog;
}

function tableBrowser(host, tables) {
  const sections = [...new Set(tables.map((t) => t.section))].sort((a, b) => parseInt(a, 10) - parseInt(b, 10));
  const view = h("div", { class: "table-browser__view" });
  const picker = h("select", { class: "select", "aria-label": "Notebook table" }, sections.map((sec) => h("optgroup", { label: sec },
    tables.filter((t) => t.section === sec).map((t) => h("option", { value: t.name }, `${t.name.split("_")[0]} · ${t.title}`)))));
  const open = async (name) => {
    view.classList.add("is-refreshing");
    try {
      const t = await get(`/api/tables/${name}`, { cached: true });
      const numeric = t.column_names.map((_, i) => t.data.length > 0 && t.data.every((r) => r[i] === "" || (!Number.isNaN(Number(r[i])) && r[i].trim() !== "")));
      const show = (v, isNum) => {
        if (v === "") return "–";
        if (!isNum) return v;
        const n = Number(v);
        return Number.isInteger(n) ? fmt.int(n) : Math.abs(n) >= 1000 ? fmt.num(n, 0) : fmt.num(n, 3).replace(/\.?0+$/, "");
      };
      clear(view,
        h("div", { class: "table-browser__head" },
          h("div", null, h("h3", { class: "panel__title" }, t.title), h("p", { class: "caption" }, `Notebook section ${t.section} · ${fmt.int(t.rows)} rows · ${t.columns} columns${t.truncated ? ` · first ${fmt.int(t.data.length)} rows shown` : ""}`)),
          h("a", { class: "button button--quiet button--sm", href: `/api/tables/${t.name}?format=csv`, download: `${t.name}.csv` }, "Download CSV")),
        dataTable({ dense: true, columns: t.column_names.map((c, i) => ({ key: String(i), label: c, numeric: numeric[i], format: (v) => show(v, numeric[i]) })),
          rows: t.data.map((r) => Object.fromEntries(r.map((v, i) => [String(i), v]))) }));
    } catch (error) {
      clear(view, notice(error.message, { error: true }));
    }
    view.classList.remove("is-refreshing");
  };
  picker.addEventListener("change", () => open(picker.value));
  picker.value = "41_held_out_test_results";
  clear(host, h("div", { class: "field", style: { maxWidth: "460px", marginBottom: "24px" } }, h("label", { for: "table-picker" }, `Table (${tables.length} available)`), Object.assign(picker, { id: "table-picker" })), view);
  open(picker.value);
}
