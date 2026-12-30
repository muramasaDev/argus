// Multi-chart view: a grid of independent charts, each with its own market and timeframe.
import { UNITS, INK, makeChart, getCandles } from "./chartkit.js";
import { markets, fmtPrice, fmtPct, signClass } from "../shell.js";
import * as drawing from "./drawing.js";

const KEY = "argus.multichart.v1";
const LAYOUTS = { 1: [1, 1], 2: [2, 1], 4: [2, 2], 6: [3, 2], 9: [3, 3] };
const DEFAULTS = ["KRW-BTC", "KRW-ETH", "KRW-XRP", "KRW-SOL", "KRW-DOGE", "KRW-ADA", "KRW-NEAR", "KRW-ZRX", "KRW-LINK"];
const MA = [[20, INK.level], [60, INK.muted]];

let root, state, cells = [], timer = null;

function load() {
  try { state = JSON.parse(localStorage.getItem(KEY)); } catch { state = null; }
  if (!state || !LAYOUTS[state.n]) state = { n: 4, cells: [] };
  if (!Array.isArray(state.cells)) state.cells = [];      // a stored layout from another version may lack the cells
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
      <span class="num mc-px">–</span><span class="num mc-chg">–</span><span class="tag warn mc-young" hidden></span>
      <div class="sgroup mc-units" role="group" aria-label="봉 주기"></div>
      <button class="chip mc-ma" aria-pressed="${cfg.ma}" title="종가 이동평균 20, 60">이평</button>
      <div class="sgroup mc-tools" role="group" aria-label="작도">
        <button data-tool="level" aria-pressed="false" title="수평선: 차트에서 가격을 한 번 누릅니다">수평선</button>
        <button data-tool="trend" aria-pressed="false" title="추세선: 두 지점을 차례로 누릅니다">추세선</button>
        <button data-tool="fib" aria-pressed="false" title="피보나치 되돌림: 시작점과 끝점을 차례로 누릅니다">피보나치</button>
        <button data-clear title="이 종목·주기의 작도를 모두 지웁니다">지우기</button>
      </div>
    </header>
    <div class="mc-chart"></div>
    <p class="mc-msg" hidden></p>
    <p class="mc-hint" hidden></p>`;
  const sel = el.querySelector(".mc-market");
  const units = el.querySelector(".mc-units");
  for (const [u, label] of UNITS) {
    const b = document.createElement("button");
    b.textContent = label; b.dataset.u = u; b.setAttribute("aria-pressed", u === cfg.unit);
    b.onclick = () => { cfg.unit = u; save(); units.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", x === b)); cell.reload(true); };
    units.append(b);
  }
  const kit = makeChart(el.querySelector(".mc-chart"));
  const hint = () => el.querySelector(".mc-hint");
  const draw = drawing.attach(kit, ({ tool, step }) => {
    el.querySelectorAll(".mc-tools [data-tool]").forEach((b) => b.setAttribute("aria-pressed", b.dataset.tool === tool));
    hint().hidden = !tool;
    hint().textContent = !tool ? "" : tool === "level" ? "가격을 누르세요" : step === 2 ? "끝점을 누르세요" : "시작점을 누르세요";
  });
  el.querySelectorAll(".mc-tools [data-tool]").forEach((b) => (b.onclick = () => draw.start(b.dataset.tool)));
  el.querySelector(".mc-tools [data-clear]").onclick = () => draw.clear();
  const applyMa = () => MA.forEach(([n, color]) => (cfg.ma ? kit.setOverlay("ma" + n, kit.maOverlay(n), color) : kit.removeOverlay("ma" + n)));
  applyMa();
  el.querySelector(".mc-ma").onclick = (e) => { cfg.ma = !cfg.ma; e.currentTarget.setAttribute("aria-pressed", cfg.ma); save(); applyMa(); };
  sel.onchange = () => { cfg.market = sel.value; save(); cell.reload(true); };
  const msg = el.querySelector(".mc-msg");
  let req = 0, inflight = 0, loaded = false, alive = true;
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
      const young = el.querySelector(".mc-young");       // EXP-018: new listings lagged BTC for at least a month
      young.hidden = m.young_days == null;
      if (m.young_days != null) { young.textContent = `상장 ${m.young_days}일`; young.title = "상장 180일 이내 종목은 과거에 기존 종목보다 약했습니다 (EXP-018, EXP-020)"; }
    },
    // full: load the whole window again (market or timeframe changed). Otherwise fetch only the newest bars and merge them.
    async reload(full) {
      full = full || !loaded;
      if (!alive || (!full && inflight)) return;
      const seq = full ? ++req : req;
      if (full) { loaded = false; kit.setData([], false); msg.hidden = false; msg.className = "mc-msg"; msg.textContent = "봉 불러오는 중"; }
      inflight++;
      try {
        const rows = await getCandles(cfg.market, cfg.unit, full ? 300 : 3);
        if (!alive || seq !== req) return;                 // the cell was closed or switched to another market meanwhile
        if (full) { kit.setData(rows, true); draw.use(cfg.market, cfg.unit); loaded = true; }
        else kit.merge(rows);
        msg.hidden = true;
      } catch (e) {
        if (!alive || seq !== req) return;
        msg.hidden = false; msg.className = "mc-msg warn"; msg.textContent = "봉 조회 실패: " + e.message;
      } finally { inflight--; }
    },
    close() { alive = false; requestAnimationFrame(() => requestAnimationFrame(() => kit.destroy())); },
  };
  return cell;
}

function build() {
  // Dispose the old charts only after they have left the page and their pending repaint has run;
  // disposing first makes that repaint throw inside the chart library.
  cells.forEach((c) => c.close());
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
      <span class="view-note" title="봉은 거래소 원본 그대로이며 거래가 없던 구간은 비어 있습니다. 5초마다 갱신.">5초 갱신</span>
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
  if (!state) load();          // the first visit can come from another view, before this one was mounted
  state.cells[0].market = market; save();
  if (cells[0]) { cells[0].fillMarkets(); cells[0].el.querySelector(".mc-market").value = market; cells[0].reload(true); }
}
