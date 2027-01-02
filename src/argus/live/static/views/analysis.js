// Chart analysis: indicators computed by the server on closed exchange candles, and mechanical pattern detection.
// Detection is for monitoring. Its predictive value on this market has not been tested, and the screen says so.
import { getJson } from "./http.js";
import { contracts, contractFor, marketFor, coinOf, fmtUsdt } from "./contracts.js";
import { UNITS, INK, makeChart, getCandles } from "./chartkit.js";
import * as drawing from "./drawing.js";
import { markets, fmtPrice, fmtPct, signClass } from "../shell.js";

const KEY = "argus.analysis.v1";
const KST = 9 * 3600;
const UNIT_S = { 1: 60, 5: 300, 15: 900, 60: 3600, 240: 14400, D: 86400 };
const LINE = [INK.level, INK.muted, INK.line, INK.extra, INK.text];
const KINDS = [["harmonic", "하모닉"], ["classical", "고전 패턴"], ["candlestick", "캔들"], ["levels", "지지·저항"]];
const SENS = [[0.005, "0.5%"], [0.01, "1%"], [0.02, "2%"], [0.03, "3%"]];
const COUNT = 500;

let root, kit, sub, state, catalog = [], found = [], picked = -1, timer = null, priceTimer = null, seq = 0, draw = null, drawnFor = "", framed = "", nowLine = null;
let overlays = [], subSeries = [], patternMarks = [];

function load() {
  try { state = JSON.parse(localStorage.getItem(KEY)); } catch { state = null; }
  state = { market: "KRW-BTC", unit: "15", indicators: ["bollinger"], pane: "rsi", kinds: ["harmonic", "classical"], threshold: 0.01, ...(state || {}) };
}
const perp = () => !state.market.startsWith("KRW-");      // a Bybit perpetual is kept by its own code, BTCUSDT
const price = (v) => (perp() ? fmtUsdt(v) : fmtPrice(v));
let listed = [];      // the perpetuals, empty until first read
const save = () => localStorage.setItem(KEY, JSON.stringify(state));
const q = (params) => new URLSearchParams({ market: state.market, unit: state.unit, count: COUNT, ...params });
const api = (path, params) => getJson(path, q(params));
const kst = (t) => new Date((t + KST) * 1000).toISOString().slice(5, 16).replace("T", " ");
const points = (rows, shift = 0) => rows.map(([t, v]) => ({ time: t + KST + shift * UNIT_S[state.unit], value: v }));
const meta = (id) => catalog.find((c) => c.id === id);

function clear(list, chart) { for (const s of list) chart.removeSeries(s); list.length = 0; }

async function drawIndicators(my) {
  const results = await Promise.all(state.indicators.map((id) => api("/analysis/indicator", { id }).then((d) => [id, d], () => [id, null])));
  if (my !== seq) return;
  clear(overlays, kit.chart);
  let n = 0;
  for (const [id, d] of results) {
    if (!d) continue;
    for (const o of meta(id).outputs) {
      if (o.pane !== "price" || o.hidden || !d.outputs[o.name]) continue;
      const s = kit.chart.addLineSeries({ color: LINE[n++ % LINE.length], lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
      s.setData(points(d.outputs[o.name], d.shifts?.[o.name] || 0));
      overlays.push(s);
    }
  }
}

// The lower pane shows the same bars as the price chart. Its series hold a slot for every candle, so bar numbers agree,
// and its price scale is as wide as the one above, so a bar stands at the same place in both.
let times = [];
const onBars = (rows) => {
  const at = new Map(rows.map(([t, v]) => [t + KST, v]));
  return times.map((time) => (at.has(time) ? { time, value: at.get(time) } : { time }));
};
function follow() {
  if (!subSeries.length || !times.length) return;
  const ts = kit.chart.timeScale(), r = ts.getVisibleLogicalRange(), x = ts.timeToCoordinate(times[0]);
  if (!r) return;
  sub.applyOptions({ rightPriceScale: { minimumWidth: kit.chart.priceScale("right").width() } });
  const first = x == null ? 0 : ts.coordinateToLogical(x) ?? 0;      // an overlay drawn back in time puts bars before the first candle
  sub.timeScale().setVisibleLogicalRange({ from: r.from - first, to: r.to - first });
}

async function drawPane(my) {
  const box = root.querySelector(".an-sub");
  box.hidden = !state.pane;
  if (!state.pane) return;
  let d;
  try { d = await api("/analysis/indicator", { id: state.pane }); } catch { return; }
  if (my !== seq) return;
  clear(subSeries, sub);
  let n = 0;
  for (const o of meta(state.pane).outputs) {
    if (o.hidden || !d.outputs[o.name]) continue;
    const s = o.name === "hist"
      ? sub.addHistogramSeries({ color: INK.faint, priceLineVisible: false, lastValueVisible: false })
      : sub.addLineSeries({ color: LINE[n++ % LINE.length], lineWidth: 1, priceLineVisible: false, lastValueVisible: true });
    s.setData(onBars(d.outputs[o.name]));
    subSeries.push(s);
  }
  root.querySelector(".an-sub-name").textContent = meta(state.pane).name_ko;
}

// A close through the line: above it is 돌파, below it is 이탈. Channels and triangles say which side; the rest follow their direction.
const broke = (p) => ((p.breakout_direction || (p.direction === "bearish" ? "down" : "up")) === "up" ? "상향 돌파" : "하향 이탈");
// It broke the other way, so the direction in its name no longer holds.
const against = (p) => !!p.breakout_time && !!p.breakout_direction && p.direction !== "neutral" && (p.breakout_direction === "up") !== (p.direction === "bullish");
function statusOf(p) {
  if (p.invalidated_time) return ["무효", "muted"];
  if (p.reached) return [p.reached === "target" ? "목표 도달" : "손절 이탈", "muted"];      // over, as on the 패턴 screen
  if (against(p)) return [p.breakout_direction === "up" ? "반대 돌파" : "반대 이탈", "warn"];
  if (p.breakout_time) return [broke(p), ""];
  return ["확정", ""];
}
const DIR = { bullish: ["상승형", "up"], bearish: ["하락형", "down"], neutral: ["중립", "muted"] };

function drawList() {
  const tb = root.querySelector(".an-list tbody");
  const list = found.map((p, i) => [p, i]).filter(([p]) => p.kind !== "level").reverse();
  tb.replaceChildren(...list.map(([p, i]) => {
    const tr = document.createElement("tr");
    tr.tabIndex = 0;
    tr.setAttribute("aria-selected", i === picked);
    const [st, stc] = statusOf(p), [dir, dc] = DIR[p.direction] || DIR.neutral;
    for (const [text, cls] of [[kst(p.confirmed_time), "num l"], [p.name_ko, "l"], [dir, "l " + (against(p) ? "muted" : dc)], [st, "l " + stc]]) {
      const td = tr.insertCell(); td.textContent = text; td.className = cls;
    }
    tr.onclick = () => { picked = picked === i ? -1 : i; drawList(); drawPicked(); };
    tr.onkeydown = (e) => { if (e.key === "Enter") tr.onclick(); };
    return tr;
  }));
  root.querySelector(".an-count").textContent = `${list.length}건 / ${COUNT - 1}봉`;
  root.querySelector(".an-empty").hidden = list.length > 0;
}

function drawPicked() {
  for (const undo of patternMarks) undo();
  patternMarks = [];
  // The detail below the list names every level; a name drawn here would cover the newest bars.
  const levelLine = (price, title, color, style = 2) => {
    const l = kit.candles.createPriceLine({ price, color, lineWidth: 1, lineStyle: style, axisLabelVisible: true, title });
    patternMarks.push(() => kit.candles.removePriceLine(l));
  };
  for (const p of found) if (p.kind === "level") levelLine(p.price, `지지·저항 ${p.touches}회`, INK.faint, 1);
  const p = found[picked];
  const detail = root.querySelector(".an-detail");
  detail.hidden = !p;
  if (!p) { framed = ""; kit.candles.setMarkers([]); return; }
  if (p.points) {
    const s = kit.chart.addLineSeries({ color: INK.text, lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
    s.setData(p.points.map((x) => ({ time: x.time + KST, value: x.price })));
    s.setMarkers(p.points.map((x, i) => ({ time: x.time + KST, position: i > 0 && x.price < p.points[i - 1].price ? "belowBar" : "aboveBar", color: INK.text, shape: "circle", size: 0.6, text: x.label })));
    patternMarks.push(() => kit.chart.removeSeries(s));
  }
  for (const side of Object.values(p.lines || {})) {
    const s = kit.chart.addLineSeries({ color: INK.muted, lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
    s.setData([{ time: side.from.time + KST, value: side.from.price }, { time: side.to.time + KST, value: side.to.price }]);
    patternMarks.push(() => kit.chart.removeSeries(s));
  }
  kit.candles.setMarkers(p.start_time ? [{ time: p.end_time + KST, position: "aboveBar", color: INK.text, shape: "arrowDown", text: p.name_ko }] : []);
  const rows = [["확정 시각", kst(p.confirmed_time) + " KST"]];
  if (p.prz) { levelLine(p.prz.low, "", INK.level); if (p.prz.high !== p.prz.low) levelLine(p.prz.high, "", INK.level); rows.push(["반전 구간", `${price(p.prz.low)} ~ ${price(p.prz.high)}`]); }
  if (p.neckline != null) { levelLine(p.neckline, "", INK.level); rows.push(["넥라인", price(p.neckline)]); }
  const c = p.convention || {};
  for (const [k, label] of [["target", "관례 목표"], ["target1", "관례 목표 1"], ["target2", "관례 목표 2"], ["stop", "관례 손절"]]) {
    if (c[k] == null) continue;
    levelLine(c[k], "", k === "stop" ? INK.down : INK.gain);
    rows.push([label, price(c[k])]);
  }
  if (p.max_error != null) rows.push(["비율 최대 오차", (p.max_error * 100).toFixed(1) + "%"]);
  for (const [k, v] of Object.entries(p.ratios || {})) rows.push([`비율 ${k}`, v.toFixed(3)]);
  if (p.breakout_time) rows.push([broke(p), kst(p.breakout_time) + " KST"]);
  if (p.invalidated_time) rows.push(["무효 처리", kst(p.invalidated_time) + " KST"]);
  if (p.past) {      // EXP-015 or, for a perpetual, EXP-059: what followed the same pattern in the later segment, after costs
    const pc = (x) => (x * 100).toFixed(1) + "%";
    rows.push(["과거 목표 도달", pc(p.past.target_share)], ["과거 손절", pc(p.past.stop_share)], ["과거 평균 손익", fmtPct(p.past.net)],
      ["과거 시험", `${p.past.exp}, ${p.past.verdict}`], ["과거 거래", `${p.past.trades.toLocaleString("ko-KR")}건`], ["과거 기간", `${p.past.from.slice(0, 4)}~${Number(p.past.before.slice(0, 4)) - 1}년`]);
  }
  detail.innerHTML = `<h3></h3><dl>${rows.map(() => "<div><dt></dt><dd class='num'></dd></div>").join("")}</dl>`;
  detail.querySelector("h3").textContent = `${p.name_ko}, ${(DIR[p.direction] || DIR.neutral)[0]}`;
  detail.querySelectorAll("dl div").forEach((el, i) => { el.children[0].textContent = rows[i][0]; el.children[1].textContent = rows[i][1]; });
  // The view moves to a pattern once, when it is picked; the 30-second refresh leaves it where the user put it.
  const frame = [state.market, state.unit, p.name, p.confirmed_time].join("|");
  if (p.points && frame !== framed) kit.chart.timeScale().setVisibleRange({ from: p.points[0].time + KST - 40 * UNIT_S[state.unit], to: p.confirmed_time + KST + 40 * UNIT_S[state.unit] });
  framed = frame;
}

async function drawPatterns(my) {
  let d;
  try { d = await api("/analysis/patterns", { kinds: state.kinds.join(",") || "harmonic", threshold: state.threshold }); } catch (e) { root.querySelector(".an-count").textContent = "탐지 실패: " + e.message; return; }
  if (my !== seq) return;
  const keep = found[picked];
  found = state.kinds.length ? d.patterns : [];
  picked = keep ? found.findIndex((p) => p.name === keep.name && p.confirmed_time === keep.confirmed_time) : -1;
  if (wantedPattern) { const w = wantedPattern; wantedPattern = null; picked = found.findIndex((p) => p.name === w.name && p.direction === w.direction && (p.breakout_time || p.confirmed_time) === w.at); }
  const note = root.querySelector(".an-note"); note.textContent = perp() ? "과거 우위 없음 (EXP-059)" : "과거 손실 (EXP-015)"; note.title = d.note_ko;
  drawList(); drawPicked();
}

async function refresh(fit) {
  const my = ++seq;
  const msg = root.querySelector(".an-msg");
  try {
    const rows = await getCandles(state.market, state.unit, COUNT);
    if (my !== seq) return;
    kit.setData(rows, fit, perp());
    times = rows.map((c) => c.time + KST);
    msg.hidden = true;
    const slot = `${state.market}|${state.unit}`;      // drawings belong to a market and a timeframe
    if (draw && drawnFor !== slot) { drawnFor = slot; draw.use(state.market, state.unit); }
  } catch (e) { msg.hidden = false; msg.textContent = "봉 조회 실패: " + e.message; return; }
  await Promise.all([drawIndicators(my), drawPane(my), drawPatterns(my)]);
  requestAnimationFrame(follow);      // after the price scale has taken its width
}

async function drawPrice() {
  const sym = state.market;
  let m = markets().find((x) => x.market === sym);
  if (perp()) {
    try { const s = (await getJson("/derivs/summary", { symbol: sym })).summary; m = { price: s.last, change: s.change_24h }; } catch { m = null; }
    if (sym !== state.market) return;
  }
  const px = root.querySelector(".an-px"), chg = root.querySelector(".an-chg");
  // The chart library labels the last bar in view; this line stays at the price now, wherever the chart is scrolled.
  if (nowLine) { kit.candles.removePriceLine(nowLine); nowLine = null; }
  if (kit && m && m.price != null) nowLine = kit.candles.createPriceLine({ price: m.price, color: m.change < 0 ? INK.down : INK.gain, lineWidth: 1, lineStyle: 1, axisLabelVisible: true, title: "" });
  px.textContent = m ? price(m.price) : ""; px.className = "num mc-px an-px " + (m ? signClass(m.change) : "");
  chg.textContent = m ? (perp() ? "24시간 " : "") + fmtPct(m.change) : ""; chg.title = perp() ? "24시간 전 대비" : "전일 종가 대비"; chg.className = "num mc-chg an-chg " + (m ? signClass(m.change) : "");
}

function controls() {
  const sel = root.querySelector(".an-market"), won = markets();
  const names = new Map(won.map((m) => [m.market.slice(4), m.name]));
  const list = perp()
    ? listed.map((c) => [c.symbol, `${c.symbol.slice(0, -4)}  ${names.get(c.symbol.slice(0, -4)) || names.get(coinOf(c.symbol)) || ""}`]).sort((a, b) => a[0].localeCompare(b[0]))
    : won.map((m) => [m.market, `${m.market.slice(4)}  ${m.name}`]);
  const slot = perp() + "|" + list.length;
  if (list.length && sel.dataset.slot !== slot) { sel.replaceChildren(...list.map(([v, text]) => new Option(text, v))); sel.dataset.slot = slot; }
  sel.value = state.market;
  dispatchEvent(new CustomEvent("argus:shown", { detail: { view: "analysis", market: perp() ? marketFor(state.market, won) : state.market } }));
  // The venue that does not list this coin cannot be picked. Until a list has arrived nothing is ruled out.
  const other = perp() ? marketFor(state.market, won) : contractFor(state.market, listed), known = perp() ? won.length : listed.length;
  root.querySelectorAll(".an-venue button").forEach((b) => {
    const on = (b.dataset.v === "perp") === perp();
    b.setAttribute("aria-pressed", String(on));
    b.disabled = !on && !!known && !other;
    b.title = b.disabled ? (perp() ? "업비트 원화 시장에 없는 종목" : "바이비트 무기한이 없는 종목") : b.dataset.v === "perp" ? "바이비트 USDT 무기한" : "업비트 원화 현물";
  });
  const press = (group, test) => root.querySelectorAll(`${group} button`).forEach((b) => b.setAttribute("aria-pressed", test(b)));
  press(".an-units", (b) => b.dataset.u === state.unit);
  press(".an-kinds", (b) => state.kinds.includes(b.dataset.k));
  press(".an-sens", (b) => Number(b.dataset.t) === state.threshold);
  drawPrice();
  const chips = root.querySelector(".an-active");
  let line = 0;      // the same order drawIndicators gives the lines their colours in
  chips.replaceChildren(...state.indicators.map((id) => {
    const b = document.createElement("button");
    b.className = "chip an-chip"; b.setAttribute("aria-pressed", "true"); b.title = "눌러서 제거";
    const sw = document.createElement("i"); sw.className = "an-sw"; sw.style.background = LINE[line % LINE.length];
    line += (meta(id)?.outputs || []).filter((o) => o.pane === "price" && !o.hidden).length;
    const name = document.createElement("span"); name.textContent = meta(id)?.name_ko || id;
    b.append(sw, name);
    b.insertAdjacentHTML("beforeend", '<svg class="ico an-x" viewBox="0 0 16 16" aria-hidden="true"><path d="M4.5 4.5l7 7M11.5 4.5l-7 7"/></svg>');
    b.onclick = () => { state.indicators = state.indicators.filter((x) => x !== id); save(); controls(); refresh(false); };
    return b;
  }));
  root.querySelector(".an-pane").value = state.pane || "";
}

// Called by other views to show a market here. Works before and after this view is mounted.
// `pattern` ({kind, name, at}) is picked and drawn as soon as the detection has run.
let wantedPattern = null;
export const saved = () => { if (!state) load(); return state; };      // the timeframe and threshold in use here
export function open(market, unit, threshold, pattern = null) {
  if (!state) load();
  Object.assign(state, { market, unit, threshold });
  if (pattern && !state.kinds.includes(pattern.kind)) state.kinds = [...state.kinds, pattern.kind];
  wantedPattern = pattern;
  picked = -1;
  save();
  if (root) root.querySelector(".an-market").value = market;
}

// The coin picked in the top bar is the coin shown here.
addEventListener("argus:selected", (e) => {
  if (e.auto) return;      // a reconnect, not a choice: the market picked here stays
  if (!state) load();
  const next = (perp() && contractFor(e.detail, listed)) || e.detail;      // futures stay futures where the coin has a contract
  if (state.market === next) return;
  open(next, state.unit, state.threshold);
  if (kit && document.body.dataset.view === "analysis") { controls(); refresh(true); }
});

export async function mount(el) {
  root = el;
  load();
  el.innerHTML = `
    <header class="view-bar">
      <h1>차트</h1>
      <div class="sgroup an-venue" role="group" aria-label="시장"><button type="button" data-v="perp">선물</button><button type="button" data-v="spot">현물</button></div>
      <select class="mc-market an-market" aria-label="종목"></select>
      <span class="an-quote"><span class="num mc-px an-px"></span><span class="num mc-chg an-chg"></span></span>
      <div class="sgroup an-units" role="group" aria-label="봉 주기">${UNITS.map(([u, l]) => `<button data-u="${u}">${l}</button>`).join("")}</div>
      <select class="mc-market an-add" aria-label="가격 지표 추가" title="차트 위에 겹쳐 그리는 지표"><option value="">지표 추가</option></select>
      <div class="an-active"></div>
      <label class="an-pane-wrap"><span class="wt-lbl">보조 지표</span><select class="mc-market an-pane" aria-label="보조 지표" title="차트 아래 칸에 따로 그리는 지표"><option value="">없음</option></select></label>
    </header>
    <div class="an-body">
      <section class="panel an-chart-panel" aria-label="차트">
        <div class="an-tools">
          <span class="wt-lbl" id="an-draw-ttl">작도</span>
          <div class="sgroup an-draw" role="group" aria-labelledby="an-draw-ttl">
            <button type="button" data-tool="level" aria-pressed="false" title="수평선: 차트에서 가격을 한 번 누릅니다">수평선</button>
            <button type="button" data-tool="trend" aria-pressed="false" title="추세선: 두 지점을 차례로 누릅니다">추세선</button>
            <button type="button" data-tool="fib" aria-pressed="false" title="피보나치 되돌림: 시작점과 끝점을 차례로 누릅니다">피보나치</button>
            <button type="button" data-undo title="마지막에 그린 작도 하나를 지웁니다">마지막 지우기</button>
            <button type="button" data-clear title="이 종목·주기의 작도를 모두 지웁니다. 두 번 눌러야 지워집니다">모두 지우기</button>
          </div>
          <span class="an-hint" role="status"></span>
        </div>
        <div class="an-chart"></div>
        <div class="an-sub"><span class="an-sub-name"></span><div class="an-sub-chart"></div></div>
        <p class="mc-msg warn an-msg" hidden></p>
      </section>
      <section class="panel an-side" aria-label="패턴 탐지">
        <div class="ph"><h2 class="ttl" title="패턴 탐지">패턴</h2><span class="sub an-count"></span></div>
        <div class="an-filters">
          <div class="sgroup an-kinds" role="group" aria-label="패턴 종류">${KINDS.map(([k, l]) => `<button data-k="${k}">${l}</button>`).join("")}</div>
          <div class="an-sens-row"><span title="직전 고점·저점에서 이만큼 되돌려야 전환점으로 셉니다. 낮출수록 작은 패턴까지 잡습니다">전환 폭</span><div class="sgroup an-sens" role="group" aria-label="전환 폭">${SENS.map(([t, l]) => `<button data-t="${t}">${l}</button>`).join("")}</div></div>
        </div>
        <p class="an-note"></p>
        <div class="mk-scroll"><table class="tbl an-list"><thead><tr><th class="l">확정</th><th class="l">패턴</th><th class="l">방향</th><th class="l">상태</th></tr></thead><tbody></tbody></table>
          <p class="rv-rows-empty an-empty" hidden>이 구간에서 조건에 맞는 패턴이 없습니다</p></div>
        <div class="an-detail" hidden></div>
      </section>
    </div>`;
  kit = makeChart(el.querySelector(".an-chart"));
  nowLine = null; kit.candles.applyOptions({ lastValueVisible: false, priceLineVisible: false });
  draw = drawing.attach(kit, ({ tool, step }) => {
    el.querySelectorAll(".an-draw [data-tool]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.tool === tool)));
    el.querySelector(".an-hint").textContent = !tool ? "" : tool === "level" ? "가격을 누르세요" : step === 2 ? "끝점을 누르세요" : "시작점을 누르세요";
  });
  el.querySelectorAll(".an-draw [data-tool]").forEach((b) => (b.onclick = () => draw.start(b.dataset.tool)));
  el.querySelector(".an-draw [data-undo]").onclick = () => draw.undo();
  drawing.eraser(el.querySelector(".an-draw [data-clear]"), draw);
  const base = makeChart(el.querySelector(".an-sub-chart"));
  base.chart.removeSeries(base.candles);
  sub = base.chart;
  sub.applyOptions({ timeScale: { visible: false }, rightPriceScale: { minimumWidth: 80 } });
  kit.chart.applyOptions({ rightPriceScale: { minimumWidth: 80 } });
  kit.chart.timeScale().subscribeVisibleLogicalRangeChange(follow);
  try { catalog = (await getJson("/analysis/catalog")).indicators.filter((c) => c.kind === "series"); } catch { catalog = []; }
  const group = (sel, test) => {
    for (const g of [...new Set(catalog.map((c) => c.group))]) {
      const og = document.createElement("optgroup"); og.label = g;
      for (const c of catalog.filter((c) => c.group === g && test(c))) og.append(new Option(c.name_ko, c.id));
      if (og.children.length) sel.append(og);
    }
  };
  const add = el.querySelector(".an-add"), pane = el.querySelector(".an-pane");
  group(add, (c) => c.outputs.some((o) => o.pane === "price"));
  group(pane, (c) => c.outputs.some((o) => o.pane === "separate" && !o.hidden));
  state.indicators = state.indicators.filter(meta);
  if (state.pane && !meta(state.pane)) state.pane = "";
  add.onchange = () => { if (add.value && !state.indicators.includes(add.value)) state.indicators.push(add.value); add.value = ""; save(); controls(); refresh(false); };
  pane.onchange = () => { state.pane = pane.value; save(); refresh(false); };
  const pick = (market) => { state.market = market; picked = -1; save(); controls(); refresh(true); };
  el.querySelector(".an-market").onchange = (e) => pick(e.target.value);
  el.querySelectorAll(".an-venue button").forEach((b) => (b.onclick = async () => {
    if ((b.dataset.v === "perp") === perp()) return;
    const from = state.market;
    try { listed = await contracts(); } catch (e) { const m = el.querySelector(".an-msg"); m.hidden = false; m.textContent = "선물 종목 조회 실패: " + e.message; return; }
    const to = perp() ? marketFor(from, markets()) : contractFor(from, listed);
    if (from === state.market) { if (to) pick(to); else controls(); }
  }));
  contracts().then((c) => { listed = c; controls(); }, () => {});
  el.querySelectorAll(".an-units button").forEach((b) => (b.onclick = () => { state.unit = b.dataset.u; picked = -1; save(); controls(); refresh(true); }));
  el.querySelectorAll(".an-kinds button").forEach((b) => (b.onclick = () => {
    state.kinds = state.kinds.includes(b.dataset.k) ? state.kinds.filter((k) => k !== b.dataset.k) : [...state.kinds, b.dataset.k];
    picked = -1; save(); controls(); refresh(false);
  }));
  el.querySelectorAll(".an-sens button").forEach((b) => (b.onclick = () => { state.threshold = Number(b.dataset.t); picked = -1; save(); controls(); refresh(false); }));
  controls();
  await refresh(true);
}
export function show() { if (kit) { controls(); refresh(false); } timer = setInterval(() => { controls(); refresh(false); }, 30000); priceTimer = setInterval(drawPrice, 5000); }
export function hide() { clearInterval(timer); clearInterval(priceTimer); }
