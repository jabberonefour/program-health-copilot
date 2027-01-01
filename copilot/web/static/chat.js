import { el, getJSON, loadHeading, makeCiter, sourceButton } from "./common.js";

const log = document.getElementById("log");
const form = document.getElementById("ask");
const input = document.getElementById("question");
const button = form.querySelector("button");
const clear = document.getElementById("clear");
const suggestions = document.getElementById("suggestions");
let key, history = [];

function reply(r) {
  if (r.mode === "search") {
    return el("div", {}, el("p", {}, r.sources.length ? "No AI key is set up, so here are the closest sources instead of an answer:"
      : "No AI key is set up, and no source shares a word with that question."),
    el("ul", {}, ...r.sources.map((s) => el("li", {}, sourceButton(s)))));
  }
  const out = el("div", {});
  if (!r.answered) out.append(el("p", {}, "The project's sources don't answer this." + (r.claims.length ? " What they do say:" : "")));
  if (r.claims.length) out.append(makeCiter()(r.claims));
  if (r.dropped_claims.length) {
    out.append(el("p", { className: "muted small" }, "Part of the answer failed the source check and was left out."));
  }
  return out;
}

function addTurn(question, body) {
  const turn = el("div", { className: "turn" }, el("p", { className: "asked" }, question), body);
  log.append(turn);
  return turn;
}

function remember() {
  // Kept for this browser tab only, so a visit to the dashboard doesn't lose the chat.
  try { sessionStorage.setItem(key, JSON.stringify(history)); } catch { /* private mode: nothing to keep */ }
  clear.hidden = !history.length;
}

async function ask(question) {
  const waiting = el("p", { className: "muted" }, "Reading the project's sources. This can take up to a minute.");
  const turn = addTurn(question, waiting);
  button.disabled = true;
  suggestions.hidden = true;
  turn.scrollIntoView({ block: "nearest" });
  try {
    const result = await getJSON("/api/ask", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question }),
    });
    waiting.replaceWith(reply(result));
    history.push(result);
    remember();
  } catch (e) {
    waiting.replaceWith(el("p", {}, `That question didn't go through. ${e.message}`));
    if (!input.value) input.value = question;
  } finally {
    button.disabled = false;
    turn.scrollIntoView({ block: "nearest" });
    input.focus();
  }
}

form.onsubmit = (e) => {
  e.preventDefault();
  const question = input.value.trim();
  if (!question || button.disabled) return;
  input.value = "";
  ask(question);
};

clear.onclick = () => {
  history = [];
  remember();
  log.replaceChildren();
  suggestions.hidden = false;
  input.focus();
};

try {
  const project = await loadHeading();
  key = `chat:${project.project}:${project.as_of}`;
  input.maxLength = project.max_question_chars;
  if (!project.model_ready) {
    document.getElementById("notice").append(el("div", { className: "notice" }, "No AI key is set up. Add ",
      el("code", {}, "GEMINI_API_KEY"), " to your ", el("code", {}, ".env"), " file and restart to get written answers. Search works without it."));
  }
  suggestions.append(...project.suggestions.map((q) =>
    el("button", { type: "button", onclick: () => { if (!button.disabled) ask(q); } }, q)));
  try { history = JSON.parse(sessionStorage.getItem(key)) || []; } catch { history = []; }
  for (const r of history) addTurn(r.question, reply(r));
  suggestions.hidden = history.length > 0;
  clear.hidden = !history.length;
} catch (e) {
  document.getElementById("project").textContent = "The chat didn't load";
  document.getElementById("notice").textContent = e.message;
  button.disabled = true;
}
