// DOM helpers, formatters and small behaviours shared by every view.
// Text is always inserted as text nodes, so values from the data or the model can never inject markup.

const SVG_NS = "http://www.w3.org/2000/svg";
const SVG_TAGS = new Set(["svg", "path", "line", "circle", "rect", "g", "text", "polyline", "polygon", "defs", "clipPath"]);

export function h(tag, attrs, ...children) {
  const el = SVG_TAGS.has(tag) ? document.createElementNS(SVG_NS, tag) : document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") el.setAttribute("class", value);
    else if ((key === "style" || key === "vars") && typeof value === "object") {
      // custom properties (--delay) must go through setProperty; ordinary ones are assigned
      for (const [name, v] of Object.entries(value)) { if (name.startsWith("--")) el.style.setProperty(name, v); else el.style[name] = v; }
    }
    else if (key.startsWith("on") && typeof value === "function") el.addEventListener(key.slice(2), value);
    else if (key === "dataset") Object.assign(el.dataset, value);
    else if (key in el && !SVG_TAGS.has(tag) && typeof value !== "string") el[key] = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  append(el, children);
  return el;
}

export function append(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

export function clear(el, ...children) {
  el.replaceChildren();
  return append(el, children);
}

// ------------------------------------------------------------------ formatters
const nf0 = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
export const fmt = {
  int: (v) => (v === null || v === undefined || Number.isNaN(v) ? "–" : nf0.format(v)),
  num: (v, digits = 1) => (v === null || v === undefined || Number.isNaN(v) ? "–"
    : new Intl.NumberFormat("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(v)),
  usd: (v) => (v === null || v === undefined || Number.isNaN(v) ? "–" : (v < 0 ? "−$" : "$") + nf0.format(Math.abs(v))),
  usdCompact(v) {
    if (v === null || v === undefined || Number.isNaN(v)) return "–";
    const a = Math.abs(v), sign = v < 0 ? "−" : "";
    if (a >= 1e6) return `${sign}$${(a / 1e6).toFixed(a >= 1e7 ? 0 : 1).replace(/\.0$/, "")}M`;
    if (a >= 1e3) return `${sign}$${Math.round(a / 1e3)}K`;
    return `${sign}$${Math.round(a)}`;
  },
  signedUsd: (v) => (v > 0 ? "+" : "") + fmt.usd(v),
  pct: (v, digits = 1) => (v === null || v === undefined || Number.isNaN(v) ? "–" : `${fmt.num(v, digits)}%`),
  signedPct: (v, digits = 1) => (v === null || v === undefined ? "–" : `${v > 0 ? "+" : v < 0 ? "−" : ""}${fmt.num(Math.abs(v), digits)}%`),
  seconds: (v) => (v === null || v === undefined ? "–" : `${fmt.num(v, v < 1 ? 2 : 1)} s`),
  bytes: (v) => (v > 1e6 ? `${(v / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(v / 1e3))} KB`),
};

/** Readable names for the model's feature columns. */
export const FEATURE_LABELS = {
  bed: "Bedrooms", bath: "Bathrooms", house_size: "Living area", acre_lot: "Lot size", total_rooms: "Bedrooms + bathrooms",
  bath_per_bed: "Bathrooms per bedroom", rooms_per_1000sqft: "Rooms per 1,000 sq ft", lot_to_house_ratio: "Lot-to-house ratio",
  loc_state_med: "State median sold price", loc_zip3_med: "ZIP3 median sold price", loc_city_med: "City median sold price",
  loc_city_n: "Sold records in the city", loc_zip3_n: "Sold records in the ZIP3 area", loc_city_size: "Typical home size in the city",
  latitude: "Latitude", longitude: "Longitude", cbd_distance_km: "Distance to the state's largest metro",
  city_centre_distance_km: "Distance to the city centre", size_vs_city: "Size relative to the city's typical home",
};
export const featureLabel = (name) => FEATURE_LABELS[name]
  || (name.startsWith("miss_") ? `Missing flag: ${(FEATURE_LABELS[name.slice(5)] || name.slice(5)).toLowerCase()}` : name);

// ------------------------------------------------------------------ behaviours
const reduceMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

let revealObserver;
/** Fade and lift elements in as they enter the viewport. Children can be staggered with data-stagger. */
export function reveal(root) {
  const targets = root.querySelectorAll(".reveal:not(.is-visible)");
  if (reduceMotion() || !("IntersectionObserver" in window)) {
    targets.forEach((el) => el.classList.add("is-visible"));
    return;
  }
  revealObserver ||= new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      entry.target.classList.add("is-visible");
      entry.target.dispatchEvent(new CustomEvent("revealed"));
      revealObserver.unobserve(entry.target);
    }
  }, { rootMargin: "0px 0px -8% 0px", threshold: 0.08 });
  targets.forEach((el) => revealObserver.observe(el));
}

/** Count a number up once, when its element is revealed. `format` turns the running value into text. */
export function countUp(el, target, format, duration = 1100) {
  const finish = () => { el.textContent = format(target); };
  if (reduceMotion()) return finish();
  el.textContent = format(0);
  const run = () => {
    const start = performance.now();
    const step = (now) => {
      const t = Math.min(1, (now - start) / duration);
      el.textContent = format(target * (1 - Math.pow(1 - t, 4)));
      if (t < 1) requestAnimationFrame(step); else finish();
    };
    requestAnimationFrame(step);
  };
  const host = el.closest(".reveal");
  if (host && !host.classList.contains("is-visible")) host.addEventListener("revealed", run, { once: true });
  else run();
}

export function toast(message, ms = 3200) {
  const el = h("div", { class: "toast", role: "status" }, message);
  document.getElementById("toasts").append(el);
  setTimeout(() => { el.classList.add("is-leaving"); setTimeout(() => el.remove(), 260); }, ms);
}

export function download(filename, content, type = "text/plain") {
  const url = URL.createObjectURL(content instanceof Blob ? content : new Blob([content], { type }));
  const link = h("a", { href: url, download: filename });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

export function toCsv(columns, rows) {
  const cell = (v) => {
    const s = v === null || v === undefined ? "" : String(v);
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  return [columns, ...rows].map((r) => r.map(cell).join(",")).join("\r\n");
}

export function debounce(fn, ms = 250) {
  let timer;
  return (...args) => { clearTimeout(timer); timer = setTimeout(() => fn(...args), ms); };
}

/** A segmented control. `options` is [{value, label}]; `onChange(value)` fires on a new choice. */
export function segmented(options, value, onChange, { small = false, label } = {}) {
  const el = h("div", { class: `segmented${small ? " segmented--sm" : ""}`, role: "group", "aria-label": label });
  const set = (next) => {
    for (const b of el.children) b.setAttribute("aria-pressed", String(b.dataset.value === String(next)));
  };
  for (const option of options) {
    el.append(h("button", { type: "button", dataset: { value: option.value }, onclick: () => { set(option.value); onChange(option.value); } }, option.label));
  }
  set(value);
  el.setValue = set;
  return el;
}

export function notice(message, { error = false, title } = {}) {
  return h("div", { class: `notice${error ? " notice--error" : ""}`, role: error ? "alert" : "note" },
    h("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }, h("circle", { cx: 12, cy: 12, r: 9 }), h("path", { d: "M12 8v5M12 16.2v.3" })),
    h("div", null, title ? h("strong", null, title, " ") : null, message));
}

export function loading(text = "Loading") {
  return h("div", { class: "loading-row", role: "status" }, h("div", { class: "spinner spinner--sm", "aria-hidden": "true" }), text);
}

/** Label + control wrapper that wires the label to the control. */
let fieldCount = 0;
export function field(label, control, { hint } = {}) {
  const id = control.id || `f${++fieldCount}`;
  control.id = id;
  const error = h("span", { class: "field__error", id: `${id}-error`, hidden: true });
  const wrap = h("div", { class: "field" }, h("label", { for: id }, label), control, hint ? h("span", { class: "field__hint" }, hint) : null, error);
  wrap.setError = (message) => {
    error.hidden = !message;
    error.textContent = message || "";
    control.setAttribute("aria-invalid", message ? "true" : "false");
    if (message) control.setAttribute("aria-describedby", error.id); else control.removeAttribute("aria-describedby");
  };
  return wrap;
}
