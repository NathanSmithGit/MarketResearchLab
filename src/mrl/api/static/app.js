"use strict";
const $ = id => document.getElementById(id);
// Filing text and model output are untrusted: only ever inserted as text.
const el = (tag, props = {}, ...children) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) k in e ? e[k] = v : e.setAttribute(k, v);
  e.append(...children);
  return e;
};
const svg = (tag, attrs = {}, text) => {
  const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (text) e.textContent = text;
  return e;
};
const capital = s => s[0].toUpperCase() + s.slice(1);
const minus = s => s.replace("-", "\u2212");

async function api(path, options) {
  let r;
  try { r = await fetch(path, options); }
  catch { throw new Error("The server isn't responding. Check that `mrl serve` is still running."); }
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof body.detail === "string" ? body.detail : "The request could not be read.");
  return body;
}
function status(id, text, error = false) {
  $(id).textContent = text;
  $(id).classList.toggle("error", error);
}

/* ---------- Pages ---------- */
const loaded = {};
function route() {
  const page = ["ask", "compare", "study"].find(p => "#" + p === location.hash) || "ask";
  for (const m of document.querySelectorAll("main")) m.hidden = m.id !== page;
  for (const a of document.querySelectorAll("nav a"))
    a.getAttribute("href") === "#" + page ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current");
  if (page === "compare" && !loaded.compare) loadCompare();
  if (page === "study" && !loaded.study) loadStudy();
}

/* ---------- Ask ---------- */
const EXAMPLES = [
  "What was BMO's net income in fiscal 2025?",
  "How does BMO manage cyber and information security risk?",
  "What is TD doing to remediate its U.S. anti-money laundering program?",
  "What stake does Scotiabank own in KeyCorp?",
];
const possessive = name => name + (name.endsWith("s") ? "'" : "'s");
let banks = [];
let answers = 0;

for (const q of EXAMPLES)
  $("examples").append(el("li", {}, el("button", { type: "button", textContent: q, onclick: () => ask(q) })));

function fillYears() {
  const bank = banks.find(b => b.ticker === $("b-bank").value);
  const years = bank.years.filter(y => y.periods.includes("FY")).map(y => y.year);
  $("b-year").replaceChildren(...years.map(y => new Option(y, y)));
  const all = bank.years.map(y => y.year);
  $("coverage").textContent = `${bank.name} filings here cover fiscal ${Math.min(...all)} to ${Math.max(...all)}. ` +
    "Each question stands alone, so name the bank and year.";
}
async function loadBanks() {
  try {
    const data = await api("/banks");
    banks = data.banks;
    $("b-metric").replaceChildren(...data.metrics.map(m => new Option(capital(m), m)));
    $("c-metric").replaceChildren(...data.metrics.map(m => new Option(capital(m), m)));
    $("b-bank").replaceChildren(...banks.map(b => new Option(b.name, b.ticker)));
    if (banks.length) fillYears();
    else status("ask-status", "No filings are indexed yet. Run `mrl index` first.", true);
  } catch (e) { status("ask-status", e.message, true); }
}

// Filing passages hold markdown tables. Figures that were checked are highlighted.
function passage(text, figures) {
  const needles = figures.map(f => (f.match(/\d[\d,]*(\.\d+)?/) || [""])[0]).filter(n => n.length > 1);
  const pattern = needles.length &&
    new RegExp(`(?<![\\d,.])(${needles.map(n => n.replace(/\./g, "\\.")).join("|")})(?![\\d]|[,.]\\d)`);
  const marked = s => pattern ? s.split(pattern).map((part, i) => i % 2 ? el("mark", {}, part) : part) : [s];
  const box = el("div", { className: "passage" });
  let table = null;
  for (const line of text.split("\n")) {
    if (line.trim().startsWith("|")) {
      const cells = line.trim().replace(/^\||\|$/g, "").split("|").map(c => c.trim());
      if (cells.every(c => /^:?-+:?$/.test(c))) continue;
      if (!table) box.append(table = el("table"));
      table.append(el("tr", {}, ...cells.map(c => el("td", {}, ...marked(c)))));
    } else {
      table = null;
      if (line.trim()) box.append(el("p", {}, ...marked(line)));
    }
  }
  return box;
}

function renderAnswer(a) {
  const id = ++answers;
  const shown = a.sources.filter(s => s.cited || !a.answered);
  const card = el("article", {}, el("h2", {}, a.question));

  const text = el("p", { className: "answer" });
  a.text.split(/(\[\d+\])/).forEach(part => {
    const n = /^\[(\d+)\]$/.exec(part);
    if (!n || !shown.some(s => s.number === +n[1])) return text.append(part);
    text.append(el("a", { href: "#", title: "Show this source", textContent: part, onclick: event => {
      event.preventDefault();
      const d = $(`source-${id}-${n[1]}`);
      d.open = true;
      d.scrollIntoView({ block: "start" });
      d.firstChild.focus();
    } }));
  });
  card.append(text);

  if (a.warnings.length)
    card.append(el("div", { className: "warnings" }, ...a.warnings.map(w => el("p", {}, "\u26a0 " + w))));
  if (a.checks.length)
    card.append(el("h3", {}, "Figure checks"), el("ul", { className: "checks" }, ...a.checks.map(c => {
      const li = el("li", {}, el("strong", {}, c.text), " ", el("span", { className: c.in_cited_passage ? "ok" : "bad" },
        c.in_cited_passage ? "\u2713 appears in the cited passage" : "\u2717 not in the cited passage"));
      if (c.reported_as) li.append(el("small", {}, "The bank also reported this value as: " + c.reported_as));
      return li;
    })));
  if (shown.length)
    card.append(el("h3", {}, a.answered ? "Sources" : "Closest passages found"), ...shown.map(s => {
      const period = s.fiscal_period === "FY" ? "annual report" : s.fiscal_period + " report";
      const d = el("details", { id: `source-${id}-${s.number}` },
        el("summary", {}, `[${s.number}] ${s.company.replace(/\s*\/\w+\/?$/, "")}, fiscal ${s.fiscal_year} ${period}: ${s.section}`),
        passage(s.text, a.checks.map(c => c.text)));
      if (s.url.startsWith("https://www.sec.gov/"))
        d.append(el("a", { href: s.url, target: "_blank", rel: "noopener" }, "Open the filing on sec.gov"));
      return d;
    }));
  $("answers").prepend(card);
}

let asking = false;
async function ask(question) {
  if (asking) return;
  asking = true;
  $("question").value = question;
  $("ask-button").disabled = true;
  status("ask-status", "Searching the filings and writing an answer\u2026");
  try {
    renderAnswer(await api("/ask", { method: "POST", headers: { "Content-Type": "application/json" },
                                     body: JSON.stringify({ question }) }));
    status("ask-status", "");
    $("answers").firstChild.scrollIntoView({ block: "nearest" });
  } catch (e) { status("ask-status", e.message, true); }
  asking = false;
  $("ask-button").disabled = false;
}
$("ask-form").addEventListener("submit", e => { e.preventDefault(); ask($("question").value.trim()); });
$("builder").addEventListener("submit", e => {
  e.preventDefault();
  if (!$("b-year").value) return;
  const name = $("b-bank").selectedOptions[0].text;
  const metric = $("b-metric").value;
  const verb = metric === "total assets" ? "were" : metric === "diluted earnings per share" ? "were" : "was";
  ask(`What ${verb} ${possessive(name)} ${metric} in fiscal ${$("b-year").value}?`);
});
$("b-bank").addEventListener("change", fillYears);

/* ---------- Compare ---------- */
let group = "canada";
let compared = null;

function money(v, data, short = false) {
  const sign = v < 0 ? "\u2212" : "", a = Math.abs(v), c = data.currency === "CAD" ? "C$" : "US$";
  if (data.metric.endsWith("per share")) return sign + c + (short && a % 1 === 0 ? a : a.toFixed(2));
  if (a >= 1e12) return `${sign}${c}${short ? +(a / 1e12).toFixed(2) : (a / 1e12).toFixed(2)}T`;
  return `${sign}${c}${short ? +(a / 1e9).toFixed(1) : (a / 1e9).toFixed(1)}B`;
}
function ticks(low, high) {
  const raw = (high - low) / 5, size = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map(m => m * size).find(s => s >= raw);
  const out = [];
  for (let i = Math.floor(low / step); i * step < high + step; i++) out.push(i * step);
  return out;
}

async function loadCompare() {
  const metric = $("c-metric").value || "net income";
  status("c-status", "Loading\u2026");
  try {
    const data = await api(`/compare?${new URLSearchParams({ metric, group })}`);
    // A slower, older request must not replace what was picked since.
    if (data.group !== group || data.metric !== ($("c-metric").value || "net income")) return;
    loaded.compare = true;
    status("c-status", "");
    compared = data;
    drawCompare();
  } catch (e) { status("c-status", e.message, true); }
}

function drawCompare() {
  const data = compared;
  const series = data.banks.map((b, i) => ({ ...b, colour: `var(--s${i + 1})` })).filter(b => b.points.length);
  const missing = data.banks.filter(b => !b.points.length).map(b => b.name);
  const years = [...new Set(series.flatMap(b => b.points.map(p => p.year)))].sort();
  $("c-title").textContent = `${capital(data.metric)} by fiscal year, ` +
    (data.currency === "CAD" ? "Canadian dollars" : "US dollars");
  $("c-legend").replaceChildren(...series.map(b => {
    const s = el("span", {}, b.name); s.style.setProperty("--c", b.colour); return s; }));

  // Sized to its container so text stays readable on phones.
  const W = Math.max(320, $("c-chart").clientWidth), H = W < 600 ? 280 : 360;
  const right = W < 600 ? 14 : 125, left = 66, top = 12, bottom = 28;
  const values = series.flatMap(b => b.points.map(p => p.value));
  const scale = ticks(Math.min(0, ...values), Math.max(...values));
  const x = y => left + (years.length < 2 ? .5 : (y - years[0]) / (years.at(-1) - years[0])) * (W - left - right);
  const y = v => H - bottom - (v - scale[0]) / (scale.at(-1) - scale[0]) * (H - top - bottom);
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", tabindex: 0,
    "aria-label": `Line chart of ${data.metric}. The same figures are in the table below.` });
  for (const t of scale) {
    root.append(svg("line", { x1: left, x2: W - right, y1: y(t), y2: y(t), stroke: t ? "var(--grid)" : "var(--muted)" }),
      svg("text", { x: left - 8, y: y(t) + 4, "text-anchor": "end" }, t ? money(t, data, true) : "0"));
  }
  for (const yr of years) root.append(svg("text", { x: x(yr), y: H - 6, "text-anchor": "middle" },
    W < 600 ? "\u2019" + String(yr).slice(2) : String(yr)));
  const cross = svg("line", { y1: top, y2: H - bottom, stroke: "var(--muted)", visibility: "hidden" });
  root.append(cross);
  for (const b of series) {
    root.append(svg("path", { d: b.points.map((p, i) => `${i ? "L" : "M"}${x(p.year)} ${y(p.value)}`).join(""),
      fill: "none", stroke: b.colour, "stroke-width": 2, "stroke-linejoin": "round" }));
  }
  const dots = svg("g");
  root.append(dots);
  const dot = (b, p) => svg("circle", { cx: x(p.year), cy: y(p.value), r: 4.5, fill: b.colour, stroke: "var(--bg)", "stroke-width": 2 });
  const rest = () => dots.replaceChildren(...series.map(b => dot(b, b.points.at(-1))));
  rest();
  if (W >= 600) {
    const ends = series.map(b => ({ b, at: y(b.points.at(-1).value) })).sort((a, b) => a.at - b.at);
    for (let i = 1; i < ends.length; i++) ends[i].at = Math.max(ends[i].at, ends[i - 1].at + 16);
    const over = ends.at(-1).at - (H - bottom);
    if (over > 0) for (const e of ends) e.at -= over;
    for (const e of ends)
      root.append(svg("text", { class: "name", x: x(e.b.points.at(-1).year) + 10, y: e.at + 4 }, e.b.name));
  }

  const tip = el("div", { className: "tip", hidden: true });
  let current = null;
  function show(year) {
    current = year;
    cross.setAttribute("x1", x(year)); cross.setAttribute("x2", x(year)); cross.setAttribute("visibility", "visible");
    const at = series.map(b => ({ b, p: b.points.find(p => p.year === year) })).filter(o => o.p)
      .sort((m, n) => n.p.value - m.p.value);
    dots.replaceChildren(...at.map(o => dot(o.b, o.p)));
    tip.replaceChildren(el("strong", {}, "Fiscal " + year), el("div", { className: "legend" },
      el("table", {}, ...at.map(o => {
        const key = el("span", {}, o.b.name); key.style.setProperty("--c", o.b.colour);
        return el("tr", {}, el("td", {}, key), el("td", {}, money(o.p.value, data)));
      }))));
    tip.hidden = false;
    const px = x(year), w = tip.offsetWidth;
    tip.style.left = Math.max(0, px + 14 + w > W ? px - 14 - w : px + 14) + "px";
  }
  const hide = () => { current = null; tip.hidden = true; cross.setAttribute("visibility", "hidden"); rest(); };
  root.addEventListener("pointermove", e => {
    const at = (e.clientX - root.getBoundingClientRect().left) * W / root.getBoundingClientRect().width;
    show(years.reduce((m, n) => Math.abs(x(n) - at) < Math.abs(x(m) - at) ? n : m));
  });
  root.addEventListener("pointerleave", hide);
  root.addEventListener("blur", hide);
  root.addEventListener("keydown", e => {
    const move = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (e.key === "Escape") hide();
    if (!move) return;
    e.preventDefault();
    const i = current === null ? (move > 0 ? 0 : years.length - 1) : years.indexOf(current) + move;
    show(years[Math.min(years.length - 1, Math.max(0, i))]);
  });
  $("c-chart").replaceChildren(root, tip);

  let restated = false;
  $("c-table").replaceChildren(
    el("thead", {}, el("tr", {}, el("th", { scope: "col" }, "Bank"), ...years.map(y => el("th", { scope: "col" }, String(y))))),
    el("tbody", {}, ...series.map(b => el("tr", {}, el("th", { scope: "row" }, b.name), ...years.map(yr => {
      const p = b.points.find(p => p.year === yr);
      if (!p) return el("td", {}, "\u2013");
      restated ||= p.restated;
      return el("td", { title: `From the ${p.form} filed ${p.filed}` }, money(p.value, data) + (p.restated ? "*" : ""));
    })))));
  $("c-note").textContent = [
    restated && "* A later filing changed this figure; the latest one is shown.",
    missing.length && `${missing.join(" and ")} ${missing.length > 1 ? "don't" : "doesn't"} report this figure under the standard tag.`,
    data.group === "canada" && data.metric.endsWith("per share") &&
      "CIBC starts in 2021 because its 2022 share split makes earlier figures incomparable.",
    data.group === "canada" ? "Fiscal years end October 31." : "Fiscal years end December 31.",
    "Canadian and US banks use different currencies and accounting rules, so they are charted separately.",
  ].filter(Boolean).join(" ");
}
for (const b of document.querySelectorAll("[data-group]")) b.addEventListener("click", () => {
  group = b.dataset.group;
  for (const o of document.querySelectorAll("[data-group]")) o.setAttribute("aria-pressed", o === b);
  loadCompare();
});
$("c-metric").addEventListener("change", loadCompare);
let resizing;
addEventListener("resize", () => { clearTimeout(resizing); resizing = setTimeout(() => {
  if (compared && !$("compare").hidden) drawCompare();
  if (loaded.study && !$("study").hidden) drawStudy(loaded.study);
}, 150); });

/* ---------- Study ---------- */
const pct = (v, plus = true) => minus((plus && v > 0 ? "+" : "") + (v * 100).toFixed(2) + "%");
async function loadStudy() {
  try { drawStudy(loaded.study = await api("/study")); }
  catch (e) { status("study-status", e.message, true); }
}
function drawStudy(r) {
  const names = { reaction: "First reaction, days 0 to 1", long_drift: "Longer, days 2 to 60" };
  const main = r.primary;
  const rows = [["Main test, days 2 to 21", main, main.p],
    ...r.secondary.map(s => [names[s.outcome], s, s.p_holm]),
    ...Object.entries(r.checks).map(([k, v]) => [
      "Main test, " + (/^Win|^Without/.test(k) ? k.toLowerCase() : k.replace(/(\d{4})-(\d{4})/, "$1 to $2")), v, v.p])];

  const W = Math.max(320, $("study-body").clientWidth), narrow = W < 600, row = narrow ? 44 : 32;
  const left = narrow ? 8 : 225, right = 64, H = rows.length * row + 30;
  const scale = [-0.01, -0.005, 0, 0.005, 0.01];
  const x = v => left + (v + 0.0105) / 0.021 * (W - left - right);
  const chart = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img",
    "aria-label": "Estimates with 95% intervals. The same figures are in the table below." });
  for (const t of scale) chart.append(
    svg("line", { x1: x(t), x2: x(t), y1: 0, y2: H - 26, stroke: t ? "var(--grid)" : "var(--muted)" }),
    svg("text", { x: x(t), y: H - 8, "text-anchor": "middle" }, t ? minus((t > 0 ? "+" : "") + (t * 100).toFixed(1) + "%") : "0"));
  rows.forEach(([name, s, p], i) => {
    const y = i * row + (narrow ? 30 : row / 2), colour = i ? "var(--muted)" : "var(--s1)";
    const g = svg("g");
    g.append(svg("title", {}, `${name}: ${pct(s.coef)}, 95% interval ${pct(s.low)} to ${pct(s.high)}, p = ${p.toFixed(2)}`),
      svg("rect", { x: 0, y: i * row, width: W, height: row, fill: "transparent" }),
      svg("text", { class: "name", x: narrow ? left : left - 14, y: narrow ? y - 14 : y + 4,
        "text-anchor": narrow ? "start" : "end", "font-weight": i ? 400 : 650 }, name),
      svg("line", { x1: x(s.low), x2: x(s.high), y1: y, y2: y, stroke: colour, "stroke-width": 2, "stroke-linecap": "round" }),
      svg("circle", { cx: x(s.coef), cy: y, r: 5, fill: colour, stroke: "var(--bg)", "stroke-width": 2 }),
      svg("text", { class: "name", x: W, y: y + 4, "text-anchor": "end", "font-weight": i ? 400 : 650 }, pct(s.coef)));
    chart.append(g);
  });

  const docs = "https://github.com/NathanSmithGit/MarketResearchLab/blob/main/docs/";
  $("study-body").replaceChildren(
    el("p", { className: "verdict" }, `No sign of it. When a release sounded one standard deviation more positive than ` +
      `the bank's last four, its shares returned ${pct(main.coef)} compared with what was expected over the next month ` +
      `(95% interval ${pct(main.low)} to ${pct(main.high)}, ${main.n} releases).`),
    el("p", { className: "prose" }, "The method and the tone scores were fixed before any share prices were downloaded, " +
      "so the result couldn't be tuned."),
    el("h2", {}, "Every test, with its 95% interval"),
    el("p", { className: "note" }, "Return beyond what the market and sector explain, per standard deviation of extra positivity"),
    el("div", { className: "chart" }, chart),
    el("div", { className: "scroll" }, el("table", { className: "results" },
      el("thead", {}, el("tr", {}, ...["Test", "Effect", "95% interval", "p", "Releases"].map(h => el("th", { scope: "col" }, h)))),
      el("tbody", {}, ...rows.map(([name, s, p]) => el("tr", {}, el("th", { scope: "row" }, name),
        ...[pct(s.coef), `${pct(s.low)} to ${pct(s.high)}`, p.toFixed(2), String(s.n)].map(c => el("td", {}, c))))))),
    el("p", { className: "note" }, "The p-values for the first reaction and the longer window are adjusted for testing both."),
    el("h2", {}, "How to read it"),
    el("ul", { className: "prose" },
      el("li", {}, `An effect of about ${pct(main.detectable, false)} would have been found 80% of the time. Smaller ones remain possible.`),
      el("li", {}, `${Math.round(r.placebo.p * 100)}% of ${r.placebo.shifts} deliberately mismatched pairings gave an effect at least as large.`),
      el("li", {}, `Predictions made only from earlier quarters had a rank correlation of ${r.out_of_sample.rank_correlation.toFixed(2)} with actual returns.`),
      el("li", {}, "It covers nine large, closely followed banks. Smaller companies may differ.")),
    el("p", {}, el("a", { href: docs + "earnings-tone-results.md" }, "Full results"), " and ",
      el("a", { href: docs + "earnings-tone-study.md" }, "the design fixed in advance"), "."));
}

addEventListener("hashchange", () => { route(); scrollTo(0, 0); });
loadBanks().then(route);
