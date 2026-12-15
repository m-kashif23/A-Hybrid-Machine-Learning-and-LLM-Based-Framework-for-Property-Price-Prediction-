// Overview: the project told as one story, from the data to what still needs people.
// Every number on this page is read from /api/overview, which copies it from the notebook's manifest.

import { h, clear, fmt, countUp, segmented, loading, notice } from "../lib/dom.js";
import { get } from "../lib/api.js";
import { bars, groupedBars, chartFrame, showTip, hideTip, MUTED } from "../lib/charts.js";

const mainParser = (rows) => rows.find((r) => r.parser.includes("4.1-2025") && !r.parser.includes("mini"));

export default async function render(root, ctx) {
  const o = await get("/api/overview", { cached: true });
  const test = o.model.test;
  const cleanups = [];
  // the searchable inventory is the cleaned for-sale records less those priced outside the plausible band
  const outside = o.records.for_sale_outside_band;
  const reconciles = Boolean(outside) && o.records.for_sale - outside.total === o.records.inventory;
  const bandText = reconciles ? `${fmt.usd(outside.band[0])} to ${fmt.usd(outside.band[1])}` : "";

  // ------------------------------------------------------------------ hero
  const mapHost = h("div", { class: "hero-map reveal", style: { "--delay": "160ms" } }, loading("Drawing the inventory"));
  root.append(h("section", { class: "hero" }, h("div", { class: "container" },
    h("div", { class: "hero__copy" },
      h("p", { class: "eyebrow reveal" }, "WQD7025 research project · Universiti Malaya"),
      h("h1", { class: "display-2 reveal" }, "A Hybrid Machine Learning and LLM-Based Framework for Property Price Prediction and Locality Recommendation"),
      h("p", { class: "lead reveal", style: { "--delay": "60ms" } }, "Recommendations that show their evidence."),
      h("p", { class: "lead reveal", style: { "--delay": "80ms" } },
        `Groundwork reads a home request in plain English, searches ${fmt.int(o.records.inventory)} for-sale listings${reconciles ? ` priced from ${bandText}` : ""}, and explains its first pick using only facts it can point to. CatBoost estimates the prices; the language model only reads the request and writes the explanation. One research notebook built it and measured it.`),
      h("p", { class: "hero__links reveal", style: { "--delay": "140ms" } },
        h("a", { class: "link-arrow", href: "#/search" }, "Try the search"),
        h("a", { class: "link-arrow", href: "#/insights" }, "Read the findings")),
      h("p", { class: "caption reveal", style: { "--delay": "180ms" } }, "Prices are based on 2021–2022 sold-status records (a proxy, not verified transaction prices) and listings with unknown observation dates. They do not reflect current market prices or current availability.")),
    mapHost)));
  ctx.ready.then(() => drawMap(mapHost, cleanups)).catch(() => clear(mapHost, notice("The price map needs the inventory, which could not be loaded.", { error: true })));

  // ------------------------------------------------------------------ headline numbers
  const stat = (target, format, label) => {
    const value = h("div", { class: "stat__value" });
    countUp(value, target, format);
    return h("div", { class: "stat" }, value, h("p", { class: "stat__label" }, label));
  };
  const statsRow = h("div", { class: reconciles ? "stats stats--five reveal" : "stats reveal" });
  const inventoryNote = reconciles
    ? h("p", { class: "caption reveal", style: { marginTop: "24px" } }, `The searchable inventory is the ${fmt.int(o.records.for_sale)} for-sale records kept after cleaning, less ${fmt.int(outside.total)} whose listed price lies outside ${bandText} (${fmt.int(outside.below)} below, ${fmt.int(outside.above)} above), the band also applied to sold-status prices.`)
    : null;
  root.append(h("section", { class: "section section--tight" }, h("div", { class: "container" }, statsRow, inventoryNote)));
  statsRow.append(
    stat(o.records.raw, fmt.int, "listing records profiled, from one public dataset"),
    ...(reconciles ? [stat(o.records.for_sale, fmt.int, "for-sale records kept after cleaning")] : []),
    stat(o.records.inventory, fmt.int, reconciles ? `searchable for-sale listings, priced ${bandText}` : "homes for sale in the searchable inventory"),
    stat(test.R2, (v) => v.toFixed(3), `R² on ${fmt.int(o.model.test_zips)} ZIP codes the price model never saw`),
    stat(test.MdAPE, (v) => `${v.toFixed(1)}%`, "typical error of a price estimate (median absolute percentage error)"));

  // ------------------------------------------------------------------ RO1 price model
  const levels = chartFrame({
    title: "Error on unseen ZIP codes",
    subtitle: "Held-out test RMSE in US dollars. Lower is better.",
    csvName: "test_rmse_three_levels",
    draw: (el) => bars(el, { format: fmt.usd, labelWidth: "38%", valueWidth: "6rem", rows: [
      { label: "Global median", sub: "one number for every home", value: o.model.test_global_median.RMSE, color: MUTED },
      { label: "Locality median", sub: "the area's typical sold price", value: o.model.test_locality_median.RMSE, color: MUTED },
      { label: o.model.name, sub: "the selected model", value: test.RMSE, emphasis: true },
    ] }),
    table: () => ({ columns: ["Predictor", "Test RMSE (USD)", "Test MAE (USD)", "R²"], rows: [
      ["Global median", fmt.int(o.model.test_global_median.RMSE), fmt.int(o.model.test_global_median.MAE), o.model.test_global_median.R2.toFixed(3)],
      ["Locality median", fmt.int(o.model.test_locality_median.RMSE), fmt.int(o.model.test_locality_median.MAE), o.model.test_locality_median.R2.toFixed(3)],
      [o.model.name, fmt.int(test.RMSE), fmt.int(test.MAE), test.R2.toFixed(3)]] }),
  });
  root.append(h("section", { class: "section" }, h("div", { class: "container split" },
    h("div", { class: "stack reveal" },
      h("p", { class: "eyebrow" }, "Price model"),
      h("h2", { class: "display-2" }, "It prices homes in ZIP codes it has never seen."),
      h("p", { class: "lead" }, `${o.model.name} learned from sold homes only, then was tested once on ${fmt.int(o.model.test_records)} sales in ZIP codes held back from training. Its typical miss is ${fmt.usd(test.MdAE)}, and it cuts the locality median's error by ${fmt.num((1 - test.RMSE / o.model.test_locality_median.RMSE) * 100, 0)}%. With whole states held out, R² falls from ${o.model.transfer.zip.R2.toFixed(3)} to ${o.model.transfer.state.R2.toFixed(3)}, so estimates in segments with a high error, or in ZIP codes with fewer than ${o.model.flag_rule.min_sold_records_in_zip} sold training records, carry a low-confidence flag.`),
      h("p", null, h("a", { class: "link-arrow link-arrow--sm", href: "#/model" }, "See how it was chosen"))),
    h("div", { class: "panel reveal", style: { "--delay": "120ms" } }, levels))));

  // ------------------------------------------------------------------ RO2 intent parser
  const tpl = mainParser(o.parser.template), rulesT = o.parser.template[0], fv = o.parser.freeform_verified;
  const ofParser = (rows, rules) => (rows || []).find((r) => (rules ? r.parser.startsWith("Rules") : r.parser === o.parser.main));
  const ffMain = ofParser(o.parser.freeform_scores), ffRules = ofParser(o.parser.freeform_scores, true);
  const rq = o.parser.researcher_queries, rqMain = rq && ofParser(rq.scores), rqRules = rq && ofParser(rq.scores, true);
  const parserNote = (fv.reportable && ffMain && ffRules
    ? `On the ${o.parser.freeform_queries} free-form queries, drafted by an AI assistant with every label checked by the researcher, exact match was ${fmt.pct(ffMain.exact_match_pct)} against ${fmt.pct(ffRules.exact_match_pct)} for the rules.`
    : `Of the ${o.parser.freeform_queries} free-form queries, drafted by an AI assistant, ${fv.verified} have labels verified by the researcher, so no free-form accuracy is reported yet.`)
    + (rqMain && rqRules ? ` On the ${rq.queries} requests the researcher wrote it was ${fmt.pct(rqMain.exact_match_pct)} against ${fmt.pct(rqRules.exact_match_pct)}.` : "");
  const parserChart = chartFrame({
    title: "Requests read exactly right",
    subtitle: `Share of the ${o.parser.queries} template-generated queries where every field matched the expected answer.`,
    csvName: "parser_exact_match",
    note: parserNote,
    draw: (el) => bars(el, { format: (v) => fmt.pct(v), max: 100, labelWidth: "42%", valueWidth: "4rem", rows: [
      { label: "Rules (regular expressions)", value: rulesT.exact_match_pct, color: MUTED },
      { label: "Language model, strict schema", value: tpl.exact_match_pct, emphasis: true }] }),
    table: () => ({ columns: ["Parser", "Exact match (%)", "Slot F1"], rows: [
      [rulesT.parser, fmt.pct(rulesT.exact_match_pct), rulesT.slot_F1.toFixed(3)], [tpl.parser, fmt.pct(tpl.exact_match_pct), tpl.slot_F1.toFixed(3)]] }),
  });
  root.append(h("section", { class: "section band" }, h("div", { class: "container split split--wide-first" },
    h("div", { class: "panel reveal" }, parserChart),
    h("div", { class: "stack reveal", style: { "--delay": "120ms" } },
      h("p", { class: "eyebrow" }, "Intent parser"),
      h("h2", { class: "display-2" }, "Plain English in. Checked fields out."),
      h("p", { class: "lead" }, `A language model turns “three bedrooms under $450k near downtown Houston” into typed fields that a strict schema validates. It never estimates a price, and it asks for a location when none is given.`),
      h("p", null, h("a", { class: "link-arrow link-arrow--sm", href: "#/insights/parser" }, "Parser results by query type"))))));

  // ------------------------------------------------------------------ RO3 ranking
  const rk = o.ranking, prop = rk.proposed, PROPOSED = "Proposed (this study)";
  const SHORT = { "Random within hard constraints": "Random (within constraints)", "Price only (cheapest within budget)": "Cheapest within budget",
    "Nearest only": "Nearest", "Content-based similarity (no constraints)": "Content-based (no constraints)",
    "Proposed, base weights (no intent profile)": "Proposed, no intent profiles", "Proposed, no per-ZIP cap": "Proposed, no per-ZIP cap", [PROPOSED]: PROPOSED };
  const methodChart = chartFrame({
    title: "NDCG@10 of each method",
    subtitle: `Mean over ${rk.personas} simulated buyers (${rk.requests} requests). Higher is better.`,
    csvName: "ranking_ndcg",
    draw: (el) => bars(el, { format: (v) => v.toFixed(3), max: 1, labelWidth: "46%", valueWidth: "3.5rem",
      rows: rk.methods.map((r) => ({ label: SHORT[r.method] || r.method, value: r.ndcg_at_10, emphasis: r.method === PROPOSED,
        color: r.method === PROPOSED ? "var(--series-1)" : MUTED, detail: `${fmt.num(r.distinct_zip_codes, 1)} ZIP codes in the top ten` })) }),
    table: () => ({ columns: ["Method", "NDCG@10", "Precision@10", "Constraint satisfaction", "Distinct ZIP codes", "Low-confidence estimates (%)"],
      rows: rk.methods.map((r) => [r.method, r.ndcg_at_10.toFixed(3), r.precision_at_10.toFixed(3), r.constraint_satisfaction.toFixed(2), fmt.num(r.distinct_zip_codes, 1), fmt.num(r.flagged_estimate_pct, 1)]) }),
  });
  const ahead = prop.ndcg_at_10 > rk.best.ndcg_at_10, confirmed = !/noise|cannot be distinguished/.test(rk.reading);
  const noCap = rk.no_cap, capCosts = Boolean(noCap) && noCap.ndcg_at_10 > prop.ndcg_at_10;
  const relLabels = o.researcher_labels && o.researcher_labels.relevance;
  root.append(h("section", { class: "section band--inverse" }, h("div", { class: "container split" },
    h("div", { class: "stack reveal" },
      h("p", { class: "eyebrow" }, "Ranking"),
      h("h2", { class: "display-2" }, capCosts ? "More localities for a little relevance." : ahead ? (confirmed ? "Ahead of every baseline." : "Ahead on average. Not yet a confirmed margin.") : `${SHORT[rk.best_baseline] || rk.best_baseline} scored higher. We report it.`),
      h("p", { class: "lead" }, `On ${rk.requests} requests the proposed ranker scored ${prop.ndcg_at_10.toFixed(3)} with at most two listings per ZIP code, and each list spanned ${fmt.num(prop.distinct_zip_codes, 1)} ZIP codes on average.${capCosts ? ` Without that cap it scored ${noCap.ndcg_at_10.toFixed(3)}, the highest of all, but spanned only ${fmt.num(noCap.distinct_zip_codes, 1)} ZIP codes: the cap trades some relevance for locality diversity.` : ""} Against the strongest baseline (${rk.best_baseline.toLowerCase()}, ${rk.best.ndcg_at_10.toFixed(3)}), ${rk.reading}. Every listing it returned met the request, and listings with a low-confidence estimate made up ${fmt.num(prop.flagged_estimate_pct, 1)}% of them.`),
      h("p", { class: "caption" }, `Relevance comes from ${rk.relevance}. ${relLabels ? `The author also graded ${relLabels.labelled} of the proposed listings: ${fmt.pct(relLabels.exact_agreement_pct, 0)} matched the rule's grade exactly and ${fmt.pct(relLabels.within_one_pct, 0)} within one grade (weighted kappa ${relLabels.weighted_kappa.toFixed(2)}), so the rule is a proxy, not a buyer's judgement.` : "No person has judged these lists yet."}`),
      h("p", null, h("a", { class: "link-arrow link-arrow--sm", href: "#/insights/ranking" }, "All seven methods and the weight sensitivity"))),
    h("div", { class: "panel reveal", style: { "--delay": "120ms" } }, methodChart))));

  // ------------------------------------------------------------------ RO4 explanations
  const ex = o.explanations, ratings = o.researcher_labels && o.researcher_labels.ratings;
  const quote = h("blockquote", { class: "explain__text" });
  const meta = h("p", { class: "caption" });
  const pick = (name) => {
    const a = ex.auto.find((v) => v.variant === name), j = ex.judge.find((v) => v.variant === name);
    quote.textContent = ex.texts[name];
    quote.classList.remove("is-swapping");
    void quote.offsetWidth;
    quote.classList.add("is-swapping");
    meta.textContent = `${name}: ${fmt.pct(a.faithful_pct, 0)} of ${a.explanations} explanations pass the deterministic check; the LLM judge found ${j.unsupported_claims} of ${j.factual_claims} claims unsupported.`;
  };
  root.append(h("section", { class: "section" }, h("div", { class: "container container--narrow" }, h("div", { class: "stack-lg reveal" },
    h("div", { class: "stack" },
      h("p", { class: "eyebrow" }, "Explanation"),
      h("h2", { class: "display-2" }, `Grounding raised the share of explanations that pass the evidence check from ${fmt.pct(ex.ungrounded.faithful_pct, 0)} to ${fmt.pct(ex.grounded.faithful_pct, 0)}.`),
      h("p", { class: "lead" }, "The same listing, explained three ways. The grounded version may only use the facts in its evidence object; the ungrounded one sees a one-line summary and fills the gaps itself.")),
    h("div", { class: "explain panel" },
      segmented(ex.auto.map((v) => ({ value: v.variant, label: v.variant })), "Grounded LLM", pick, { label: "Explanation variant" }),
      quote, meta),
    h("p", { class: "caption" }, `The deterministic check compares every number, room count, direction and low-confidence note with the evidence object. The LLM judge is a supplement only. ${ratings ? `The author rated all ${ratings.author_rated} grounded explanations twice, with mean faithfulness ${ratings.author_means.faithfulness.toFixed(2)} in the first round and ${ratings.round2_means.faithfulness.toFixed(2)} in the second, which showed the full evidence; no second rater took part.` : "Ratings by people are not yet collected."}`)))));
  pick("Grounded LLM");

  // ------------------------------------------------------------------ what still needs people
  root.append(h("section", { class: "section band" }, h("div", { class: "container split" },
    h("div", { class: "stack reveal" },
      h("p", { class: "eyebrow" }, "Open items"),
      h("h2", { class: "display-2" }, "What still needs people."),
      h("p", { class: "lead" }, Object.values(o.human_labels).some(Boolean) ? "The language-model calls are real. The researcher's own labels are now in, from one person only; each item below gives its status in this run." : "The language-model calls are real. The labels are not yet human: queries are generated or AI-drafted, relevance comes from an independent rule, and explanations are checked automatically."),
      h("p", null, h("a", { class: "link-arrow link-arrow--sm", href: "#/reports" }, "Download the full results"))),
    h("ul", { class: "hairline-list reveal", style: { "--delay": "120ms" } }, o.remaining_work.map((item) => h("li", null,
      h("strong", null, item.item), h("p", { class: "caption", style: { marginTop: "4px" } }, item["status in this run"])))))));

  // ------------------------------------------------------------------ closing
  root.append(h("section", { class: "section closing" }, h("div", { class: "container reveal" },
    h("h2", { class: "display-2" }, "Ask it something."),
    h("p", { class: "lead", style: { marginInline: "auto" } }, "Search the inventory in your own words, estimate a price, or question the assistant about any result in the notebook."),
    h("p", { class: "closing__actions" },
      h("a", { class: "button", href: "#/search" }, "Open Search"),
      h("a", { class: "button button--quiet", href: "#/assistant" }, "Ask the assistant")))));

  return { cleanup: () => cleanups.forEach((fn) => fn()) };
}

// ------------------------------------------------------------------ the price map
// Albers equal-area conic projection for the contiguous United States.
const RAD = Math.PI / 180;
const P1 = 29.5 * RAD, P2 = 45.5 * RAD, P0 = 37.5 * RAD, L0 = -96 * RAD;
const N = (Math.sin(P1) + Math.sin(P2)) / 2, C = Math.cos(P1) ** 2 + 2 * N * Math.sin(P1), R0 = Math.sqrt(C - 2 * N * Math.sin(P0)) / N;
function project(lon, lat) {
  const rho = Math.sqrt(C - 2 * N * Math.sin(lat * RAD)) / N, theta = N * (lon * RAD - L0);
  return [rho * Math.sin(theta), R0 - rho * Math.cos(theta)];
}

async function drawMap(host, cleanups) {
  const data = await get("/api/map/zips", { cached: true });
  const points = [];
  for (let i = 0; i < data.lon.length; i++) {
    const lon = data.lon[i], lat = data.lat[i];
    if (lon < -125 || lon > -66.5 || lat < 24 || lat > 49.6) continue;        // contiguous states only
    const [x, y] = project(lon, lat);
    points.push({ x, y, value: data.median_asking[i], zip: data.zip[i] });
  }
  const sorted = points.map((p) => p.value).sort((a, b) => a - b);
  const breaks = [1, 2, 3, 4, 5, 6].map((k) => sorted[Math.floor(sorted.length * k / 7)]);
  for (const p of points) p.cls = breaks.findIndex((b) => p.value < b) === -1 ? 6 : breaks.findIndex((b) => p.value < b);
  const xs = points.map((p) => p.x), ys = points.map((p) => p.y);
  const bx = [Math.min(...xs), Math.max(...xs)], by = [Math.min(...ys), Math.max(...ys)];
  const aspect = (by[1] - by[0]) / (bx[1] - bx[0]);

  const canvas = h("canvas", { class: "hero-map__canvas", role: "img",
    "aria-label": `Map of the contiguous United States. ${fmt.int(points.length)} ZIP codes with for-sale listings, shaded from light to dark by median listed price.` });
  const marker = h("span", { class: "hero-map__marker", hidden: true });
  const stage = h("div", { class: "hero-map__stage", style: { aspectRatio: `1 / ${aspect.toFixed(4)}` } }, canvas, marker);
  const swatches = h("div", { class: "hero-map__scale" });
  clear(host, stage, h("div", { class: "hero-map__legend" },
    h("div", null, h("p", { class: "caption" }, h("strong", { style: { color: "var(--ink)", fontWeight: 600 } }, "Median listed price by ZIP code (observation date unknown)"), ` · ${fmt.int(points.length)} ZIP codes in the contiguous United States, drawn from the listing dataset. Hover a dot for its ZIP.`)),
    h("div", { class: "hero-map__key" }, h("span", { class: "micro" }, `under ${fmt.usdCompact(breaks[0])}`), swatches, h("span", { class: "micro" }, `over ${fmt.usdCompact(breaks[5])}`))));

  let grid = new Map(), cell = 10, frame = 0, placed = [];
  const paint = (animate) => {
    cancelAnimationFrame(frame);
    const width = stage.clientWidth, height = width * aspect, dpr = Math.min(2, window.devicePixelRatio || 1);
    canvas.width = Math.round(width * dpr); canvas.height = Math.round(height * dpr);
    const c = canvas.getContext("2d");
    c.scale(dpr, dpr);
    const css = getComputedStyle(host), colors = [1, 2, 3, 4, 5, 6, 7].map((k) => css.getPropertyValue(`--seq-${k}`).trim());
    clear(swatches, colors.map((color) => h("i", { style: { background: color } })));
    const pad = 4, sx = (width - 2 * pad) / (bx[1] - bx[0]);
    const radius = Math.max(0.8, width / 900);
    grid = new Map();
    placed = points.map((p) => {
      const px = pad + (p.x - bx[0]) * sx, py = height - pad - (p.y - by[0]) * sx;
      const key = `${Math.floor(px / cell)}:${Math.floor(py / cell)}`;
      const q = { ...p, px, py };
      if (!grid.has(key)) grid.set(key, []);
      grid.get(key).push(q);
      return q;
    }).sort((a, b) => a.cls - b.cls);                       // darker (pricier) dots are drawn last, on top
    const drawRange = (from, to) => {
      for (let i = from; i < to; i++) {
        const p = placed[i];
        c.fillStyle = colors[p.cls];
        c.beginPath(); c.arc(p.px, p.py, radius, 0, 6.2832); c.fill();
      }
    };
    if (!animate || matchMedia("(prefers-reduced-motion: reduce)").matches) return drawRange(0, placed.length);
    const start = performance.now(), duration = 1100;
    let done = 0;
    const step = (now) => {
      const upto = Math.floor(placed.length * Math.max(0, Math.min(1, (now - start) / duration)));   // a frame can be stamped before `start`
      drawRange(done, upto);
      done = upto;
      if (done < placed.length) frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
  };

  const nearest = (x, y) => {
    let best = null, bestD = 144;                              // within 12 px
    for (let gx = Math.floor(x / cell) - 1; gx <= Math.floor(x / cell) + 1; gx++) {
      for (let gy = Math.floor(y / cell) - 1; gy <= Math.floor(y / cell) + 1; gy++) {
        for (const p of grid.get(`${gx}:${gy}`) || []) {
          const d = (p.px - x) ** 2 + (p.py - y) ** 2;
          if (d < bestD) { bestD = d; best = p; }
        }
      }
    }
    return best;
  };
  stage.addEventListener("pointermove", (e) => {
    const box = stage.getBoundingClientRect(), p = nearest(e.clientX - box.left, e.clientY - box.top);
    if (!p) { marker.hidden = true; hideTip(); return; }
    marker.hidden = false;
    marker.style.left = `${p.px}px`; marker.style.top = `${p.py}px`;
    showTip(e.clientX, e.clientY, [{ value: fmt.usd(p.value), label: "median listed price" }], `ZIP ${p.zip}`);
  });
  stage.addEventListener("pointerleave", () => { marker.hidden = true; hideTip(); });

  paint(true);
  let lastWidth = stage.clientWidth;
  const observer = new ResizeObserver(() => { if (Math.abs(stage.clientWidth - lastWidth) > 2) { lastWidth = stage.clientWidth; paint(false); } });
  observer.observe(stage);
  const onTheme = () => paint(false);
  window.addEventListener("themechange", onTheme);
  const media = matchMedia("(prefers-color-scheme: dark)");
  media.addEventListener("change", onTheme);
  cleanups.push(() => { observer.disconnect(); cancelAnimationFrame(frame); window.removeEventListener("themechange", onTheme); media.removeEventListener("change", onTheme); });
}
