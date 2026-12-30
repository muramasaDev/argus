// Multi-chart view: a grid of independent charts, each with its own market and timeframe.
import { UNITS, makeChart, getCandles } from "./chartkit.js";
import { markets, fmtPrice, fmtPct, signClass } from "../shell.js";

const KEY = "argus.multichart.v1";
const LAYOUTS = { 1: [1, 1], 2: [2, 1], 4: [2, 2], 6: [3, 2], 9: [3, 3] };
const DEFAULTS = ["KRW-BTC", "KRW-ETH", "KRW-XRP", "KRW-SOL", "KRW-DOGE", "KRW-ADA", "KRW-NEAR", "KRW-ZRX", "KRW-LINK"];
const MA = [[20, "#d8b25a"], [60, "#8f93a8"]];

let root, state, cells = [], timer = null;

function load() {
  try { state = JSON.parse(localStorage.getItem(KEY)); } catch { state = null; }
  if (!state || !LAYOUTS[state.n]) state = { n: 4, cells: [] };
  for (let i = 0; i < 9; i++) state.cells[i] = { market: DEFAULTS[i], unit: "15", ma: true, ...(state.cells[i] || {}) };
}
const save = () => localStorage.setItem(KEY, JSON.stringify(state));

function cellEl(i) {
  const cfg = state.cells[i];
  const el = document.createElement("section");
  el.className = "panel mc-cell";
  el.innerHTML = `
    <header class="mc-head">
      <select class="mc-market" aria-label="종목"></select>
      <span class="num mc-px">–</span><span class="num mc-chg">–</span>
      <div class="sgroup mc-units" role="group" aria-label="봉 주기"></div>
      <button class="chip mc-ma" aria-pressed="${cfg.ma}" title="종가 이동평균 20, 60">이평</button>
    </header>
    <div class="mc-chart"></div>
    <p class="mc-msg" hidden></p>`;
  const sel = el.querySelector(".mc-market");
  const units = el.querySelector(".mc-units");
  for (const [u, label] of UNITS) {
    const b = document.createElement("button");
    b.textContent = label; b.dataset.u = u; b.setAttribute("aria-pressed", u === cfg.unit);
    b.onclick = () => { cfg.unit = u; save(); units.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", x === b)); cell.reload(true); };
    units.append(b);
  }
  const kit = makeChart(el.querySelector(".mc-chart"));
  const applyMa = () => MA.forEach(([n, color]) => (cfg.ma ? kit.setOverlay("ma" + n, kit.maOverlay(n), color) : kit.removeOverlay("ma" + n)));
  applyMa();
  el.querySelector(".mc-ma").onclick = (e) => { cfg.ma = !cfg.ma; e.currentTarget.setAttribute("aria-pressed", cfg.ma); save(); applyMa(); };
  sel.onchange = () => { cfg.market = sel.value; save(); cell.reload(true); };
  const msg = el.querySelector(".mc-msg");
  let busy = false;
  const cell = {
    el, kit, cfg,
    fillMarkets() {
      const list = markets();
      if (!list.length || sel.options.length === list.length) return;
      sel.replaceChildren(...list.map((m) => new Option(`${m.market.slice(4)}  ${m.name}`, m.market)));
      if (!list.some((m) => m.market === cfg.market)) cfg.market = list[0].market;
      sel.value = cfg.market;
    },
    quote() {
      const m = markets().find((x) => x.market === cfg.market);
      if (!m) return;
      const px = el.querySelector(".mc-px"), chg = el.querySelector(".mc-chg");
      px.textContent = fmtPrice(m.price); px.className = "num mc-px " + signClass(m.change);
      chg.textContent = fmtPct(m.change); chg.className = "num mc-chg " + signClass(m.change);
    },
    async reload(fit) {
      if (busy) return;
      busy = true;
      try {
        kit.setData(await getCandles(cfg.market, cfg.unit, 300), fit);
        msg.hidden = true;
      } catch (e) {
        msg.hidden = false; msg.textContent = "봉 조회 실패: " + e.message;
      } finally { busy = false; }
    },
  };
  return cell;
}

function build() {
  cells.forEach((c) => c.kit.destroy());
  const [cols, rows] = LAYOUTS[state.n];
  const grid = root.querySelector(".mc-grid");
  grid.style.gridTemplateColumns = `repeat(${cols}, minmax(0, 1fr))`;
  grid.style.gridTemplateRows = `repeat(${rows}, minmax(0, 1fr))`;
  cells = Array.from({ length: state.n }, (_, i) => cellEl(i));
  grid.replaceChildren(...cells.map((c) => c.el));
  cells.forEach((c) => { c.fillMarkets(); c.quote(); c.reload(true); });
  root.querySelectorAll(".mc-layout button").forEach((b) => b.setAttribute("aria-pressed", Number(b.dataset.n) === state.n));
}

export function mount(el) {
  root = el;
  load();
  el.innerHTML = `
    <header class="view-bar">
      <h1>멀티 차트</h1>
      <div class="sgroup mc-layout" role="group" aria-label="화면 분할">
        ${Object.keys(LAYOUTS).map((n) => `<button data-n="${n}">${n}분할</button>`).join("")}
      </div>
      <span class="view-note">봉은 거래소 원본 그대로이며 거래가 없던 구간은 비어 있습니다. 5초마다 갱신.</span>
    </header>
    <div class="mc-grid"></div>`;
  el.querySelectorAll(".mc-layout button").forEach((b) => (b.onclick = () => { state.n = Number(b.dataset.n); save(); build(); }));
  build();
}

export function show() {
  cells.forEach((c) => { c.fillMarkets(); c.quote(); c.reload(false); });
  timer = setInterval(() => cells.forEach((c) => { c.fillMarkets(); c.quote(); c.reload(false); }), 5000);
}
export function hide() { clearInterval(timer); }

// Lets other views open a market here (first cell).
export function open(market) {
  state.cells[0].market = market; save();
  if (cells[0]) { cells[0].fillMarkets(); cells[0].el.querySelector(".mc-market").value = market; cells[0].reload(true); }
}
