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
const resize = new WeakMap();
window.ResizeObserver = class {
  constructor(callback) { this.callback = callback; }
  observe(node) { resize.set(node, this.callback); }
};
window.Plotly = {
  newPlot: (gd, traces) => { const e = typeof gd === "string" ? doc.getElementById(gd) : gd; e._fullLayout = {}; e.data = traces; e.layout = {}; e.on = () => {}; return Promise.resolve(e); },
  purge() {}, relayout() {}, react() {}, Plots: { resize: () => Promise.resolve() },
};
const charts = [], texts = [];
window.PptxGenJS = class {
  constructor() { this.ShapeType = { rect: "rect" }; this.ChartType = { bar: "bar", line: "line" }; }
  addSlide() { return { addShape() {}, addText: t => texts.push(t), addChart: (type, series, opts) => charts.push({ type, series, opts }) }; }
  writeFile({ fileName }) { downloads.push(fileName); return Promise.resolve(); }
  write() { return Promise.resolve(new ArrayBuffer(0)); }
};
// The saved deck, as JSZip would hold it: one chart whose legend lists every series
const deck = { "ppt/charts/chart1.xml": '<c:chart><c:legend><c:legendPos val="t"/><c:overlay val="0"/></c:legend></c:chart>' };
window.JSZip = { loadAsync: async () => ({
  files: Object.fromEntries(Object.keys(deck).map(n => [n, {}])),
  file(name, text) { if (text === undefined) return { async: async () => deck[name] }; deck[name] = text; },
  generateAsync: async () => new window.Blob(["pptx"]),
}) };
const downloads = [];
window.URL.createObjectURL = () => "blob:test"; window.URL.revokeObjectURL = () => {};
window.HTMLAnchorElement.prototype.click = function () { downloads.push(this.download); };
const scrolledTo = [];
window.Element.prototype.scrollIntoView = function () { scrolledTo.push(this); };
const script = doc.scripts[doc.scripts.length - 1];
const app = window.eval(script.textContent + "\n;({ state, S, D, TABS, render, goTab, curveAt, withGaps, windowOf, pptxSlide, openModal, CONFIG, baseLayout, spaceLabels, visibleYRange, exportFigure, hideLegendEntries, exportChart, get modalCard() { return modalCard; } })");
const { state, S, D } = app;
const $ = id => doc.getElementById(id);
const modalOpen = () => $("modal").classList.contains("open");

// Summary is the landing page and lists every series
assert.equal(doc.querySelector("#tabs button").textContent, "Summary");
assert.equal(state.tab, "summary");
const rowFor = id => [...doc.querySelectorAll("#main tr.link")].find(r => r.dataset.id === id);
assert.equal(window.getComputedStyle(doc.querySelector(".table-wrap thead th")).position, "sticky");
assert.equal(doc.querySelectorAll("#main tr.link").length, Object.keys(S).length);
const wrap = doc.querySelector(".table-wrap");
Object.defineProperty(wrap, "clientWidth", { value: 1062 });
const table = wrap.querySelector("table");
let width = 1115;
Object.defineProperty(table, "offsetWidth", { get: () => width });
resize.get(table)();
assert.ok(wrap.classList.contains("scroll-x"));
width = 980;
resize.get(wrap)();
assert.ok(!wrap.classList.contains("scroll-x"));
const palette = window.getComputedStyle(doc.documentElement);
function luminance(token) {
  const rgb = token.match(/[a-f0-9]{2}/gi).map(v => parseInt(v, 16) / 255);
  return rgb.reduce((sum, c, i) => sum + [0.2126, 0.7152, 0.0722][i] *
    (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4), 0);
}
for (const [fg, bg] of [["--muted", palette.getPropertyValue("--light")], ["--grey", palette.getPropertyValue("--bg")], ["--amber", "#FDF3DC"]]) {
  assert.ok((luminance(bg) + 0.05) / (luminance(palette.getPropertyValue(fg)) + 0.05) >= 4.5);
}
// A row goes to the series' chart on its own page (not the pop-up), scrolled to and highlighted
state.asOf = Date.UTC(2026, 10, 30) / 86400000;
const seriesButton = rowFor("CPIAUCSL").querySelector("button");
assert.equal(seriesButton.tabIndex, 0);
seriesButton.focus();
seriesButton.click();
assert.ok(!modalOpen());
assert.equal(state.tab, "inflation");
let target = scrolledTo.at(-1);
assert.equal(target.dataset.ids, "CPIAUCSL");
assert.equal(doc.activeElement, target.querySelector(".expand"));
// Exercise the animation path without depending on wall-clock timers in jsdom.
{
  const animations = [];
  const modal = window.document.getElementById("modal");
  const close = window.document.getElementById("m-close");
  const expand = target.querySelector(".expand");
  window.Element.prototype.animate = () => {
    const a = { currentTime: 0, finished: new Promise(() => {}), play() {}, cancel() {} };
    animations.push(a);
    return a;
  };
  expand.click();
  close.click();
  assert.ok(!modal.classList.contains("open"), "close before first paint must not rewind");
  expand.click();
  const pair = animations.slice(-2);
  pair.forEach(a => a.currentTime = 120);
  close.click();
  assert.ok(pair.every(a => a.playbackRate < 0));
  assert.ok(modal.hasAttribute("inert"));
  pair.forEach(a => a.currentTime = 75);
  expand.click();
  assert.equal(animations.length, 4, "reopen must reuse the same two timelines");
  assert.ok(pair.every(a => a.currentTime === 75 && a.playbackRate > 0));
  assert.ok(!modal.hasAttribute("inert"));
  pair.forEach(a => a.currentTime = 0);
  close.click();
  delete window.Element.prototype.animate;
}
assert.ok(target.classList.contains("flash"));
assert.equal(target.querySelector("h3").title, "");
target.querySelector("h3").click();
target.querySelector(".card-head").click();
assert.ok(!modalOpen(), "the title and blank header area must be inert");
assert.ok(target.querySelector(".expand"), "the chart can still be expanded from there");
// November 2026 stands alone after the second October gap.
const cpi = target._spec.traces[0];
assert.equal(cpi.x.at(-1), "2026-11-01");
assert.equal(cpi.y.at(-2), null);
assert.equal(cpi.mode, "lines+markers");
assert.ok(cpi.marker.size.at(-1) > 0);
assert.ok(cpi.marker.size.slice(0, -1).every(size => size === 0));
const { traces, layout } = target._spec;
const range = app.visibleYRange({ data: traces, layout });
assert.ok(layout.margin.r >= 40);
assert.equal(layout.annotations.length, 5);
for (const a of layout.annotations) {
  assert.equal(a.xref, "paper");
  assert.equal(a.x, 1);
  assert.ok(a.text.length <= 3 && a.y > range[0] && a.y < range[1]);
}
const crowded = app.spaceLabels(layout.annotations, [-1000, 1000], 200);
const offsets = crowded.map(a => (a.y + 1000) / 10 + a.yshift);
assert.ok(offsets.every((v, i) => !i || v - offsets[i-1] >= 15.99));
assert.equal(app.spaceLabels(layout.annotations, [1000, 2000], 200).length, 0);
const note = target.querySelector(".gap-note").textContent;
assert.match(note, /shutdown.*Oct 2025.*Oct 2026/);
target.querySelector(".expand").click();
assert.ok(modalOpen());
// A real dialog: focus moves in and the page behind is inert
assert.equal($("modal").querySelector('[role="dialog"]').getAttribute("aria-labelledby"), "m-title");
assert.ok(!$("modal").hasAttribute("aria-hidden"));
assert.equal(doc.activeElement, $("m-close"));
assert.ok(doc.querySelector("main").hasAttribute("inert"));
assert.equal($("m-sub").querySelector(".gap-note").textContent, note);
assert.equal($("m-chart").data[0].marker.size.at(-1), cpi.marker.size.at(-1));
// The PowerPoint dot for November is its own series, hidden from the legend
const cpiSlide = app.pptxSlide(app.modalCard._spec);
const cpiChart = charts.at(-1);
const mainSeries = cpiChart.type[0].data.length;
assert.equal(cpiChart.type[1].data[0].name, "Isolated observation");
assert.ok(cpiChart.series.showLegend);           // combo charts: addChart(types, options)
// Exports re-space the band labels for their own height, from the unshifted labels
const gd = { data: [], _bandLabels: layout.annotations,
             layout: { margin: { t: 16, b: 44 }, yaxis: { range: [-1000, 1000] }, annotations: crowded } };
const exported = app.exportFigure(gd, 1600, 760).layout;
assert.equal(exported.width, 1600);
assert.deepEqual(exported.annotations.map(a => a.yshift),
                 app.spaceLabels(layout.annotations, [-1000, 1000], 760 - 16 - 44).map(a => a.yshift));
assert.notDeepEqual(exported.annotations.map(a => a.yshift), crowded.map(a => a.yshift));
assert.equal(app.exportFigure({ ...gd, _bandLabels: [] }, 1600, 760).layout.annotations, crowded);
assert.equal(app.hideLegendEntries('<c:legendPos val="t"/><c:overlay val="0"/>', [2, 3]),
  '<c:legendPos val="t"/><c:legendEntry><c:idx val="2"/><c:delete val="1"/></c:legendEntry>' +
  '<c:legendEntry><c:idx val="3"/><c:delete val="1"/></c:legendEntry><c:overlay val="0"/>');
$("m-close").click();
// ...and closing frees the page and hands focus back to the Expand button that opened it
assert.ok(!modalOpen() && !doc.querySelector("main").hasAttribute("inert"));
assert.equal(doc.activeElement, target.querySelector(".expand"));
state.asOf = D.latest;
// A Rates-group series with no chart of its own opens in the Rates page's series explorer
app.goTab("summary");
rowFor("DGS2").click();
assert.equal(state.tab, "rates");
assert.equal(state.explore, "DGS2");
assert.equal(scrolledTo.at(-1).dataset.ids, "DGS2");
// No Plotly toolbar (it faded in over the top right corner of every chart)
assert.equal(app.CONFIG.displayModeBar, false);
assert.equal(app.baseLayout().xaxis.ticks, "");
const calendar = doc.querySelector(".datefield .cal");
assert.ok(calendar.querySelector("svg"));
assert.ok(calendar.getAttribute("aria-label"));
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
state.explore = "DGS10";
app.goTab("rates");
app.openModal([...doc.querySelectorAll("#main .card")].find(c => c.dataset.ids === "DGS10"));
app.pptxSlide(app.modalCard._spec);
const chart = charts.at(-1);
assert.match(chart.series[0].labels.at(-1), /^\d\d\/\d\d\/\d\d$/);
assert.equal(new Set(chart.series[0].labels).size, chart.series[0].labels.length, "no two dates share a label");
assert.equal(chart.opts.displayBlanksAs, "gap");
assert.equal(chart.opts.catAxisMajorTickMark, "none");
assert.ok(chart.series.some(s => s.name === "Avg"));
assert.ok(chart.series.some(s => s.name === "+2σ"));
// The curve chart (three lines over the same maturities) keeps the missing 30Y as a gap too
$("m-close").click();
const curveCard = [...doc.querySelectorAll("#main .card")].find(c => c.querySelector("h3").textContent === "Treasury Yield Curve");
app.openModal(curveCard);
app.pptxSlide(app.modalCard._spec);
const curveChart = charts.at(-1);
assert.equal(curveChart.series.length, 3);
assert.equal(curveChart.series[0].values.at(-1), null);
assert.equal(curveChart.opts.displayBlanksAs, "gap");
cpiSlide.then(() => {
  assert.match(deck["ppt/charts/chart1.xml"], new RegExp(`<c:legendPos val="t"/><c:legendEntry><c:idx val="${mainSeries}"/><c:delete val="1"/>`));
  assert.match(downloads.at(-1), /^CPI.*\.pptx$/);
  // An export started on CPI stays CPI even if another chart is opened while the library loads
  app.goTab("inflation");
  app.openModal([...doc.querySelectorAll("#main .card")].find(c => c.dataset.ids === "CPIAUCSL"));
  const cpiTitle = $("m-title").textContent;
  texts.length = 0;
  const bandsBefore = { ...state.bands };
  const pending = app.exportChart("pptx");
  $("m-close").click();
  state.bands = { avg: false, sd1: false, sd2: false };          // bands switched off meanwhile
  state.explore = "DGS10";
  app.goTab("rates");
  app.openModal([...doc.querySelectorAll("#main .card")].find(c => c.dataset.ids === "DGS10"));
  assert.notEqual($("m-title").textContent, cpiTitle);
  doc.head.querySelector('script[src*="pptxgenjs"]').onload();   // the library finishes loading now
  return pending.then(() => {
    const slide = charts.at(-1), first = Array.isArray(slide.type) ? slide.type[0].data[0] : slide.series[0];
    assert.match(first.name, /CPI/);
    const names = (Array.isArray(slide.type) ? slide.type[0].data : slide.series).map(x => x.name);
    assert.equal(names.includes("Avg"), bandsBefore.avg);          // the bands as they were at the click
    state.bands = bandsBefore;
    assert.ok(texts.includes(cpiTitle) && !texts.includes($("m-title").textContent));
    assert.match(downloads.at(-1), /^CPI.*\.pptx$/);
    console.log("dashboard browser checks passed");
  });
}).catch(e => { console.error(e); process.exit(1); });
