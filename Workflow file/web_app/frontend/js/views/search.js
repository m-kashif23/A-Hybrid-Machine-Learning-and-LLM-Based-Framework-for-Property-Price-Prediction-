// Search: the notebook's pipeline on the full listing dataset. "Find a home" runs parse -> filter -> rank -> evidence ->
// explain; "Estimate a price" asks the selected price model about a home you describe.
// Nothing here is precomputed: every answer is produced by the backend when you ask.

import { h, clear, fmt, segmented, loading, notice, field, debounce, download, toCsv, featureLabel, toast } from "../lib/dom.js";
import { get, post, query, ApiError } from "../lib/api.js";
import { bars, diverging, lineChart, chartFrame, dataTable, tip, seriesColor, MUTED } from "../lib/charts.js";

const EXAMPLES = [
  "A three-bedroom house under $450,000 within 15 km of downtown Houston, Texas",
  "Looking for 2 bed 2 bath in Seattle, WA, budget up to 700k, I plan to rent it out",
  "Family home in ZIP 30309 with at least 4 bedrooms under $1.2 million",
];
const STATUS = {
  needs_clarification: ["I need a location before I can search.", "Name a city and state, or a ZIP code. If you gave a price range, check that the minimum is not above the maximum."],
  out_of_scope: ["That is outside what this system does.", "It finds homes to buy in the United States. It cannot help with rentals, mortgages, legal or tax questions, or price forecasts."],
  no_results: ["No for-sale listing satisfies every requirement.", "Try a higher budget, fewer rooms or a wider distance."],
  conflict: ["These requirements cannot all be met together here.", "Each can be met on its own; the suggestions below say what would give results."],
  no_suitable: ["No listing in this place can meet the request.", "The closest listings are shown below; they do not meet every requirement."],
  parser_unavailable: ["The language model could not read the request.", "You can set the requirements in the form instead."],
};
const SLOT_LABELS = { city: "City", state: "State", zip_code: "ZIP", budget_min: "Min budget", budget_max: "Max budget", bed_min: "Bedrooms", bath_min: "Bathrooms",
  property_type: "Type (read, not applied)", distance_km: "Within (approx.)", purchase_intent: "Intent" };
const PROFILE_NAMES = { unspecified: "Unspecified", owner_occupier: "Own stay", family: "Family", investment: "Investment" };
const COMPONENTS = [["benchmark_fit", "Benchmark fit", "listed price against the model estimate"], ["feature_fit", "Feature fit", "size, bedrooms and bathrooms"],
  ["locality_fit", "Locality fit", "approximate distance and the ZIP code's typical listed price"], ["confidence", "Data confidence", "sold records in the ZIP and completeness"],
  ["space_fit", "Space fit", "living area and lot size (family profile)"]];
const PROVENANCE = "Prices come from 2021–2022 sold-status records (a proxy, not verified transaction prices) and listings with unknown observation dates. They do not reflect current market prices or current availability.";
// CARTO Positron and Dark Matter (vector styles; their attribution reads "© OpenStreetMap contributors © CARTO")
const STYLES = { light: "https://basemaps.cartocdn.com/gl/positron-gl-style/style.json", dark: "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json" };
const STAGES = [["parse_s", "Read the request"], ["filter_s", "Filter the inventory"], ["score_s", "Score"], ["rank_s", "Rank"], ["evidence_s", "Build evidence"], ["explain_s", "Explain"]];
const hex = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");

/** City combobox: suggestions come from the inventory, so a picked city always exists. */
function cityCombo(getState, onPick) {
  const input = h("input", { class: "input", type: "text", autocomplete: "off", role: "combobox", "aria-expanded": "false", "aria-autocomplete": "list", placeholder: "Start typing a city" });
  const list = h("div", { class: "combo__list", role: "listbox", hidden: true });
  input.setAttribute("aria-controls", list.id = `combo-${hex().slice(0, 6)}`);
  let options = [], active = -1;
  const close = () => { list.hidden = true; input.setAttribute("aria-expanded", "false"); active = -1; };
  const choose = (city) => { input.value = city; close(); onPick(city); };
  const paint = () => {
    clear(list, options.length ? options.map((o, i) => h("div", { class: "combo__option", role: "option", "aria-selected": String(i === active),
      onpointerdown: (e) => { e.preventDefault(); choose(o.city); } }, h("span", null, o.city), h("span", null, `${fmt.int(o.listings)} listings`)))
      : h("div", { class: "combo__empty" }, getState() ? "No city in the inventory starts with that." : "Pick a state first."));
    list.hidden = false; input.setAttribute("aria-expanded", "true");
  };
  const search = debounce(async () => {
    if (!getState()) { options = []; return paint(); }
    try { options = await get(`/api/locations/cities${query({ state: getState(), q: input.value.trim() })}`); } catch { options = []; }
    active = -1; paint();
  }, 160);
  input.addEventListener("input", () => { onPick(""); search(); });
  input.addEventListener("focus", search);
  input.addEventListener("blur", () => setTimeout(close, 120));
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); if (!options.length) return; active = (active + (e.key === "ArrowDown" ? 1 : -1) + options.length) % options.length; paint(); }
    else if (e.key === "Enter" && active >= 0) { e.preventDefault(); choose(options[active].city); }
    else if (e.key === "Escape") close();
  });
  return { input, element: h("div", { class: "combo" }, input, list) };
}

// ------------------------------------------------------------------ the map (MapLibre GL, CARTO styles that follow the theme)
let mapLibLoading = null;
function ensureMapLibre() {
  if (window.maplibregl) return Promise.resolve(window.maplibregl);
  if (!mapLibLoading) {
    mapLibLoading = new Promise((resolve, reject) => {
      document.head.append(h("link", { rel: "stylesheet", href: "/vendor/maplibre/maplibre-gl.css" }));
      const script = h("script", { src: "/vendor/maplibre/maplibre-gl.js" });
      script.onload = () => resolve(window.maplibregl);
      script.onerror = () => { mapLibLoading = null; reject(new Error("The map library could not be loaded.")); };
      document.head.append(script);
    });
  }
  return mapLibLoading;
}
const theme = () => document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
const webgl = () => { try { const c = document.createElement("canvas"); return Boolean(c.getContext("webgl2") || c.getContext("webgl")); } catch { return false; } };

/** Top listings at their ZIP centroids, the first pick highlighted, and the requested place if one was given. */
function drawMap(host, d, onPick) {
  if (!webgl()) { clear(host, notice("This browser cannot draw the map (WebGL is off). The table below lists every location.", { title: "Map unavailable." })); return null; }
  const ml = window.maplibregl;
  const map = new ml.Map({ container: host, style: STYLES[theme()], attributionControl: false, scrollZoom: false,
    dragRotate: false, pitchWithRotate: false, center: [-98.35, 39.5], zoom: 3 });
  map.addControl(new ml.NavigationControl({ showCompass: false }), "top-right");
  map.addControl(new ml.AttributionControl({ compact: false }), "bottom-right");
  map.touchZoomRotate.disableRotation();
  host.dataset.style = theme();
  const swap = () => { if (host.dataset.style !== theme()) { host.dataset.style = theme(); map.setStyle(STYLES[theme()]); } };
  const media = matchMedia("(prefers-color-scheme: dark)");
  window.addEventListener("themechange", swap);
  media.addEventListener("change", swap);
  const markers = new Map(), bounds = new ml.LngLatBounds();
  const line = (label, value) => h("div", null, h("span", { class: "map-pop__label" }, label), " ", value);
  const add = (element, lnglat, content) => new ml.Marker({ element }).setLngLat(lnglat)
    .setPopup(new ml.Popup({ offset: 14, closeButton: true, maxWidth: "280px" }).setDOMContent(content)).addTo(map);
  if (d.anchor) {
    const lnglat = [d.anchor.longitude, d.anchor.latitude];
    add(h("div", { class: "map-dot map-dot--anchor", title: `Requested location: ${d.anchor.label}` }), lnglat,
      h("div", { class: "map-pop" }, h("strong", null, "Requested location"), h("div", null, d.anchor.label)));
    bounds.extend(lnglat);
  }
  [...d.listings].reverse().forEach((l) => {                       // added last to first, so the first pick is on top
    if (l.latitude === null || l.longitude === null) return;
    const first = l.rank === 1, lnglat = [l.longitude, l.latitude];
    const dot = h("button", { type: "button", class: `map-dot${first ? " map-dot--first" : ""}`, title: `#${l.rank} · ${l.city} ${l.zip_code}`,
      "aria-label": `Listing ${l.rank}${first ? ", first pick" : ""}, ${l.city} ZIP ${l.zip_code}` });
    const marker = add(dot, lnglat, h("div", { class: "map-pop" },
      h("strong", null, `#${l.rank}${first ? " · first pick" : ""}`),
      h("div", null, `${l.city}, ZIP ${l.zip_code}`),
      line("Listed price", `${fmt.usd(l.price)} (observation date unknown)`),
      line("Beds / baths", `${l.bed ?? "–"} / ${l.bath ?? "–"}`),
      l.approx_zip_distance_km !== null ? line("Approx. distance", `${fmt.num(l.approx_zip_distance_km, 1)} km (ZIP-level)`) : null));
    dot.addEventListener("click", () => onPick(l.rank));
    markers.set(l.rank, marker);
    bounds.extend(lnglat);
  });
  if (!bounds.isEmpty()) map.fitBounds(bounds, { padding: 48, maxZoom: 13, duration: 0 });
  return {
    map,
    focus: (rank) => { markers.forEach((m, r) => { if (r !== rank && m.getPopup().isOpen()) m.togglePopup(); });
      const m = markers.get(rank); if (m && !m.getPopup().isOpen()) m.togglePopup(); },
    destroy: () => { window.removeEventListener("themechange", swap); media.removeEventListener("change", swap); map.remove(); },
  };
}

/** A labelled field whose control is the combobox: the label and the error message stay wired to the input. */
function comboField(label, combo, hint) {
  const wrap = field(label, combo.input, { hint });
  wrap.insertBefore(combo.element, combo.input);
  combo.element.prepend(combo.input);
  return wrap;
}

export default async function render(root, ctx) {
  root.append(h("div", { class: "container page-head" },
    h("h1", { class: "display-2 reveal" }, "Ask for a home. See why it was picked."),
    h("p", { class: "lead reveal", style: { "--delay": "80ms" } }, "The same pipeline the notebook measured, running on the full listing dataset. Describe what you need, or ask the price model about a home of your own."),
    h("div", { class: "reveal", style: { "--delay": "120ms", marginTop: "20px" } }, notice(PROVENANCE, { title: "About these prices." }))));
  const body = h("div", { class: "container", style: { paddingBottom: "96px" } }, loading("Loading the inventory and the price model"));
  root.append(body);
  let health;
  try { health = await ctx.ready; } catch { health = null; }
  if (!health || health.status !== "ready") {
    clear(body, notice(health?.detail || "The server did not finish loading the notebook's artefacts.", { error: true, title: "The pipeline is not available." }));
    return;
  }
  const states = await get("/api/locations/states", { cached: true });
  const findPane = h("div", { class: "stack-lg" }), estimatePane = h("div", { class: "stack-lg", hidden: true });
  const tabs = segmented([{ value: "find", label: "Find a home" }, { value: "estimate", label: "Estimate a price" }], "find", (v) => ctx.navigate("search", { sub: v }), { label: "Search mode" });
  const showTab = (v) => { const tab = v === "estimate" ? "estimate" : "find"; tabs.setValue(tab); findPane.hidden = tab !== "find"; estimatePane.hidden = tab !== "estimate"; };
  clear(body, h("div", { class: "reveal", style: { marginBottom: "40px" } }, tabs), findPane, estimatePane);
  buildFind(findPane, states, ctx);
  buildEstimate(estimatePane, states, health);
  showTab(ctx.sub);
  return { onSub: showTab, cleanup: () => findPane.cleanup?.() };
}

// ------------------------------------------------------------------ find a home
function buildFind(pane, states, ctx) {
  const session = hex();
  let profile = null, busy = false, last = null, mapHandle = null;
  const llm = () => Boolean(ctx.health()?.llm.configured);
  const result = h("div", { class: "stack-lg", "aria-live": "polite" });

  // describe it
  const text = h("textarea", { class: "textarea", rows: 3, maxlength: 600, placeholder: "Describe the home you want to buy", "aria-label": "Describe the home you want to buy" });
  const ask = h("button", { class: "button", type: "submit" }, "Find homes");
  const describe = h("form", { class: "stack", onsubmit: (e) => { e.preventDefault(); if (text.value.trim()) run({ text: text.value.trim() }); else text.focus(); } },
    text, h("div", { class: "studio__actions" }, h("div", { class: "chips" }, EXAMPLES.map((example) => h("button", { class: "chip", type: "button", onclick: () => { text.value = example; text.focus(); } }, example))), ask));
  text.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); describe.requestSubmit(); } });

  // set the fields
  const stateSelect = h("select", { class: "select" }, h("option", { value: "" }, "Choose a state"), states.map((s) => h("option", { value: s.state }, s.state)));
  let city = "";
  const combo = cityCombo(() => stateSelect.value, (v) => { city = v; });
  stateSelect.addEventListener("change", () => { combo.input.value = ""; city = ""; });
  const num = (attrs) => h("input", { class: "input", type: "number", inputmode: "numeric", min: 0, ...attrs });
  const zip = h("input", { class: "input", type: "text", inputmode: "numeric", maxlength: 5, placeholder: "Optional" });
  const purpose = h("select", { class: "select" }, [["unspecified", "Not stated"], ["owner_occupier", "To live in"], ["investment", "Investment"]].map(([v, t]) => h("option", { value: v }, t)));
  const familyBox = h("input", { type: "checkbox" });
  const budget = num({ step: 25000, placeholder: "No limit" }), beds = num({ max: 20, placeholder: "Any" }), baths = num({ max: 20, placeholder: "Any" }), distance = num({ max: 500, placeholder: "City only" });   // 500 = MAX_DISTANCE_KM on the server
  const fields = { state: field("State", stateSelect), city: comboField("City", combo, "From the inventory"), zip_code: field("ZIP code", zip), budget_max: field("Maximum budget (USD)", budget),
    bed_min: field("Minimum bedrooms", beds), bath_min: field("Minimum bathrooms", baths), distance_km: field("Approximate distance from the centre (km)", distance),
    purchase_intent: field("Purpose", purpose), family: field("Household", h("label", { class: "check" }, familyBox, "Buying for a family")) };
  const form = h("form", { class: "stack", hidden: true, novalidate: true, onsubmit: (e) => {
    e.preventDefault();
    Object.values(fields).forEach((f) => f.setError(""));
    const typedCity = combo.input.value.trim();
    if (!zip.value.trim() && !(stateSelect.value && typedCity)) { fields[stateSelect.value ? "city" : "state"].setError("Give a state and a city, or a ZIP code."); return; }
    if (zip.value.trim() && !/^\d{5}$/.test(zip.value.trim())) { fields.zip_code.setError("A ZIP code has five digits."); return; }
    const n = (el) => (el.value === "" ? null : Number(el.value));
    run({ manual: { state: stateSelect.value || null, city: typedCity || null, zip_code: zip.value.trim() || null, budget_max: n(budget), bed_min: n(beds), bath_min: n(baths), distance_km: n(distance) || null, purchase_intent: purpose.value }, household_family: familyBox.checked });
  } }, h("div", { class: "form-grid" }, ...Object.values(fields)), h("div", { class: "studio__actions" }, h("p", { class: "caption" }, "A missing value in a listing never satisfies a requirement."), h("button", { class: "button", type: "submit" }, "Find homes")));

  const mode = segmented([{ value: "describe", label: "Describe it" }, { value: "form", label: "Set the fields" }], "describe", (v) => { describe.hidden = v !== "describe"; form.hidden = v !== "form"; }, { small: true, label: "How to ask" });
  const keyNotice = h("div");
  const paintKey = () => clear(keyNotice, llm() ? null : notice("No language-model key is configured on the server, so requests in plain English cannot be read. The form still works, and explanations use the fixed template. Set OPENAI_API_KEY to enable both.", { title: "Language model off." }));
  paintKey();
  const off = ctx.onHealth(paintKey);
  if (!llm()) { mode.setValue("form"); describe.hidden = true; form.hidden = false; }
  pane.append(h("div", { class: "panel stack reveal" }, h("div", { class: "studio__head" }, h("h2", { class: "panel__title" }, "What are you looking for?"), mode), keyNotice, describe, form), result);

  async function run(payload) {
    if (busy) return;
    busy = true;
    const buttons = pane.querySelectorAll("button[type=submit]");
    buttons.forEach((b) => { b.disabled = true; });
    mapHandle?.destroy();
    mapHandle = null;
    clear(result, h("div", { class: "panel" }, loading(payload.text ? "Reading the request, filtering and ranking listings" : "Filtering and ranking listings")));
    try {
      const data = await post("/api/recommend", { ...payload, session_id: session, previous_profile: payload.text && payload.follow ? profile : null, follow: undefined });
      if (["ok", "no_results", "conflict", "no_suitable"].includes(data.status) && data.slots) profile = data.slots;
      last = data;
      paint(data);
    } catch (error) {
      if (error instanceof ApiError && error.status === 422 && fields[error.field]) fields[error.field].setError(error.message);
      clear(result, notice(error.message, { error: true, title: error.code === "rate_limited" ? "Slow down." : "The request failed." }));
    }
    busy = false;
    buttons.forEach((b) => { b.disabled = false; });
  }

  function paint(d) {
    const slots = d.effective_slots || d.slots || {};
    const chip = (key) => {
      const v = slots[key];
      if (v === null || v === undefined || (key === "purchase_intent" && v === "unspecified")) return null;
      const shown = key.startsWith("budget") ? fmt.usd(v) : key === "distance_km" ? `${fmt.num(v, v % 1 ? 1 : 0)} km` : key.endsWith("_min") ? `${v}+` : String(v).replace("_", " ");
      return h("span", { class: "chip chip--static" }, `${SLOT_LABELS[key]} `, h("b", null, shown));
    };
    const understood = Object.keys(SLOT_LABELS).map(chip).filter(Boolean);
    const head = h("div", { class: "stack" },
      h("div", { class: "studio__head" }, h("h2", { class: "panel__title" }, d.follow_up ? "Requirements, updated from your follow-up" : "Requirements as understood"),
        h("span", { class: "badge badge--live" }, d.parser_mode === "entered by hand" ? "Entered in the form" : `Parsed by ${d.parser_mode}`)),
      understood.length ? h("div", { class: "chips" }, understood) : h("p", { class: "caption" }, "No requirement could be read from the request."));

    const refine = h("input", { class: "input", type: "text", maxlength: 300, placeholder: "Refine it, for example: make it under $350k with two bathrooms", "aria-label": "Refine the search" });
    const refineForm = llm() ? h("form", { class: "studio__refine", onsubmit: (e) => { e.preventDefault(); if (refine.value.trim()) run({ text: refine.value.trim(), follow: true }); } }, refine, h("button", { class: "button button--quiet", type: "submit" }, "Refine")) : null;

    const listingColumns = (withScore, rows) => [
      { key: "rank", label: "#", numeric: true }, { key: "city", label: "City" }, { key: "zip_code", label: "ZIP" },
      { key: "price", label: "Listed price (date unknown)", numeric: true, format: fmt.usd },
      { key: "sold_status_proxy", label: "Model estimate (sold-status proxy, 2021–2022)", numeric: true, format: fmt.usd },
      { key: "estimate_low", label: `Indicative range (estimate ± ${d.typical_error_pct}%)`, sortable: false, format: (v, r) => (v === null ? "–" : `${fmt.usd(v)} to ${fmt.usd(r.estimate_high)}`) },
      { key: "asking_vs_proxy_pct", label: "Listed vs estimate", numeric: true, format: (v) => (v === null ? "–" : h("span", { class: "delta-neutral",
        title: v < 0 ? `Listed below the model estimate; this is not investment advice. The estimate has a typical error of ${d.typical_error_pct}%.`
          : `Listed above the model estimate. The estimate has a typical error of ${d.typical_error_pct}%.` }, fmt.signedPct(v))) },
      { key: "note", label: "Note", sortable: false, format: (v) => h("span", { style: { display: "inline-block", minWidth: "17rem" } }, v || "–") },
      { key: "bed", label: "Beds", numeric: true, format: (v) => (v === null ? "–" : fmt.int(v)) }, { key: "bath", label: "Baths", numeric: true, format: (v) => (v === null ? "–" : fmt.int(v)) },
      { key: "house_size", label: "Sq ft", numeric: true, format: (v) => (v === null ? "–" : fmt.int(v)) },
      ...(rows.some((l) => l.approx_zip_distance_km !== null) ? [{ key: "approx_zip_distance_km", label: "Approx. distance (ZIP-level, km)", numeric: true, format: (v) => (v === null ? "–" : fmt.num(v, 1)) }] : []),
      ...(withScore ? [{ key: "score", label: "Score", numeric: true, format: (v) => h("span", { class: "score" }, h("i", { style: { width: `${Math.round(v * 56)}px` } }), v.toFixed(3)) }] : [])];

    if (d.status !== "ok") {
      const [title, body] = STATUS[d.status] || ["The request could not be answered.", d.message || ""];
      // With no match the requirements are kept, so they can be loosened in a follow-up instead of typed again.
      // A specific message from the pipeline ("Which state is Springfield in?", "Each of your requirements ...") replaces the general one.
      const text = d.status === "parser_unavailable" && d.message ? `${body} (${d.message})`
        : d.message && ["needs_clarification", "conflict", "no_suitable"].includes(d.status) ? d.message : body;
      const looser = ["no_results", "conflict", "no_suitable"].includes(d.status);
      clear(result, h("div", { class: "panel stack" }, head, notice(text, { title, error: d.status === "parser_unavailable" }),
        d.suggestions && d.suggestions.length ? h("div", { class: "stack prose" }, h("p", null, h("strong", null, "You could:")), h("ul", null, d.suggestions.map((s) => h("li", null, s)))) : null,
        d.alternatives && d.alternatives.length ? h("div", { class: "stack" }, h("p", null, h("strong", null, "Closest listings in this place (they do not meet every requirement):")),
          dataTable({ sort: "rank", rows: d.alternatives, columns: listingColumns(false, d.alternatives) })) : null,
        looser ? refineForm : null));
      return;
    }
    const t = d.timings;
    const total = t.total_s || 1;
    const timeline = h("div", { class: "timeline" }, STAGES.map(([key, label]) => tip(
      h("div", { class: `timeline__step${key === "parse_s" || key === "explain_s" ? " is-llm" : ""}`, style: { flex: `${Math.max(0.035, (t[key] || 0) / total)} 0 0` } }),
      { title: label, rows: [{ value: fmt.seconds(t[key] || 0), label: key === "parse_s" || key === "explain_s" ? "language-model call" : "computed locally" }] })));

    // Why a listing ranks where it does: the first listing by default; a table row or a map marker selects another.
    const used = COMPONENTS.filter(([key]) => d.weights[key]);
    const whyHost = h("div");
    let table = null;
    const select = (rank) => {
      const l = d.listings.find((x) => x.rank === rank) || d.listings[0];
      clear(whyHost, chartFrame({ title: l.rank === 1 ? "Why the first listing ranks first" : `Why listing #${l.rank} ranks here`,
        subtitle: `Listing #${l.rank}, ${l.city} ${l.zip_code}. Ranking profile: ${PROFILE_NAMES[d.profile] || d.profile}. Each component is min-max scaled from 0 to 1 across the ${fmt.int(d.candidates)} candidates, and the score is their weighted sum: ${l.score.toFixed(3)}.`,
        csvName: `score_components_listing_${l.rank}`,
        draw: (el) => bars(el, { format: (v) => v.toFixed(2), max: 1, labelWidth: "44%", valueWidth: "3rem",
          rows: used.map(([key, label, sub]) => ({ label, sub: `${sub} · weight ${d.weights[key]}`, value: l[key] ?? 0, detail: `weight ${d.weights[key]} · adds ${(d.weights[key] * (l[key] ?? 0)).toFixed(3)} to the score` })) }),
        table: () => ({ columns: ["Component", "Weight", "Value (0 to 1)", "Weight × value"], rows: used.map(([k, label]) => [label, d.weights[k], (l[k] ?? 0).toFixed(3), (d.weights[k] * (l[k] ?? 0)).toFixed(3)]) }),
        note: l.low_confidence ? "This listing's estimate is in a low-confidence segment, so its benchmark fit gets no price reward." : null }));
      table?.querySelectorAll("tbody tr").forEach((tr) => tr.classList.toggle("is-selected", tr.dataset.key === String(l.rank)));
    };
    table = dataTable({ sort: "rank", rows: d.listings, columns: listingColumns(true, d.listings), rowKey: (row) => row.rank,
      onRow: (row) => { select(row.rank); mapHandle?.focus(row.rank); },
      caption: `At most ${d.max_per_zip} listings per ZIP code in the top ${d.top_k}. Locations are ZIP-code centroids, not street addresses, so distances are approximate. The indicative range is the estimate ± the model's typical error (${d.typical_error_pct}%); it is not a prediction interval. Click a row to see why it ranks there.` });

    const mapHost = h("div", { class: "map-card__map", role: "region", "aria-label": "Map of the top listings at their ZIP-code centroids" });
    const located = d.listings.filter((l) => l.latitude !== null).length;
    const exportCsv = () => {
      const cols = Object.keys(last.listings[0]);
      const head = `# ${last.project_title}\n# ${PROVENANCE}\n`;
      download("groundwork_recommendation.csv", head + toCsv(cols, last.listings.map((l) => cols.map((c) => l[c]))), "text/csv");
      toast("Recommendation saved as CSV");
    };
    const exportJson = () => {
      download("groundwork_recommendation.json", JSON.stringify({ project_title: last.project_title, price_provenance: PROVENANCE, ...last }, null, 2), "application/json");
      toast("Full answer saved as JSON");
    };

    clear(result,
      h("div", { class: "panel stack" }, head,
        h("p", { class: "caption" }, h("strong", null, `Ranking profile: ${PROFILE_NAMES[d.profile] || d.profile}. `), d.profile_summary || "", d.profile_notes && d.profile_notes.length ? ` Added: ${d.profile_notes.join("; ")}.` : ""),
        d.message ? notice(d.message, { title: "One requirement was adjusted." }) : null,
        d.constraint_flags && d.constraint_flags["not applied"] ? notice(`Your request mentions ${d.constraint_flags["not applied"].split("no field for ")[1]}, which the search cannot check, so the listings below were not filtered by it.`, { title: "Read but not applied." }) : null,
        h("p", { class: "caption" }, `${fmt.int(d.candidates)} of ${fmt.int(d.inventory_rows)} listings satisfy every requirement. Answered in ${fmt.seconds(t.total_s)}; hover the bar for each stage.`),
        timeline, h("div", { class: "legend", style: { marginBottom: 0 } }, h("span", { class: "legend__item" }, h("i", { class: "legend__swatch", style: { background: "var(--series-1)" } }), "Language-model calls"),
          h("span", { class: "legend__item" }, h("i", { class: "legend__swatch", style: { background: "var(--series-muted)" } }), "Local computation"))),
      h("div", { class: "grid-2 search-pair" },
        h("div", { class: "panel stack" }, h("div", { class: "studio__head" }, h("h2", { class: "panel__title" }, "The first pick, explained"), h("span", { class: "badge" }, `Written by: ${d.explanation_mode}`)),
          h("p", { class: "studio__explanation" }, d.explanation),
          h("p", { class: "caption" }, "The explanation may use only the facts in the evidence object below. The model estimate is a sold-status proxy based on 2021–2022 records, with a typical error; it is not a verified market value or a current market price."),
          h("details", { class: "details details--sm" }, h("summary", null, "Evidence behind the explanation"), h("pre", { class: "code-block", tabindex: 0 }, JSON.stringify(d.evidence, null, 2)))),
        h("div", { class: "panel stack map-card" },
          h("div", { class: "studio__head" }, h("h2", { class: "panel__title" }, "Where the top picks are"), h("span", { class: "badge" }, `${located} of ${d.listings.length} located`)),
          mapHost,
          h("p", { class: "caption" }, "Locations are ZIP-code centroids, not street addresses; distances are approximate."))),
      h("div", { class: "stack" },
        h("div", { class: "studio__head" }, h("h2", { class: "panel__title" }, `Top ${d.listings.length} listings`),
          h("div", { class: "chips" },
            h("button", { class: "button button--quiet button--sm", type: "button", onclick: exportCsv }, "Export CSV"),
            h("button", { class: "button button--quiet button--sm", type: "button", onclick: exportJson }, "Export JSON"))),
        table),
      h("div", { class: "panel" }, whyHost),
      refineForm);
    select(1);
    ensureMapLibre().then(() => {
      if (!mapHost.isConnected) return;
      mapHandle?.destroy();
      mapHandle = drawMap(mapHost, d, (rank) => select(rank));
      if (mapHandle) mapHost.mapInstance = mapHandle.map;
    }).catch((error) => clear(mapHost, notice(error.message, { error: true })));
  }
  pane.cleanup = () => { off(); mapHandle?.destroy(); mapHandle = null; };
}

// ------------------------------------------------------------------ estimate a price
function buildEstimate(pane, states, health) {
  const stateSelect = h("select", { class: "select" }, h("option", { value: "" }, "Choose a state"), states.map((s) => h("option", { value: s.state }, s.state)));
  const zipSelect = h("select", { class: "select", disabled: true }, h("option", { value: "" }, "Pick a city first"));
  let city = "";
  let zipRequest = 0;
  const loadZips = async (pickZip) => {
    const mine = ++zipRequest;                       // a slower, older answer must not overwrite a newer city's ZIP codes
    clear(zipSelect, h("option", { value: "" }, city ? "Loading ZIP codes" : "Pick a city first"));
    zipSelect.disabled = true;
    if (!city) return;
    try {
      const zips = await get(`/api/locations/zips${query({ state: stateSelect.value, city })}`);
      if (mine !== zipRequest) return;
      clear(zipSelect, h("option", { value: "" }, zips.length ? "Choose a ZIP code" : "No ZIP codes found"), zips.map((z) => h("option", { value: z.zip_code }, `${z.zip_code} · ${fmt.int(z.listings)} listings`)));
      zipSelect.disabled = !zips.length;
      if (pickZip) zipSelect.value = pickZip; else if (zips.length === 1) zipSelect.value = zips[0].zip_code;
    } catch { if (mine === zipRequest) clear(zipSelect, h("option", { value: "" }, "ZIP codes could not be loaded")); }
  };
  const combo = cityCombo(() => stateSelect.value, (v) => { city = v; loadZips(); });
  stateSelect.addEventListener("change", () => { combo.input.value = ""; city = ""; loadZips(); });
  const num = (attrs) => h("input", { class: "input", type: "number", inputmode: "decimal", ...attrs });
  const bed = num({ min: 0, max: 20, step: 1, placeholder: "3" }), bath = num({ min: 0, max: 20, step: 1, placeholder: "2" });
  const size = num({ min: 100, max: 50000, step: 50, placeholder: "1,800" }), lot = num({ min: 0.01, max: 1000, step: 0.01, placeholder: "Optional" });
  const fields = { state: field("State", stateSelect), city: comboField("City", combo), zip_code: field("ZIP code", zipSelect, { hint: "ZIP codes with listings in the inventory" }),
    bed: field("Bedrooms", bed), bath: field("Bathrooms", bath), house_size: field("Living area (sq ft)", size), acre_lot: field("Lot size (acres)", lot, { hint: "Left blank, it is imputed as in training" }) };

  const result = h("div", { class: "stack-lg", "aria-live": "polite" });
  const submit = h("button", { class: "button", type: "submit" }, "Estimate the price");
  const example = h("button", { class: "text-button", type: "button", onclick: async () => {
    stateSelect.value = "Washington"; combo.input.value = city = "Seattle"; bed.value = 3; bath.value = 2; size.value = 1800; lot.value = "";
    await loadZips("98103");
    form.requestSubmit();
  } }, "Try an example");
  const form = h("form", { class: "stack", novalidate: true, onsubmit: async (e) => {
    e.preventDefault();
    Object.values(fields).forEach((f) => f.setError(""));
    const typed = combo.input.value.trim();
    const checks = [[!stateSelect.value, "state", "Choose a state."], [!typed, "city", "Choose a city."], [!zipSelect.value, "zip_code", "Choose a ZIP code."],
      [bed.value === "" || bed.value < 0 || bed.value > 20 || !Number.isInteger(Number(bed.value)), "bed", "Enter a whole number from 0 to 20."],
      [bath.value === "" || bath.value < 0 || bath.value > 20 || !Number.isInteger(Number(bath.value)), "bath", "Enter a whole number from 0 to 20."],
      [size.value === "" || size.value < 100 || size.value > 50000, "house_size", "Enter a living area from 100 to 50,000 sq ft."],
      [lot.value !== "" && (lot.value <= 0 || lot.value > 1000), "acre_lot", "Enter a lot size up to 1,000 acres, or leave it blank."]];
    const failed = checks.filter(([bad]) => bad);
    failed.forEach(([, key, message]) => fields[key].setError(message));
    if (failed.length) { (fields[failed[0][1]].querySelector("input, select"))?.focus(); return; }
    submit.disabled = true;
    clear(result, h("div", { class: "panel" }, loading("Running the price model")));
    try {
      paint(await post("/api/estimate", { state: stateSelect.value, city: typed, zip_code: zipSelect.value, bed: Number(bed.value), bath: Number(bath.value), house_size: Number(size.value), acre_lot: lot.value === "" ? null : Number(lot.value) }));
    } catch (error) {
      if (error instanceof ApiError && fields[error.field]) fields[error.field].setError(error.message);
      clear(result, notice(error.message, { error: true, title: "The estimate could not be made." }));
    }
    submit.disabled = false;
  } }, h("div", { class: "form-grid" }, ...Object.values(fields)), h("div", { class: "studio__actions" }, example, submit));

  pane.append(h("div", { class: "panel stack" }, h("h2", { class: "panel__title" }, "Describe a home"),
    h("p", { class: "caption" }, `The ${health.model.model} model estimates what a home like this would sell for in that ZIP code. It was trained on sold prices and has a typical error of ${fmt.pct(health.typical_error_pct)}.`), form), result);

  function paint(d) {
    const sens = chartFrame({ title: "How the estimate moves with living area", subtitle: "Everything else held as you entered it. Each point is a fresh prediction from the model.", csvName: "estimate_by_living_area",
      draw: (el) => lineChart(el, { points: d.sensitivity.points.map((p) => ({ x: p.house_size, y: p.estimate_usd })), xLabel: "sq ft", seriesName: "Estimated sold price",
        marker: d.inputs.house_size ? { x: d.inputs.house_size, label: "Your home" } : null }),
      table: () => ({ columns: ["Living area (sq ft)", "Estimate (USD)"], rows: d.sensitivity.points.map((p) => [fmt.int(p.house_size), fmt.int(p.estimate_usd)]) }) });
    const contrib = chartFrame({ title: "What moved this estimate", subtitle: `The six largest contributions, relative to an average estimate of ${fmt.usd(d.reference_average_usd)} for a reference sample of listings.`, csvName: "estimate_contributions",
      draw: (el) => diverging(el, { positiveLabel: "raises the estimate", negativeLabel: "lowers the estimate", rows: d.contributions.map((c) => ({ label: featureLabel(c.feature), value: c.contribution_usd, detail: c.feature })) }),
      table: () => ({ columns: ["Feature", "Column", "Contribution (USD)"], rows: d.contributions.map((c) => [featureLabel(c.feature), c.feature, fmt.int(c.contribution_usd)]) }),
      note: "SHAP values by permutation sampling, as in the notebook; they vary slightly between runs." });
    const loc = d.locality;
    clear(result,
      h("div", { class: "panel estimate" },
        h("div", null, h("p", { class: "eyebrow" }, `Estimated sold price · ${loc.city}, ${loc.state} ${loc.zip_code}`),
          h("p", { class: "estimate__value" }, fmt.usd(d.estimate_usd)),
          h("p", { class: "lead", style: { marginTop: "8px" } }, `Indicative range ${fmt.usd(d.range_usd[0])} to ${fmt.usd(d.range_usd[1])}: the estimate ± the model's typical error of ${fmt.pct(d.typical_error_pct)}. It is not a prediction interval; half of the model's held-out estimates missed the sold price by more than this.`)),
        h("div", { class: "chips" },
          h("span", { class: "chip chip--static" }, "ZIP median listed price ", h("b", null, fmt.usd(loc.zip_median_asking_usd))),
          h("span", { class: "chip chip--static" }, "Sold records behind this ZIP ", h("b", null, fmt.int(loc.sold_records_in_zip))),
          h("span", { class: "chip chip--static" }, "Evidence level ", h("b", null, loc.price_evidence_level)),
          d.imputed.length ? h("span", { class: "chip chip--static" }, "Imputed ", h("b", null, d.imputed.map(featureLabel).join(", ").toLowerCase())) : null),
        h("p", { class: "caption" }, `A model estimate from ${d.model.model} (${d.model.settings}), computed in ${fmt.seconds(d.seconds)}. It is not a valuation and not a market value.`,
          loc.sold_records_in_zip < 20 ? " This ZIP code has fewer than 20 sold records in training, so the model leans on the city or wider area." : ""),
        h("div", null, h("button", { class: "button button--quiet button--sm", type: "button", onclick: () => { download("groundwork_estimate.json", JSON.stringify(d, null, 2), "application/json"); toast("Estimate saved as JSON"); } }, "Export JSON"))),
      h("div", { class: "grid-2" }, h("div", { class: "panel" }, sens), h("div", { class: "panel" }, contrib)));
  }
}
