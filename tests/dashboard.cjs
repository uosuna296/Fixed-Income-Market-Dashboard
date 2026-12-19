// Runs the page's own script in jsdom (charts and export libraries stubbed, nothing fetched) and
// checks the browser-side behaviour. Usage: node tests/dashboard.cjs <page.html>  (run from pytest)
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { JSDOM } = require("jsdom");

const html = readFileSync(process.argv[2], "utf8")
  .replace(/<script src="https:[^>]*><\/script>/g, "").replace(/<link [^>]*>/g, "");
const { window } = new JSDOM(html, { runScripts: "outside-only", pretendToBeVisual: true, url: "http://localhost/dashboard.html" });
const doc = window.document;
window.scrollTo = () => {};
window.ResizeObserver = class { observe() {} };
window.Plotly = {
  newPlot: (gd, traces) => { const e = typeof gd === "string" ? doc.getElementById(gd) : gd; e._fullLayout = {}; e.data = traces; e.layout = {}; e.on = () => {}; return Promise.resolve(e); },
  purge() {}, relayout() {}, react() {}, Plots: { resize: () => Promise.resolve() },
};
const charts = [];
window.PptxGenJS = class {
  constructor() { this.ShapeType = { rect: "rect" }; this.ChartType = { bar: "bar", line: "line" }; }
  addSlide() { return { addShape() {}, addText() {}, addChart: (type, series, opts) => charts.push({ type, series, opts }) }; }
  writeFile() { return Promise.resolve(); }
};
const script = doc.scripts[doc.scripts.length - 1];
const app = window.eval(script.textContent + "\n;({ state, S, D, TABS, render, goTab, curveAt, withGaps, windowOf, pptxSlide, openSeries, openModal, get modalCard() { return modalCard; } })");
const { state, S, D } = app;
const $ = id => doc.getElementById(id);
const modalOpen = () => $("modal").classList.contains("open");

// Summary is the landing page and lists every series; a row opens its chart, the link opens its page
assert.equal(doc.querySelector("#tabs button").textContent, "Summary");
assert.equal(state.tab, "summary");
const rows = [...doc.querySelectorAll("#main tr.link")];
assert.equal(window.getComputedStyle(doc.querySelector(".table-wrap thead th")).position, "sticky");
assert.equal(rows.length, Object.keys(S).length);
rows.find(r => r.dataset.id === "CPIAUCSL").click();
assert.ok(modalOpen());
assert.equal($("m-title").textContent, S.CPIAUCSL.n);
$("m-close").click();
assert.ok(!modalOpen());
doc.querySelector('.jump[data-tab="rates"]').click();
assert.equal(state.tab, "rates");
assert.ok(!modalOpen());
assert.ok(doc.querySelectorAll("#main .expand").length > 0);
for (const t of app.TABS) app.goTab(t.id);                      // every page renders

// The curve uses only same-day yields: the fixture's 30Y stopped publishing, so it is a gap
const curve = app.curveAt(D.latest);
const label = i => D.curve[i][0];
assert.equal(curve[D.curve.findIndex(c => c[2] === "DGS30")], null, "stale 30Y must not be carried forward");
assert.ok(curve[D.curve.findIndex(c => c[2] === "DGS10")] != null);
assert.ok(label(0));

// A missing monthly release is a break in the line, not a straight segment across it
const w = app.withGaps("CPIAUCSL", app.windowOf("CPIAUCSL", 0, D.latest));
const gap = w.v.indexOf(null);
assert.ok(gap > 0, "a blank point marks the missing month");
assert.equal(new Date(w.d[gap] * 86400000).toISOString().slice(0, 7), "2025-10");

// After-tax page without corporate spread data: says so, compares against Treasuries only
app.goTab("aftertax");
assert.equal(state.at.oas, null);
// A maturity with no same-day yield (the fixture's 30Y) stays on the chart as a gap, not a dropped point
const atCard = [...doc.querySelectorAll("#main .card")].find(c => c.querySelector("h3").textContent === "After-Tax Yield by Maturity");
assert.equal(JSON.stringify(atCard._spec.traces[0].x), JSON.stringify(["1Y", "2Y", "3Y", "5Y", "7Y", "10Y", "20Y", "30Y"]));
assert.equal(atCard._spec.traces[0].y.at(-1), null);
assert.ok(atCard._spec.traces[0].y.at(-2) != null);
assert.ok([...doc.querySelectorAll("#main h3")].some(h => h.textContent === "Muni Advantage vs Treasuries"));
// Rates are held to their limits, and the box shows the value used
const st = doc.querySelector("#at-strate");
st.value = "35"; st.dispatchEvent(new window.Event("input")); st.dispatchEvent(new window.Event("change"));
assert.equal(state.at.stRate, 20); assert.equal(st.value, "20");
st.value = "-4"; st.dispatchEvent(new window.Event("input")); st.dispatchEvent(new window.Event("change"));
assert.equal(state.at.stRate, 0); assert.equal(st.value, "0");

// PowerPoint chart data keeps each observation's full date; single-line charts show gaps
app.goTab("rates");
app.openSeries("DGS10");
app.pptxSlide(app.modalCard._spec);
const chart = charts.at(-1);
assert.match(chart.series[0].labels.at(-1), /^\d\d\/\d\d\/\d\d$/);
assert.equal(new Set(chart.series[0].labels).size, chart.series[0].labels.length, "no two dates share a label");
assert.equal(chart.opts.displayBlanksAs, "gap");
// The curve chart (three lines over the same maturities) keeps the missing 30Y as a gap too
$("m-close").click();
const curveCard = [...doc.querySelectorAll("#main .card")].find(c => c.querySelector("h3").textContent === "Treasury Yield Curve");
app.openModal(curveCard);
app.pptxSlide(app.modalCard._spec);
const curveChart = charts.at(-1);
assert.equal(curveChart.series.length, 3);
assert.equal(curveChart.series[0].values.at(-1), null);
assert.equal(curveChart.opts.displayBlanksAs, "gap");
console.log("dashboard browser checks passed");
