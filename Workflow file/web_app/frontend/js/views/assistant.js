// AI assistant: questions about the notebook, the data, the model and the results.
// The browser talks to /api/chat only; the backend retrieves project passages, calls the language model
// with the server-side key and streams the answer back. Each answer lists the passages it was given.

import { h, clear, notice, download, toast } from "../lib/dom.js";
import { stream, ApiError } from "../lib/api.js";
import { renderMarkdown } from "../lib/markdown.js";

const SUGGESTIONS = [
  "Which model was selected, and how accurate is it?",
  "How was data leakage prevented during validation?",
  "How does the proposed ranker compare with the baselines?",
  "What does grounding change in the explanations?",
  "Which results still need labels from people?",
  "Where does the price model make its largest errors?",
];
const thread = [];          // kept while the page stays open, so leaving the section does not lose the conversation

export default async function render(root, ctx) {
  let controller = null, streaming = false;
  const list = h("div", { class: "chat__thread", role: "log", "aria-live": "polite", "aria-label": "Conversation" });
  const input = h("textarea", { class: "textarea chat__input", rows: 1, maxlength: 2000, placeholder: "Ask about the notebook, the data or the results", "aria-label": "Your question" });
  const send = h("button", { class: "button chat__send", type: "submit" }, "Ask");
  const status = h("div");
  const tools = h("div", { class: "chat__tools" });
  const form = h("form", { class: "chat__composer", onsubmit: (e) => { e.preventDefault(); if (streaming) controller?.abort(); else ask(input.value); } }, input, send);
  const intro = h("div", { class: "chat__intro" },
    h("h1", { class: "display-2" }, "Ask about the project."),
    h("p", { class: "lead" }, "Answers are written by the language model from passages retrieved out of the notebook, its results and its tables, and each answer shows the passages it was given."),
    h("div", { class: "chips", style: { marginTop: "32px" } }, SUGGESTIONS.map((q) => h("button", { class: "chip", type: "button", onclick: () => ask(q) }, q))));
  root.append(h("div", { class: "container container--narrow chat" }, intro, list, h("div", { class: "chat__dock" }, status, form, tools,
    h("p", { class: "micro", style: { textAlign: "center" } }, "The assistant answers from project material only. It can be wrong; check the cited source. It gives no financial advice."))));

  const autosize = () => { input.style.height = "auto"; input.style.height = `${Math.min(180, input.scrollHeight)}px`; };
  input.addEventListener("input", autosize);
  input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); } });

  const configured = () => Boolean(ctx.health()?.llm.configured);
  const paintStatus = () => {
    const health = ctx.health();
    if (!health) return;
    const off = !configured();
    clear(status, off ? notice(`Set ${health.llm.variable} in the server's environment or in web_app/.env, then ask again. No restart is needed.`, { title: "The assistant needs a language-model key." }) : null);
    input.disabled = off; send.disabled = off && !streaming;
  };
  const stopWatching = ctx.onHealth(paintStatus);
  paintStatus();

  const paintTools = () => clear(tools, thread.length ? [
    h("button", { class: "text-button", type: "button", disabled: streaming, onclick: () => { thread.length = 0; paintThread(); paintTools(); input.focus(); } }, "New conversation"),
    h("button", { class: "text-button", type: "button", onclick: () => {
      const text = thread.map((m) => `## ${m.role === "user" ? "Question" : "Answer"}\n\n${m.content}${m.sources?.length ? `\n\nSources: ${m.sources.map((s) => `[${s.n}] ${s.title}`).join("; ")}` : ""}`).join("\n\n");
      download("groundwork_conversation.md", `# Groundwork assistant conversation\n\n${text}\n`, "text/markdown");
      toast("Conversation saved as Markdown");
    } }, "Export conversation")] : null);

  function bubble(message) {
    if (message.role === "user") return h("div", { class: "chat__message chat__message--user" }, h("p", null, message.content));
    const body = h("div", { class: "chat__answer prose" }), sources = h("div", { class: "chat__sources" }), excerpt = h("div", { class: "chat__excerpt", hidden: true });
    const showSource = (n) => {
      const source = message.sources?.find((s) => s.n === n);
      if (!source) return;
      const open = !excerpt.hidden && excerpt.dataset.n === String(n);
      excerpt.hidden = open; excerpt.dataset.n = n;
      clear(excerpt, h("strong", null, `[${n}] ${source.title}`), h("span", { class: "micro" }, source.origin), h("pre", null, source.excerpt + (source.excerpt.length >= 700 ? " …" : "")));
      sources.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(!open && b.dataset.n === String(n))));
    };
    const el = h("div", { class: "chat__message chat__message--assistant" }, body, sources, excerpt);
    el.update = () => {
      clear(body, message.error ? notice(message.error, { error: true, title: "No answer." }) : null,
        message.content ? renderMarkdown(message.content, showSource) : null,
        message.pending && !message.error ? h("span", { class: message.content ? "chat__caret" : "chat__thinking", "aria-hidden": "true" }, message.content ? "" : "Reading the project material") : null,
        message.stopped ? h("p", { class: "micro" }, "Stopped.") : null,
        message.error && message.retry ? h("button", { class: "button button--quiet button--sm", type: "button", onclick: message.retry }, "Try again") : null);
      clear(sources, message.sources?.length && !message.pending ? [h("span", { class: "micro" }, "Passages given to the model"),
        ...message.sources.map((s) => h("button", { class: "chip", type: "button", dataset: { n: s.n }, "aria-pressed": "false", onclick: () => showSource(s.n) }, `${s.n} · ${s.title}`))] : null);
    };
    el.update();
    return el;
  }

  function paintThread() {
    intro.hidden = thread.length > 0;
    clear(list, thread.map((m) => (m.element = bubble(m))));
  }
  const nearBottom = () => window.innerHeight + window.scrollY > document.documentElement.scrollHeight - 260;
  const toBottom = () => window.scrollTo(0, document.documentElement.scrollHeight);

  async function ask(text) {
    const question = (text || "").trim();
    if (!question || streaming || !configured()) return;
    input.value = ""; autosize();
    thread.push({ role: "user", content: question });
    const answer = { role: "assistant", content: "", pending: true, sources: [] };
    thread.push(answer);
    paintThread(); paintTools(); toBottom();
    streaming = true; send.textContent = "Stop"; send.classList.add("button--quiet");
    controller = new AbortController();
    let frame = 0;
    const refresh = () => { if (!frame) frame = requestAnimationFrame(() => { frame = 0; const stick = nearBottom(); answer.element.update(); if (stick) toBottom(); }); };
    try {
      // The server uses the last 12 messages; sending only those keeps a long conversation within its limits.
      const history = thread.filter((m) => m !== answer && !m.error && m.content).slice(-12).map((m) => ({ role: m.role, content: m.content.slice(0, m.role === "user" ? 2000 : 8000) }));
      await stream("/api/chat", { messages: history }, {
        sources: (d) => { answer.sources = d.sources; answer.model = d.model; },
        delta: (d) => { answer.content += d.text; refresh(); },
        error: (d) => { answer.error = d.message; },
        done: (d) => { answer.seconds = d.seconds; },
      }, controller.signal);
      if (!answer.content && !answer.error) answer.error = "The language model returned an empty answer.";
    } catch (error) {
      if (error.name === "AbortError") answer.stopped = true;
      else answer.error = error instanceof ApiError ? error.message : "The connection was interrupted before the answer finished.";
    }
    if (answer.error) {
      answer.retry = () => { thread.splice(thread.indexOf(answer) - 1, 2); paintThread(); ask(question); };
    }
    answer.pending = false; streaming = false; controller = null;
    send.textContent = "Ask"; send.classList.remove("button--quiet");
    cancelAnimationFrame(frame);
    answer.element.update(); paintTools(); paintStatus();
    if (!matchMedia("(pointer: coarse)").matches) input.focus();
  }

  paintThread(); paintTools();
  return { cleanup: () => { controller?.abort(); stopWatching(); } };
}
