import { day, el, getJSON, loadHeading, makeCiter, sourceButton } from "./common.js";

const STATUS = { red: "Red", yellow: "Yellow", green: "Green" };
const SEVERITY = { high: "High", medium: "Medium", low: "Low" };
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const icon = (kind) => el("span", { className: `icon ${kind}`, "aria-hidden": "true" });

function overview(d) {
  const lost = d.deductions.map((x) => `${x.count} ${x.severity} × ${x.points}`).join(", ");
  const stat = (value, label) => el("div", {}, el("b", {}, String(value)), el("span", { className: "muted small" }, label));
  return el("div", { className: "panel" },
    el("div", { className: "status" }, icon(d.status), STATUS[d.status]),
    el("div", { className: "score" }, el("b", {}, String(d.score)), el("span", { className: "muted" }, "out of 100")),
    el("p", { className: "muted small" }, lost ? `Points lost to risks: ${lost}.` : "No risks flagged."),
    el("div", { className: "stats" }, stat(d.stats.open_issues, "open issues"), stat(d.stats.open_prs, "open pull requests"),
      stat(d.stats.closed_last_7_days, "closed in the last 7 days")));
}

function meter(percent, label) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  const bar = document.createElementNS(ns, "rect");
  bar.setAttribute("width", `${percent}%`);
  bar.setAttribute("height", "100%");
  bar.setAttribute("rx", "4");
  svg.append(bar);
  return el("div", { className: "meter", role: "meter", "aria-valuemin": "0", "aria-valuemax": "100",
    "aria-valuenow": String(percent), "aria-label": label }, svg);
}

function milestones(list) {
  const FLAGS = { milestone_overdue: ["high", "Overdue"], milestone_at_risk: ["medium", "At risk"] };
  return el("div", { className: "panel" }, el("h2", {}, "Milestones"), ...list.map((m) => {
    const flag = FLAGS[m.flag];
    return el("div", { className: "milestone" },
      el("div", { className: "row" }, sourceButton(m),
        flag ? el("span", { className: "severity" }, icon(flag[0]), flag[1]) : null),
      meter(m.percent, `${m.title} progress`),
      el("p", { className: "muted small" },
        `${m.percent}% done, ${m.open} open. ` + (m.due_on ? `Due ${day(m.due_on)}.` : "No due date.")));
  }));
}

function explanation(note, claimList) {
  if (!note?.claims.length) return [];
  return [claimList(note.claims), note.next_step ? el("p", {}, el("b", {}, "Suggested next step: "), note.next_step) : null];
}

function risk(r, note, claimList) {
  return el("details", { className: "risk" },
    el("summary", {}, el("span", { className: "severity" }, icon(r.severity), SEVERITY[r.severity]), el("h3", {}, r.summary)),
    el("div", { className: "body" }, ...explanation(note, claimList),
      r.evidence.length ? el("div", { className: "refs" }, el("span", { className: "muted" }, "Based on:"),
        ...r.evidence.map(sourceButton)) : null));
}

function reportNotice(state) {
  const text = state === "outdated"
    ? "The saved report was written for different data, so it isn't shown. "
    : "No written report has been saved yet, so this page shows only what the rules found. ";
  return el("div", { className: "notice" }, text, "To add the explanations, run ", el("code", {}, "report --save"),
    ". The README has the full command.");
}

function reportFooter(report) {
  const u = report.usage;
  const parts = [];
  if (u) parts.push(`Explanations written by ${u.model}.`);
  parts.push("Each quote was checked against its source, but a real quote can still be misread. Open the numbered sources to confirm.");
  if (report.dropped_claims.length) parts.push(`${plural(report.dropped_claims.length, "problem")} failed the check and were left out.`);
  if (report.evidence_left_out) parts.push(`${plural(report.evidence_left_out, "older source piece")} did not fit and were not read.`);
  return el("p", { className: "muted small" }, parts.join(" "));
}

const content = document.getElementById("content");
try {
  const [, d] = await Promise.all([loadHeading(), getJSON("/api/dashboard")]);
  const report = d.report;
  const claimList = makeCiter();
  const parts = [];
  if (!report) parts.push(reportNotice(d.report_state));
  parts.push(el("div", { className: "overview" }, overview(d), milestones(d.milestones)));
  if (report?.summary.length) parts.push(el("section", {}, el("h2", {}, "Summary"), claimList(report.summary)));
  parts.push(el("section", {}, el("h2", {}, `Flagged risks (${d.risks.length})`), d.risks.length
    ? el("div", { className: "panel risks" }, ...d.risks.map((r, i) => risk(r, report?.risks[i], claimList)))
    : el("p", {}, "The rules found nothing to flag.")));
  if (report?.text_risks.length) {
    parts.push(el("section", {}, el("h2", {}, `Also found in notes and comments (${report.text_risks.length})`),
      el("p", { className: "muted small" }, "Found by the AI, not by the rules. These don't affect the score."),
      el("div", { className: "panel risks" }, ...report.text_risks.map((r) => el("details", { className: "risk text" },
        el("summary", {}, el("h3", {}, r.title)), el("div", { className: "body" }, ...explanation(r, claimList)))))));
  }
  if (report) parts.push(el("section", {}, reportFooter(report)));
  content.replaceChildren(...parts);
} catch (e) {
  document.getElementById("project").textContent = "The dashboard didn't load";
  content.replaceChildren(el("p", {}, e.message));
}
