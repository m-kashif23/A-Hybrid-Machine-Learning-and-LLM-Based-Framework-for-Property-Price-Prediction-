// Data explorer: search, filter, sort and export the for-sale inventory the notebook wrote.
// Counts and statistics on this page are computed from that inventory when the page asks, not copied from the notebook.

import { h, clear, fmt, segmented, loading, notice, debounce, field } from "../lib/dom.js";
import { get, query } from "../lib/api.js";
import { histogram, chartFrame, dataTable } from "../lib/charts.js";

let typicalError = null;          // the price model's typical error, sent with every page of listings
const COLUMNS = [
  { key: "city", label: "City" }, { key: "state", label: "State" }, { key: "zip_code", label: "ZIP" },
  { key: "price", label: "Listed price (date unknown)", numeric: true, format: fmt.usd },
  { key: "sold_status_proxy", label: "Model estimate", numeric: true, format: fmt.usd },
  { key: "asking_vs_proxy_pct", label: "Listed vs estimate", numeric: true, format: (v) => (v === null ? "–" : h("span", { class: "delta-neutral",
    title: v < 0 ? `Listed below the model estimate; this is not investment advice. The estimate has a typical error of ${typicalError}%.`
      : `Listed above the model estimate. The estimate has a typical error of ${typicalError}%.` }, fmt.signedPct(v))) },
  { key: "bed", label: "Beds", numeric: true, format: (v) => (v === null ? "–" : fmt.int(v)) },
  { key: "bath", label: "Baths", numeric: true, format: (v) => (v === null ? "–" : fmt.int(v)) },
  { key: "house_size", label: "Living area (sq ft)", numeric: true, format: (v) => (v === null ? "–" : fmt.int(v)) },
  { key: "acre_lot", label: "Lot (acres)", numeric: true, format: (v) => (v === null ? "–" : fmt.num(v, 2)) },
  { key: "price_evidence_level", label: "Evidence level" },
];
const FILTER_KEYS = ["q", "state", "price_min", "price_max", "bed_min", "bath_min", "price_evidence_level", "below_estimate"];

export default async function render(root, ctx) {
  root.append(h("div", { class: "container page-head" },
    h("h1", { class: "display-2 reveal" }, "The inventory, row by row."),
    h("p", { class: "lead reveal", style: { "--delay": "80ms" } }, "Every for-sale listing the recommender can return, with the price model's estimate (a sold-status proxy, 2021–2022) beside its listed price, whose observation date is unknown. Listings priced below $10,000 or above $20,000,000 are left out. Filter it, sort it, and take the result with you.")));
  const stage = h("div", { class: "container", style: { paddingBottom: "96px" } }, loading("Loading the inventory and the price model"));
  root.append(stage);
  try { await ctx.ready; } catch { /* handled below */ }
  let states;
  try { states = await get("/api/locations/states", { cached: true }); }
  catch (error) { clear(stage, notice(error.message, { error: true, title: "The inventory is not available." })); return; }

  const state = { filters: Object.fromEntries(FILTER_KEYS.map((k) => [k, ctx.params.get(k) || ""])), sort: "price", order: "desc", page: 1, pageSize: 25, tab: "listings" };
  let controller = null;

  // ------------------------------------------------------------------ filters (one row, above everything they scope)
  const input = (key, attrs) => h("input", { class: "input input--sm", value: state.filters[key], ...attrs,
    oninput: debounce((e) => { state.filters[key] = e.target.value.trim(); state.page = 1; load(); }, 320) });
  const pick = (key, options, label) => { const el = h("select", { class: "select select--sm", "aria-label": label, onchange: () => { state.filters[key] = el.value; state.page = 1; load(); } },
    options.map(([v, text]) => h("option", { value: v, selected: v === state.filters[key] }, text))); return el; };
  const below = h("input", { type: "checkbox", checked: state.filters.below_estimate === "true", onchange: () => { state.filters.below_estimate = below.checked ? "true" : ""; state.page = 1; load(); } });
  const controls = {
    q: input("q", { type: "search", placeholder: "City, state or ZIP", autocomplete: "off" }),
    state: pick("state", [["", "All states"], ...states.map((s) => [s.state, s.state])], "State"),
    price_min: input("price_min", { type: "number", min: 0, step: 10000, placeholder: "No minimum", inputmode: "numeric" }),
    price_max: input("price_max", { type: "number", min: 0, step: 10000, placeholder: "No maximum", inputmode: "numeric" }),
    bed_min: pick("bed_min", [["", "Any"], ...[1, 2, 3, 4, 5].map((n) => [String(n), `${n}+`])], "Minimum bedrooms"),
    bath_min: pick("bath_min", [["", "Any"], ...[1, 2, 3, 4].map((n) => [String(n), `${n}+`])], "Minimum bathrooms"),
    price_evidence_level: pick("price_evidence_level", [["", "Any"], ["ZIP", "ZIP"], ["city", "City"], ["ZIP3", "ZIP3"], ["state", "State"], ["global", "Global"]], "Evidence level"),
  };
  const priceField = field("Maximum price", controls.price_max);
  const reset = h("button", { class: "text-button", type: "button", onclick: () => {
    for (const key of FILTER_KEYS) state.filters[key] = "";
    for (const el of Object.values(controls)) el.value = "";
    below.checked = false; state.page = 1; load();
  } }, "Clear filters");
  const filters = h("form", { class: "filters reveal", role: "search", "aria-label": "Filter listings", onsubmit: (e) => e.preventDefault() },
    field("Search", controls.q), field("State", controls.state), field("Minimum price", controls.price_min), priceField,
    field("Bedrooms", controls.bed_min), field("Bathrooms", controls.bath_min), field("Evidence level", controls.price_evidence_level),
    h("div", { class: "filters__end" }, h("label", { class: "check" }, below, "Listed below estimate"), reset));

  // ------------------------------------------------------------------ results
  const summary = h("div", { class: "stats stats--compact" });
  const histHost = h("div");
  const tableHost = h("div");
  const foot = h("div", { class: "table-foot" });
  const message = h("div");
  const results = h("div", { class: "stack-lg" }, message, h("div", { class: "explorer-top" }, summary, h("div", { class: "panel" }, histHost)), h("div", null, tableHost, foot));
  const columnsHost = h("div", null, loading("Profiling the columns"));
  const tabs = segmented([{ value: "listings", label: "Listings" }, { value: "columns", label: "Columns" }], "listings", (v) => {
    state.tab = v; results.hidden = v !== "listings"; columnsHost.hidden = v !== "columns";
    if (v === "columns") loadColumns();
  }, { label: "Explorer view" });
  const exports = h("div", { class: "chips" });
  columnsHost.hidden = true;
  clear(stage, filters, h("div", { class: "explorer-bar reveal" }, tabs, exports), results, columnsHost);

  let hist = null, lastSummary = null;
  const params = () => ({ ...state.filters, sort: state.sort, order: state.order });

  function paintSummary(s, inventory) {
    lastSummary = s;
    const tile = (value, label) => h("div", { class: "stat" }, h("div", { class: "stat__value" }, value), h("p", { class: "stat__label" }, label));
    clear(summary,
      tile(fmt.int(s.count), `listings match, of ${fmt.int(inventory)}`),
      tile(s.count ? fmt.usd(s.median_price) : "–", "median listed price"),
      tile(s.count ? fmt.usd(s.median_estimate) : "–", "median model estimate"),
      tile(s.count ? fmt.pct(s.below_estimate_pct, 0) : "–", "ask less than the estimate"));
    if (!s.count) { clear(histHost, h("p", { class: "caption" }, "No prices to draw.")); hist = null; return; }
    if (hist) return hist.redraw();
    hist = chartFrame({ title: "Listed prices of the matching listings", subtitle: "Count per price band on a logarithmic scale.", csvName: "listed_price_histogram",
      draw: (el) => histogram(el, { bins: lastSummary.histogram, ticks: [1e4, 1e5, 1e6, 1e7] }),
      table: () => ({ columns: ["From (USD)", "To (USD)", "Listings"], rows: lastSummary.histogram.map((b) => [fmt.int(b.from), fmt.int(b.to), fmt.int(b.count)]) }),
      note: "Computed from the listing database written by the notebook (Section 9.1)." });
    clear(histHost, hist);
  }

  async function load() {
    controller?.abort();
    controller = new AbortController();
    const low = Number(state.filters.price_min), high = Number(state.filters.price_max);
    const clash = state.filters.price_min !== "" && state.filters.price_max !== "" && low > high;
    priceField.setError(clash ? "The maximum is below the minimum." : "");
    if (clash) return;
    results.classList.add("is-refreshing");                       // hold the previous render, no layout jump
    try {
      const data = await get(`/api/listings${query({ ...params(), page: state.page, page_size: state.pageSize })}`, { signal: controller.signal });
      typicalError = data.typical_error_pct ?? typicalError;
      clear(message);
      paintSummary(data.summary, data.inventory_rows);
      if (!data.total) {
        clear(tableHost, h("div", { class: "empty panel" }, h("h3", null, "No listing matches these filters."), h("p", null, "Widen the price range, lower the room counts, or clear the filters.")));
        clear(foot);
      } else {
        clear(tableHost, dataTable({ columns: COLUMNS, rows: data.rows, sort: state.sort, descending: state.order === "desc",
          onSort: (key, descending) => { state.sort = key; state.order = descending ? "desc" : "asc"; state.page = 1; load(); } }));
        const pages = Math.ceil(data.total / state.pageSize), first = (state.page - 1) * state.pageSize + 1;
        const go = (page) => { state.page = page; load().then(() => window.scrollTo({ top: tableHost.getBoundingClientRect().top + window.scrollY - 130 })); };
        clear(foot, h("span", { class: "num" }, `${fmt.int(first)}–${fmt.int(Math.min(data.total, first + data.rows.length - 1))} of ${fmt.int(data.total)}`),
          h("div", { class: "pager" },
            h("button", { type: "button", "aria-label": "Previous page", disabled: state.page <= 1, onclick: () => go(state.page - 1) }, "‹"),
            h("span", { class: "num" }, `Page ${fmt.int(state.page)} of ${fmt.int(pages)}`),
            h("button", { type: "button", "aria-label": "Next page", disabled: state.page >= pages, onclick: () => go(state.page + 1) }, "›")));
      }
      const capped = data.total > 100000;
      clear(exports,
        h("a", { class: "button button--quiet button--sm", href: `/api/export/listings.csv${query(params())}`, download: "", "aria-disabled": data.total ? null : "true" }, "Export CSV"),
        h("a", { class: "button button--quiet button--sm", href: `/api/export/listings.xlsx${query(params())}`, download: "", "aria-disabled": data.total ? null : "true" }, "Export Excel"),
        capped ? h("span", { class: "micro" }, "Exports hold the first 100,000 rows (Excel: 50,000) in the current order.") : null);
    } catch (error) {
      if (error.name === "AbortError") return;
      clear(message, notice(error.message, { error: true }));
    }
    results.classList.remove("is-refreshing");
  }

  let columnsLoaded = false;
  async function loadColumns() {
    if (columnsLoaded) return;
    try {
      const columns = await get("/api/listings/columns", { cached: true });
      columnsLoaded = true;
      clear(columnsHost, h("p", { class: "caption", style: { marginBottom: "16px" } }, "Descriptive statistics of the whole inventory, computed once from the database."),
        dataTable({ dense: true, sort: null, columns: [
          { key: "name", label: "Column" }, { key: "note", label: "Meaning", sortable: false }, { key: "kind", label: "Type" },
          { key: "missing_pct", label: "Missing (%)", numeric: true, format: (v) => fmt.num(v, 2) }, { key: "distinct", label: "Distinct values", numeric: true, format: fmt.int },
          { key: "min", label: "Min", numeric: true, format: (v) => (v === undefined ? "–" : fmt.num(v, Math.abs(v) < 100 ? 2 : 0)) },
          { key: "median", label: "Median", numeric: true, format: (v) => (v === undefined ? "–" : fmt.num(v, Math.abs(v) < 100 ? 2 : 0)) },
          { key: "mean", label: "Mean", numeric: true, format: (v) => (v === undefined ? "–" : fmt.num(v, Math.abs(v) < 100 ? 2 : 0)) },
          { key: "max", label: "Max", numeric: true, format: (v) => (v === undefined ? "–" : fmt.num(v, Math.abs(v) < 100 ? 2 : 0)) },
          { key: "top", label: "Most frequent", sortable: false, format: (v) => (v ? v.slice(0, 3).map((t) => `${t.value} (${fmt.int(t.count)})`).join(", ") : "–") }],
        rows: columns }));
    } catch (error) {
      clear(columnsHost, notice(error.message, { error: true }));
    }
  }

  await load();
  return { cleanup: () => controller?.abort() };
}
