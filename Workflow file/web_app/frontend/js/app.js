// Application shell: routing, navigation, theme, and the status of this app's backend.
// Each section is a module under views/ that is loaded the first time it is opened.

import { h, clear, reveal, notice, fmt } from "./lib/dom.js";
import { get, whenReady } from "./lib/api.js";
import { hideTip } from "./lib/charts.js";

export const PROJECT_TITLE = "A Hybrid Machine Learning and LLM-Based Framework for Property Price Prediction and Locality Recommendation";
const ROUTES = {
  overview: { title: "Overview", load: () => import("./views/overview.js") },
  search: { title: "Search", load: () => import("./views/search.js") },
  insights: { title: "Notebook insights", load: () => import("./views/insights.js") },
  data: { title: "Data explorer", load: () => import("./views/data.js") },
  model: { title: "Model performance", load: () => import("./views/model.js") },
  assistant: { title: "Assistant", load: () => import("./views/assistant.js") },
  reports: { title: "Reports and exports", load: () => import("./views/reports.js") },
};

const main = document.getElementById("view");
const nav = document.getElementById("nav");
const state = { route: null, cleanup: null, health: null, token: 0 };

// ------------------------------------------------------------------ backend status
let resolveReady;
const ready = new Promise((resolve) => { resolveReady = resolve; });
const healthListeners = new Set();

function describe(health) {
  if (!health) return { state: "error", text: "Offline" };
  if (health.status === "loading") return { state: "loading", text: "Loading model" };
  if (health.status === "error") return { state: "error", text: "Artefacts missing" };
  return health.llm.configured ? { state: "ready", text: "App online" } : { state: "ready", text: "App online · no LLM key" };
}

function paintStatus(health) {
  state.health = health;
  const button = document.getElementById("status"), d = describe(health);
  button.dataset.state = d.state;
  button.querySelector(".status__text").textContent = d.text;
  button.title = "Status of this app's server (not market data)";
  healthListeners.forEach((fn) => fn(health));
  const panel = document.getElementById("status-panel");
  if (!panel.hidden) fillStatusPanel(panel);
}

function fillStatusPanel(panel) {
  const hlt = state.health;
  const rows = !hlt ? [["Server", "not reachable"]] : [
    ["Pipeline", hlt.status === "ready" ? `ready (loaded in ${hlt.load_seconds} s)` : hlt.status === "loading" ? "loading the inventory and the price model" : "unavailable"],
    hlt.inventory_rows ? ["Inventory", `${fmt.int(hlt.inventory_rows)} for-sale listings`] : null,
    hlt.model?.model ? ["Price model", `${hlt.model.model}, ${hlt.model.target_treatment} target`] : null,
    hlt.model?.run_date ? ["Notebook run", hlt.model.run_date] : null,
    ["Language model", hlt.llm.configured ? (hlt.llm.model || "configured") : "not configured"],
    hlt.llm.configured ? ["Key read from", hlt.llm.key_source] : ["To enable it", `set ${hlt.llm.variable} on the server`],
  ].filter(Boolean);
  clear(panel,
    h("strong", null, "System status"),
    h("dl", null, rows.flatMap(([k, v]) => [h("dt", null, k), h("dd", null, v)])),
    hlt?.detail ? h("p", { class: "micro", style: { marginTop: "12px" } }, hlt.detail) : null,
    h("p", { class: "micro", style: { marginTop: "12px" } }, "This badge shows whether the app's server is running. The prices it serves are not live market data: they come from 2021–2022 sold-status records and listings with unknown observation dates."),
    h("p", { class: "micro", style: { marginTop: "8px" } }, "The API key stays on the server and is never sent to this page."));
}

async function watchHealth() {
  try {
    const health = await whenReady(paintStatus);
    resolveReady(health);
  } catch {
    paintStatus(null);
    setTimeout(watchHealth, 4000);
  }
}

// ------------------------------------------------------------------ routing
function parseHash() {
  const raw = location.hash.replace(/^#\/?/, "");
  const [path, search = ""] = raw.split("?");
  let [route, sub = ""] = path.split("/");
  if (route === "studio") {                      // the old address of the Search page
    route = "search";
    history.replaceState(null, "", `#/search${sub ? "/" + sub : ""}${search ? "?" + search : ""}`);
  }
  return { route: ROUTES[route] ? route : "overview", sub, params: new URLSearchParams(search) };
}

export function navigate(route, { sub = "", params } = {}) {
  const search = params ? `?${new URLSearchParams(params)}` : "";
  location.hash = `#/${route}${sub ? "/" + sub : ""}${search}`;
}

async function show() {
  const { route, sub, params } = parseHash();
  nav.classList.remove("is-open");
  document.getElementById("menu-toggle").setAttribute("aria-expanded", "false");
  for (const link of document.querySelectorAll("[data-route]")) {
    if (link.dataset.route === route) link.setAttribute("aria-current", "page"); else link.removeAttribute("aria-current");
  }
  if (route === state.route && state.onSub) { state.onSub(sub, params); return; }   // same section: let the view move within itself

  const token = ++state.token;
  hideTip();
  state.cleanup?.();
  state.cleanup = null; state.onSub = null; state.route = route;
  document.title = `${ROUTES[route].title} · ${PROJECT_TITLE}`;
  const old = main.querySelector(".view");
  if (old) { old.classList.add("is-leaving"); await new Promise((r) => setTimeout(r, 130)); }
  if (token !== state.token) return;

  const view = h("div", { class: "view", dataset: { view: route } });
  clear(main, view);
  window.scrollTo(0, 0);
  const waiting = setTimeout(() => { if (!view.childElementCount) view.append(h("div", { class: "boot", role: "status" }, h("div", { class: "spinner" }), h("p", null, `Opening ${ROUTES[route].title.toLowerCase()}`))); }, 180);
  try {
    const module = await ROUTES[route].load();
    if (token !== state.token) return;
    clearTimeout(waiting);
    clear(view);
    const ctx = { sub, params, ready, navigate, health: () => state.health, onHealth: (fn) => { healthListeners.add(fn); return () => healthListeners.delete(fn); } };
    const result = await module.default(view, ctx);
    if (token !== state.token) { result?.cleanup?.(); return; }
    state.cleanup = result?.cleanup || null;
    state.onSub = result?.onSub || null;
    reveal(view);
    if (sub && state.onSub) requestAnimationFrame(() => state.onSub(sub, params));
    main.focus({ preventScroll: true });
  } catch (error) {
    clearTimeout(waiting);
    if (token !== state.token) return;
    console.error(error);
    clear(view, h("div", { class: "container section" }, h("div", { class: "stack" },
      h("h1", { class: "display-3" }, "This section could not be opened."),
      notice(error.message || "An unexpected error occurred.", { error: true }),
      h("button", { class: "button button--quiet", type: "button", onclick: () => { state.route = null; show(); } }, "Try again"))));
  }
}

// ------------------------------------------------------------------ chrome
function initTheme() {
  const button = document.getElementById("theme-toggle"), root = document.documentElement;
  const current = () => root.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  const label = () => button.setAttribute("aria-label", `Switch to ${current() === "dark" ? "light" : "dark"} theme`);
  button.addEventListener("click", () => {
    const next = current() === "dark" ? "light" : "dark";
    root.dataset.theme = next;
    try { localStorage.setItem("groundwork-theme", next); } catch { /* storage blocked */ }
    label();
    window.dispatchEvent(new CustomEvent("themechange"));
  });
  label();
}

function initChrome() {
  const menu = document.getElementById("menu-toggle");
  menu.addEventListener("click", () => {
    const open = nav.classList.toggle("is-open");
    menu.setAttribute("aria-expanded", String(open));
    menu.setAttribute("aria-label", open ? "Close menu" : "Open menu");
  });
  const onScroll = () => nav.classList.toggle("is-scrolled", window.scrollY > 8);
  window.addEventListener("scroll", onScroll, { passive: true });
  onScroll();

  const status = document.getElementById("status"), panel = document.getElementById("status-panel");
  const close = () => { panel.hidden = true; status.setAttribute("aria-expanded", "false"); };
  status.addEventListener("click", (event) => {
    event.stopPropagation();
    if (panel.hidden) { fillStatusPanel(panel); panel.hidden = false; status.setAttribute("aria-expanded", "true"); } else close();
  });
  document.addEventListener("click", (event) => { if (!panel.hidden && !panel.contains(event.target)) close(); });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    close();
    if (nav.classList.contains("is-open")) menu.click();
  });

  get("/api/overview", { cached: true }).then((o) => {
    document.getElementById("footer-meta").textContent =
      `Notebook run with reference date ${o.run.reference_date} · random seed ${o.run.seed} · ${o.run.tables} tables and ${o.run.figures} figures · dataset checksum ${o.run.dataset_sha256.slice(0, 12)}…`;
  }).catch(() => {});
}

initTheme();
initChrome();
watchHealth();
window.addEventListener("hashchange", show);
show();
