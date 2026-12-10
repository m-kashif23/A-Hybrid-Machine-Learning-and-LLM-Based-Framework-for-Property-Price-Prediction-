// Charts, built by hand to the data-viz rules this project follows: thin marks, value labels at the tip,
// one shared axis, a legend whenever there are two or more series, a hover and keyboard tooltip on every mark,
// and a table view behind every chart so no value is reachable by hover alone.

import { h, clear, fmt, segmented, download, toCsv } from "./dom.js";

const SERIES = ["var(--series-1)", "var(--series-2)", "var(--series-3)", "var(--series-4)"];
export const seriesColor = (i) => SERIES[i % SERIES.length];
export const MUTED = "var(--series-muted)";

// ------------------------------------------------------------------ tooltip
const tipEl = () => document.getElementById("tooltip");

function place(x, y) {
  const el = tipEl();
  const { width, height } = el.getBoundingClientRect();
  const left = Math.min(window.innerWidth - width - 8, Math.max(8, x + 14));
  const top = y + 18 + height > window.innerHeight ? y - height - 12 : y + 18;
  el.style.left = `${left}px`;
  el.style.top = `${Math.max(8, top)}px`;
}

/** rows: [{value, label, color}] — the value leads, the label follows. */
export function showTip(x, y, rows, title) {
  const el = tipEl();
  clear(el, title ? h("span", null, title) : null, rows.map((row) => h("div", { class: "tooltip__row" },
    row.color ? h("i", { class: "tooltip__key", style: { background: row.color } }) : null,
    h("div", null, h("strong", null, row.value), row.label ? h("span", null, row.label) : null))));
  el.hidden = false;
  place(x, y);
}
export const hideTip = () => { tipEl().hidden = true; };

/** Give a mark a tooltip on hover and on keyboard focus, and an accessible name that says the same thing. */
export function tip(el, content) {
  const data = () => (typeof content === "function" ? content() : content);
  const show = (x, y) => { const d = data(); showTip(x, y, d.rows, d.title); };
  el.tabIndex = 0;
  const d = data();
  el.setAttribute("aria-label", [d.title, ...d.rows.map((r) => `${r.label ? r.label + ": " : ""}${r.value}`)].filter(Boolean).join(". "));
  el.addEventListener("pointerenter", (e) => show(e.clientX, e.clientY));
  el.addEventListener("pointermove", (e) => show(e.clientX, e.clientY));
  el.addEventListener("pointerleave", hideTip);
  el.addEventListener("focus", () => { const r = el.getBoundingClientRect(); show(r.left + r.width / 2, r.top + r.height / 2); });
  el.addEventListener("blur", hideTip);
  return el;
}

export function legend(items, { dots = false } = {}) {
  return h("div", { class: "legend" }, items.map((item) => h("span", { class: "legend__item" },
    h("i", { class: `legend__swatch${dots ? " legend__swatch--dot" : ""}`, style: { background: item.color } }), item.label)));
}

// ------------------------------------------------------------------ frame
/**
 * A titled figure with a Chart / Table switch and a CSV download.
 * spec: { title, subtitle, note, badge, controls:[Node], draw(body), table() -> {columns, rows}, csvName }
 * Returns the element; call `.redraw()` after the data behind `draw` and `table` has changed.
 */
export function chartFrame(spec) {
  const body = h("div", { class: "chart__body" });
  let mode = "chart";
  const redraw = () => {
    hideTip();
    if (mode === "table") {
      const t = spec.table();
      clear(body, plainTable(t.columns, t.rows));
    } else {
      clear(body);
      spec.draw(body);
    }
  };
  const tools = h("div", { class: "chart__tools" });
  if (spec.table) {
    tools.append(
      segmented([{ value: "chart", label: "Chart" }, { value: "table", label: "Table" }], mode, (v) => { mode = v; redraw(); }, { small: true, label: "View" }),
      h("button", { class: "text-button", type: "button", onclick: () => {
        const t = spec.table();
        download(`${spec.csvName || "chart"}.csv`, toCsv(t.columns, t.rows), "text/csv");
      } }, "CSV"));
  }
  const el = h("figure", { class: "chart" },
    h("div", { class: "chart__head" },
      h("div", null, h("h3", { class: "chart__title" }, spec.title), spec.subtitle ? h("p", { class: "chart__subtitle" }, spec.subtitle) : null),
      tools),
    spec.controls?.length ? h("div", { class: "chart__filters" }, spec.controls) : null,
    body,
    spec.note ? h("figcaption", { class: "chart__note" }, spec.note) : null);
  el.redraw = redraw;
  redraw();
  return el;
}

export function plainTable(columns, rows) {
  const numeric = columns.map((_, i) => rows.length > 0 && rows.every((r) => r[i] === "" || r[i] === null || /^[−\-+$]?[\d,.]+ ?(%|s|K|M)?$/.test(String(r[i]))));
  return h("div", { class: "table-wrap" }, h("table", { class: "table table--dense" },
    h("thead", null, h("tr", null, columns.map((c, i) => h("th", { scope: "col", class: numeric[i] ? "is-num" : null }, c)))),
    h("tbody", null, rows.map((r) => h("tr", null, r.map((v, i) => h("td", { class: numeric[i] ? "is-num" : null }, v ?? "–")))))));
}

// ------------------------------------------------------------------ horizontal bars
/** rows: [{label, sub, value, color, emphasis, detail}] */
export function bars(el, { rows, format = fmt.int, max, labelWidth, legendItems, valueWidth = "5.5rem" }) {
  const top = (max ?? Math.max(...rows.map((r) => r.value || 0), 0)) || 1;
  if (legendItems) el.append(legend(legendItems));
  el.append(h("div", { class: "bars", vars: labelWidth ? { "--label-w": labelWidth } : null }, rows.map((row) => {
    const share = Math.max(0, (row.value || 0) / top);
    return tip(h("div", { class: `bars__row${row.emphasis ? " is-emphasis" : ""}` },
      h("div", { class: "bars__label" }, row.label, row.sub ? h("small", null, row.sub) : null),
      h("div", { class: "bars__track" }, h("div", { class: "bars__line" },
        h("span", { class: "bars__bar", style: { width: `calc((100% - ${valueWidth}) * ${share.toFixed(4)})`, background: row.color || SERIES[0] } }),
        h("span", { class: "bars__value" }, row.value === null || row.value === undefined ? "not measured" : format(row.value))))),
      { title: row.label, rows: [{ value: row.value === null || row.value === undefined ? "not measured" : format(row.value), label: row.detail }] });
  })));
}

/** categories: [label]; series: [{name, color, values:[number|null]}] */
export function groupedBars(el, { categories, series, format = fmt.int, max, labelWidth, valueWidth = "5.5rem" }) {
  const top = (max ?? Math.max(...series.flatMap((s) => s.values.map((v) => v || 0)), 0)) || 1;
  el.append(legend(series.map((s) => ({ label: s.name, color: s.color }))));
  el.append(h("div", { class: "bars bars--grouped", vars: labelWidth ? { "--label-w": labelWidth } : null }, categories.map((category, i) =>
    tip(h("div", { class: "bars__row" },
      h("div", { class: "bars__label" }, category),
      h("div", { class: "bars__track" }, series.map((s) => h("div", { class: "bars__line" },
        h("span", { class: "bars__bar", style: { width: `calc((100% - ${valueWidth}) * ${Math.max(0, (s.values[i] || 0) / top).toFixed(4)})`, background: s.color } }),
        h("span", { class: "bars__value" }, s.values[i] === null || s.values[i] === undefined ? "–" : format(s.values[i])))))),
      { title: category, rows: series.map((s) => ({ value: s.values[i] === null || s.values[i] === undefined ? "–" : format(s.values[i]), label: s.name, color: s.color })) }))));
}

// ------------------------------------------------------------------ diverging bars
/** rows: [{label, value}] — positive to the right in blue, negative to the left in red. */
export function diverging(el, { rows, format = fmt.signedUsd, positiveLabel = "raises", negativeLabel = "lowers" }) {
  const top = Math.max(...rows.map((r) => Math.abs(r.value)), 1);
  el.append(legend([{ label: positiveLabel, color: "var(--diverge-pos)" }, { label: negativeLabel, color: "var(--diverge-neg)" }]));
  el.append(h("div", { class: "diverge" }, rows.map((row) => tip(h("div", { class: "diverge__row" },
    h("div", { class: "bars__label" }, row.label, row.sub ? h("small", null, row.sub) : null),
    h("div", { class: "diverge__track" }, h("span", { class: `diverge__bar diverge__bar--${row.value >= 0 ? "pos" : "neg"}`,
      style: { width: `${(Math.abs(row.value) / top * 50).toFixed(2)}%` } })),
    h("div", { class: "bars__value diverge__value" }, format(row.value))),
    { title: row.label, rows: [{ value: format(row.value), label: row.detail }] }))));
}

// ------------------------------------------------------------------ dot plot
/** rows: [{label, values:[a, b], emphasis}]; series: [{name, color}] — both values on one scale. */
export function dotPlot(el, { rows, series, format = fmt.int, labelWidth, tickFormat = format }) {
  const all = rows.flatMap((r) => r.values).filter((v) => v !== null && v !== undefined);
  const lo = Math.min(...all), hi = Math.max(...all), pad = (hi - lo) * 0.06 || 1;
  const min = lo - pad, max = hi + pad;
  const x = (v) => `${((v - min) / (max - min) * 100).toFixed(2)}%`;
  const vars = labelWidth ? { "--label-w": labelWidth } : null;
  el.append(legend(series.map((s) => ({ label: s.name, color: s.color })), { dots: true }));
  el.append(h("div", { class: "dots", vars }, rows.map((row) => {
    const present = row.values.filter((v) => v !== null && v !== undefined);
    return tip(h("div", { class: `dots__row bars__row${row.emphasis ? " is-emphasis" : ""}`, style: { minHeight: "26px" } },
      h("div", { class: "bars__label" }, row.label),
      h("div", { class: "dots__track" },
        present.length === 2 ? h("span", { class: "dots__link", style: { left: x(Math.min(...present)), width: `${(Math.abs(present[0] - present[1]) / (max - min) * 100).toFixed(2)}%` } }) : null,
        row.values.map((v, i) => (v === null || v === undefined ? null : h("span", { class: "dots__mark", style: { left: x(v), background: series[i].color } }))))),
      { title: row.label, rows: row.values.map((v, i) => ({ value: v === null || v === undefined ? "–" : format(v), label: series[i].name, color: series[i].color })) });
  })));
  const ticks = niceTicks(min, max, 4).filter((t) => t >= min && t <= max);
  el.append(h("div", { class: "dots__axis-row", vars }, h("span"), h("div", { class: "dots__axis" }, ticks.map((t) => h("span", { class: "dots__tick", style: { left: x(t) } }, tickFormat(t))))));
}

// ------------------------------------------------------------------ histogram
/** bins: [{from, to, count}] on a log-spaced price axis. */
export function histogram(el, { bins, ticks, tickFormat = fmt.usdCompact, unit = "listings" }) {
  const top = Math.max(...bins.map((b) => b.count), 1);
  const lo = Math.log10(bins[0].from), hi = Math.log10(bins[bins.length - 1].to);
  el.append(h("div", { class: "hist", role: "group", "aria-label": "Histogram" }, bins.map((bin) => tip(
    h("div", { class: "hist__col" }, h("div", { class: "hist__bar", style: { height: `${(bin.count / top * 100).toFixed(2)}%` } })),
    { title: `${tickFormat(bin.from)} to ${tickFormat(bin.to)}`, rows: [{ value: fmt.int(bin.count), label: unit }] }))));
  el.append(h("div", { class: "hist__axis" }, ticks.map((t) => h("span", { class: "hist__tick", style: { left: `${((Math.log10(t) - lo) / (hi - lo) * 100).toFixed(2)}%` } }, tickFormat(t)))));
}

// ------------------------------------------------------------------ segmented bar (part to whole)
/** parts: [{label, value, color, ink}] */
export function segmentedBar(el, { parts, format = fmt.int }) {
  const total = parts.reduce((sum, p) => sum + p.value, 0) || 1;
  el.append(h("div", { class: "segbar", role: "group", "aria-label": "Parts of the whole" }, parts.filter((p) => p.value > 0).map((p) => {
    const share = p.value / total * 100;
    return tip(h("div", { class: "segbar__part", dataset: { ink: p.ink || "light" }, style: { flex: `${p.value} 0 0`, background: p.color } }, share >= 9 ? `${Math.round(share)}%` : ""),
      { title: p.label, rows: [{ value: format(p.value), label: `${fmt.num(share, 1)}% of the total` }] });
  })));
  el.append(h("div", { class: "legend", style: { marginTop: "12px", marginBottom: 0 } }, parts.map((p) => h("span", { class: "legend__item" },
    h("i", { class: "legend__swatch", style: { background: p.color } }), `${p.label} · ${format(p.value)}`))));
}

// ------------------------------------------------------------------ line chart
function niceTicks(min, max, count) {
  const span = max - min || 1, raw = span / count, power = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= raw);
  const out = [];
  for (let t = Math.ceil(min / step) * step; t <= max + step * 1e-6; t += step) out.push(Math.round(t / step) * step);
  return out;
}

/** points: [{x, y}] sorted by x; marker: {x, label} marks the reader's own value. */
export function lineChart(el, { points, xFormat = fmt.int, yFormat = fmt.usdCompact, valueFormat = fmt.usd, xLabel, yLabel, marker, seriesName }) {
  const wrap = h("div", { class: "line-chart" });
  el.append(wrap);
  const height = 260, m = { top: 16, right: 16, bottom: 34, left: 58 };
  let observer;

  const draw = () => {
    const width = Math.max(280, wrap.clientWidth);
    const xs = points.map((p) => p.x), ys = points.map((p) => p.y);
    const x0 = Math.min(...xs), x1 = Math.max(...xs);
    const yTicks = niceTicks(Math.min(...ys), Math.max(...ys), 4);
    const y0 = Math.min(yTicks[0], Math.min(...ys)), y1 = Math.max(yTicks[yTicks.length - 1], Math.max(...ys));
    const px = (v) => m.left + (v - x0) / (x1 - x0 || 1) * (width - m.left - m.right);
    const py = (v) => height - m.bottom - (v - y0) / (y1 - y0 || 1) * (height - m.top - m.bottom);
    const path = points.map((p, i) => `${i ? "L" : "M"}${px(p.x).toFixed(1)},${py(p.y).toFixed(1)}`).join("");
    const cross = h("line", { class: "cross", y1: m.top, y2: height - m.bottom, visibility: "hidden" });
    const dot = h("circle", { class: "dot", r: 5, visibility: "hidden" });
    const svg = h("svg", { viewBox: `0 0 ${width} ${height}`, role: "img", tabindex: 0,
      "aria-label": `${seriesName || "Line chart"}: ${valueFormat(points[0].y)} at ${xFormat(points[0].x)} to ${valueFormat(points[points.length - 1].y)} at ${xFormat(points[points.length - 1].x)}. Use the arrow keys to read values.` },
      yTicks.map((t) => h("line", { class: "grid", x1: m.left, x2: width - m.right, y1: py(t), y2: py(t) })),
      yTicks.map((t) => h("text", { class: "tick", x: m.left - 10, y: py(t) + 4, "text-anchor": "end" }, yFormat(t))),
      h("line", { class: "axis", x1: m.left, x2: width - m.right, y1: height - m.bottom, y2: height - m.bottom }),
      niceTicks(x0, x1, width < 480 ? 3 : 6).map((t) => h("text", { class: "tick", x: px(t), y: height - m.bottom + 18, "text-anchor": "middle" }, xFormat(t))),
      xLabel ? h("text", { class: "tick", x: width - m.right, y: height - 2, "text-anchor": "end" }, xLabel) : null,
      yLabel ? h("text", { class: "tick", x: 0, y: 10 }, yLabel) : null,
      h("path", { class: "area", d: `${path}L${px(x1).toFixed(1)},${height - m.bottom}L${px(x0).toFixed(1)},${height - m.bottom}Z` }),
      h("path", { class: "line", d: path }),
      cross, dot);
    if (marker) {
      const nearest = points.reduce((a, b) => (Math.abs(b.x - marker.x) < Math.abs(a.x - marker.x) ? b : a));
      const flip = px(nearest.x) > width - 150;
      svg.append(h("circle", { class: "marker", cx: px(nearest.x), cy: py(nearest.y), r: 6 }),
        h("text", { class: "marker-label", x: px(nearest.x) + (flip ? -12 : 12), y: py(nearest.y) - 10, "text-anchor": flip ? "end" : "start" }, marker.label));
    }
    let index = -1;
    const focus = (i) => {
      index = Math.max(0, Math.min(points.length - 1, i));
      const p = points[index], box = svg.getBoundingClientRect(), scale = box.width / width;
      cross.setAttribute("x1", px(p.x)); cross.setAttribute("x2", px(p.x)); cross.setAttribute("visibility", "visible");
      dot.setAttribute("cx", px(p.x)); dot.setAttribute("cy", py(p.y)); dot.setAttribute("visibility", "visible");
      showTip(box.left + px(p.x) * scale, box.top + py(p.y) * scale, [{ value: valueFormat(p.y), label: seriesName, color: "var(--series-1)" }], `${xFormat(p.x)}${xLabel ? " " + xLabel : ""}`);
    };
    const blur = () => { cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); hideTip(); };
    svg.addEventListener("pointermove", (e) => {
      const box = svg.getBoundingClientRect(), value = x0 + ((e.clientX - box.left) / box.width * width - m.left) / (width - m.left - m.right) * (x1 - x0);
      focus(points.reduce((best, p, i) => (Math.abs(p.x - value) < Math.abs(points[best].x - value) ? i : best), 0));
    });
    svg.addEventListener("pointerleave", blur);
    svg.addEventListener("blur", blur);
    svg.addEventListener("keydown", (e) => {
      if (e.key === "ArrowRight" || e.key === "ArrowLeft") { e.preventDefault(); focus(index + (e.key === "ArrowRight" ? 1 : -1)); }
    });
    clear(wrap, svg);
  };

  draw();
  if ("ResizeObserver" in window) {
    let last = wrap.clientWidth;
    observer = new ResizeObserver(() => { if (wrap.isConnected && Math.abs(wrap.clientWidth - last) > 4) { last = wrap.clientWidth; draw(); } });
    observer.observe(wrap);
  }
}

// ------------------------------------------------------------------ sortable data table
/**
 * columns: [{key, label, numeric, format(value, row), sortable}]; rows: [object].
 * Sorting happens in the browser unless `onSort(key, descending)` is given (server-side sorting).
 * With `onRow(row)` a row can be picked by click or Enter; `rowKey(row)` keeps the pick across re-sorting.
 */
let tableCaptions = 0;

export function dataTable({ columns, rows, sort, descending = false, onSort, emphasis, dense = false, caption, onRow, rowKey }) {
  let picked = null;
  const state = { sort, descending };
  const wrap = h("div", { class: "table-wrap" });
  // The caption is a paragraph after the table, not a <caption>: a <caption> is as wide as the whole table, so on a
  // table that scrolls sideways its end was cut off. The paragraph wraps at the visible width and stays in view.
  const captionId = caption ? `table-caption-${++tableCaptions}` : null;
  const render = () => {
    let shown = rows;
    if (!onSort && state.sort) {
      const column = columns.find((c) => c.key === state.sort);
      shown = [...rows].sort((a, b) => {
        const x = a[state.sort], y = b[state.sort];
        if (x === null || x === undefined || x === "") return 1;
        if (y === null || y === undefined || y === "") return -1;
        const order = column?.numeric ? Number(x) - Number(y) : String(x).localeCompare(String(y), undefined, { numeric: true });
        return state.descending ? -order : order;
      });
    }
    clear(wrap, h("table", { class: `table${dense ? " table--dense" : ""}${onRow ? " table--pickable" : ""}`, "aria-describedby": captionId },
      h("thead", null, h("tr", null, columns.map((c) => {
        const active = state.sort === c.key;
        const th = h("th", { scope: "col", class: c.numeric ? "is-num" : null, "aria-sort": active ? (state.descending ? "descending" : "ascending") : null });
        if (c.sortable === false) th.append(c.label);
        else th.append(h("button", { type: "button", title: `Sort by ${c.label}`, onclick: () => {
          state.descending = active ? !state.descending : Boolean(c.numeric);
          state.sort = c.key;
          if (onSort) onSort(state.sort, state.descending); else render();
        } }, c.label, h("span", { class: "sort", "aria-hidden": "true" }, active ? (state.descending ? "▼" : "▲") : "↕")));
        return th;
      }))),
      h("tbody", null, shown.map((row) => h("tr", {
        class: [emphasis?.(row) ? "is-emphasis" : null, onRow && rowKey && String(rowKey(row)) === picked ? "is-selected" : null].filter(Boolean).join(" ") || null,
        dataset: rowKey ? { key: String(rowKey(row)) } : undefined,
        tabindex: onRow ? 0 : null,
        onclick: onRow ? (e) => { if (e.target.closest("a, button")) return; picked = rowKey ? String(rowKey(row)) : null; onRow(row); } : null,
        onkeydown: onRow ? (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); picked = rowKey ? String(rowKey(row)) : null; onRow(row); } } : null,
      }, columns.map((c) => {
        const value = row[c.key];
        const content = c.format ? c.format(value, row) : (value === null || value === undefined || value === "" ? "–" : value);
        return h("td", { class: c.numeric ? "is-num" : null }, content);
      }))))),
      caption ? h("p", { id: captionId, class: "micro table-caption" }, caption) : null);
  };
  render();
  wrap.setSort = (key, desc) => { state.sort = key; state.descending = desc; };
  return wrap;
}
