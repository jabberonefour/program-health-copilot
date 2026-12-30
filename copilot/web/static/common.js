// Everything from the project or the model goes in as text, never as HTML.
export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key in node) node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined && c !== ""));
  return node;
}

export async function getJSON(url, options) {
  let response;
  try {
    response = await fetch(url, options);
  } catch {
    throw new Error("Can't reach the copilot. Check that it is still running in Terminal.");
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    throw new Error(typeof data?.detail === "string" ? data.detail : `Something went wrong (error ${response.status}).`);
  }
  return data;
}

const DAY = { month: "long", day: "numeric", year: "numeric", timeZone: "UTC" };
export const day = (iso) => new Date(iso).toLocaleDateString("en-US", DAY);

export async function loadHeading() {
  const project = await getJSON("/api/project");
  document.getElementById("project").textContent = project.project;
  document.getElementById("as-of").textContent =
    `As of ${day(project.as_of)}` + (project.sample ? ". Sample project: the people, clinics and events are invented." : "");
  return project;
}

function highlight(text, quote) {
  if (!quote) return [text];
  const pattern = quote.trim().replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
    .replace(/['\u2018\u2019]/g, "['\u2018\u2019]").replace(/["\u201c\u201d]/g, '["\u201c\u201d]').replace(/\s+/g, "\\s+");
  const found = new RegExp(pattern, "i").exec(text);
  if (!found) return [text];
  const end = found.index + found[0].length;
  return [text.slice(0, found.index), el("mark", {}, found[0]), text.slice(end)];
}

export async function openSource(source, title, quote) {
  const body = el("div", { className: "text" }, "Loading…");
  const heading = el("h2", {}, title);
  heading.style.margin = 0;
  const close = el("button", { type: "button", className: "plain-button" }, "Close");
  const dialog = el("dialog", { "aria-label": title }, el("div", { className: "head" }, heading, close), body);
  close.onclick = () => dialog.close();
  dialog.onclick = (e) => { if (e.target === dialog) dialog.close(); };
  dialog.onclose = () => dialog.remove();
  document.body.append(dialog);
  dialog.showModal();
  try {
    const data = await getJSON(`/api/source?id=${encodeURIComponent(source)}`);
    // A meeting note has one title per section. Show the cited section when there is one.
    const cited = data.pieces.filter((p) => p.title === title);
    body.replaceChildren(...(cited.length ? cited : data.pieces).map((p) => el("pre", {}, ...highlight(p.text, quote))));
    if (data.link) body.append(el("a", { href: data.link, target: "_blank", rel: "noopener" }, "Open the original"));
    body.querySelector("mark")?.scrollIntoView({ block: "center" });
  } catch (e) {
    body.textContent = e.message;
  }
}

export function sourceButton({ source, title }) {
  if (!source) return el("span", {}, title);
  return el("button", { type: "button", className: "linklike", onclick: () => openSource(source, title) }, title);
}

// Numbers each source once, in the order it is first cited.
export function makeCiter() {
  const seen = [];
  return function claimList(claims) {
    return el("ul", { className: "claims" }, ...claims.map((claim) => {
      const buttons = claim.citations.map((c) => {
        const key = `${c.source}|${c.title}`;
        if (!seen.includes(key)) seen.push(key);
        const n = seen.indexOf(key) + 1;
        return el("button", { type: "button", className: "cite", title: c.title, "aria-label": `Source ${n}: ${c.title}`,
          onclick: () => openSource(c.source, c.title, c.quote) }, String(n));
      });
      return el("li", {}, claim.text, " ", ...buttons);
    }));
  };
}
