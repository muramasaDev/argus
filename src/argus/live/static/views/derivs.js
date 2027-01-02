// Derivatives context from Bybit USDT perpetuals. Upbit is spot only, so this is another venue's positioning, shown as context.
import { getJson } from "./http.js";
import { contracts, contractFor, coinOf, fmtUsdt } from "./contracts.js";
import { markets } from "../shell.js";

const LW = window.LightweightCharts;
const KST = 9 * 3600;
const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const MAJOR = ["BTCUSDT", "ETHUSDT", "XRPUSDT", "SOLUSDT", "DOGEUSDT"];      // one press away; the list holds the rest
let root, timer = null, symbol = "BTCUSDT", charts = {}, listed = [];

const usd = (x) => (x == null ? "--" : x >= 1e9 ? "$" + (x / 1e9).toFixed(2) + "B" : x >= 1e6 ? "$" + (x / 1e6).toFixed(1) + "M" : x >= 1e3 ? "$" + (x / 1e3).toFixed(1) + "K" : "$" + x.toFixed(0));
const pct = (x, d = 4) => (x == null ? "--" : (x > 0 ? "+" : "") + (x * 100).toFixed(d) + "%");
const clock = (ms) => new Date(ms + KST * 1000).toISOString().slice(11, 19);
const px = fmtUsdt;

function lineChart(el, format) {
  const chart = LW.createChart(el, {
    autoSize: true,
    layout: { background: { color: "transparent" }, textColor: css("--muted"), fontFamily: css("--mono"), fontSize: 13 },
    grid: { vertLines: { color: css("--line-soft") }, horzLines: { color: css("--line-soft") } },
    rightPriceScale: { borderColor: css("--line"), minimumWidth: 72 },
    timeScale: { borderColor: css("--line"), timeVisible: true, secondsVisible: false },
    localization: { locale: "ko-KR", priceFormatter: format },
    handleScroll: false, handleScale: false,
  });
  return { chart, series: chart.addLineSeries({ color: css("--text"), lineWidth: 1, priceLineVisible: false }) };
}

function drawBuckets(b, name = "dv-buckets") {
  const box = root.querySelector("." + name);
  const max = Math.max(1, ...b.long_usd, ...b.short_usd);
  const rows = b.long_usd.map((l, i) => [b.edges[i], b.edges[i + 1], l, b.short_usd[i]]).filter((r) => r[2] || r[3]).reverse();
  root.querySelector(`.${name}-empty`).hidden = rows.length > 0;
  const drawn = rows.map(([lo, hi, l, s]) => {
    const row = document.createElement("div");
    row.className = "dv-brow";
    row.innerHTML = `<span class="num dv-usd"></span><i class="dv-bar l"></i><span class="num dv-range"></span><i class="dv-bar s"></i><span class="num dv-usd"></span>`;
    const [lu, lb, rg, sb, su] = row.children;
    lu.textContent = l ? usd(l) : ""; su.textContent = s ? usd(s) : "";
    lb.style.setProperty("--w", (l / max) * 100 + "%"); sb.style.setProperty("--w", (s / max) * 100 + "%");
    rg.textContent = `${px(lo)} ~ ${px(hi)}`;
    if (b.last != null && lo <= b.last && b.last < hi) row.classList.add("now");      // the range the price is in
    return row;
  });
  const below = rows.findIndex(([, hi]) => b.last != null && hi <= b.last);
  if (below > 0 && rows[below - 1][0] >= b.last) {      // the price sits between two drawn ranges: mark the place
    const line = document.createElement("div");
    line.className = "dv-now num";
    line.textContent = `현재가 ${px(b.last)}`;
    drawn.splice(below, 0, line);
  }
  box.replaceChildren(...drawn);
}

const pick = (s) => { symbol = s; root.querySelector(".dv-miss").hidden = true; mark(); draw(); };
function mark() {
  root.querySelectorAll(".dv-symbols button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.s === symbol)));
  const sel = root.querySelector(".dv-all");
  sel.value = MAJOR.includes(symbol) ? "" : symbol;
}

async function draw() {
  const sym = symbol;
  let d, q;
  try {
    [d, q] = await Promise.all([getJson("/derivs/summary", { symbol }), getJson("/derivs/liquidations", { symbol })]);
  } catch (e) { if (sym !== symbol) return; root.querySelector(".dv-err").hidden = false; root.querySelector(".dv-err").textContent = "조회 실패: " + e.message; return; }
  if (sym !== symbol) return;      // another coin was picked while this one was on its way
  root.querySelector(".dv-err").hidden = true;
  const s = d.summary, ratio = d.ratio.length ? d.ratio[d.ratio.length - 1][1] : null;
  const basis = s.mark != null && s.index ? s.mark / s.index - 1 : null;
  const left = s.next_funding_ms ? Math.max(0, s.next_funding_ms - Date.now()) : null;
  const stat = (label, value, note = "") => `<div class="rv-stat"><dt>${label}</dt><dd class="num">${value}</dd><span>${note}</span></div>`;
  root.querySelector(".dv-stats").innerHTML =
    stat("예상 펀딩비", pct(s.funding_rate), left == null ? "" : `정산까지 ${Math.floor(left / 3600e3)}시간 ${Math.floor(left % 3600e3 / 60e3)}분`) +
    stat("미결제약정", usd(s.open_interest_usd), `${s.open_interest?.toLocaleString("en-US", { maximumFractionDigits: 0 })} ${symbol.replace("USDT", "")}`) +
    stat("롱 비율", ratio == null ? "--" : (ratio * 100).toFixed(1) + "%", "계정 수 기준") +
    stat("베이시스", pct(basis, 3), `지수 ${s.index ? px(s.index) : "--"}`) +
    stat("거래대금", usd(s.turnover_24h_usd), `가격 ${pct(s.change_24h, 2)}`) +
    stat("프리미엄", d.upbit ? pct(d.upbit.gap, 2) : "--",
      d.upbit ? `USDT ${d.upbit.usdt_krw.toLocaleString("ko-KR")}원` : "업비트 원화 시장에 없는 종목");
  const pts = (rows, k = 1) => rows.map(([t, v]) => ({ time: t + KST, value: v * k }));
  charts.oi.series.setData(pts(d.oi)); charts.funding.series.setData(pts(d.funding, 100)); charts.ratio.series.setData(pts(d.ratio, 100));
  for (const c of Object.values(charts)) c.chart.timeScale().fitContent();

  const since = q.since_ms ? `${clock(q.since_ms)} KST부터 수신` : "수신 중단";
  root.querySelector(".dv-liq-state").textContent = q.tracked ? `${q.state}, ${since}, ${q.count}건` : "이 종목은 수신하지 않습니다";
  const use = root.querySelector(".dv-use"), major = MAJOR.includes(symbol);      // the registered study covers the five majors only
  use.textContent = major ? "판단 미반영 (EXP-035)" : "판단 미반영";
  use.title = major ? "큰 청산 뒤의 수익률을 2027년 기록으로 시험합니다. 조건과 판정 기준은 기록 전에 고정했습니다. 통과하기 전에는 점수와 매매 판단에 쓰지 않습니다" : "이 종목의 청산을 쓰는 시험은 등록하지 않았습니다. 화면 표시와 기록만 합니다";
  root.querySelector(".dv-liq-sum").innerHTML = `<div><dt>롱 청산</dt><dd class="num">${usd(q.long_usd)}</dd></div><div><dt>숏 청산</dt><dd class="num">${usd(q.short_usd)}</dd></div>`;
  drawBuckets(q.buckets);
  drawEstimate();
  const tb = root.querySelector(".dv-tape tbody");
  tb.replaceChildren(...q.recent.slice().reverse().map((r) => {
    const tr = document.createElement("tr");
    for (const [text, cls] of [[clock(r.ts), "num l"], [r.side === "long" ? "롱 청산" : "숏 청산", "l"], [px(r.price), "num"], [usd(r.usd), "num"]]) {
      const td = tr.insertCell(); td.textContent = text; td.className = cls;
    }
    return tr;
  }));
  root.querySelector(".dv-tape-empty").hidden = q.recent.length > 0;
}

let estimateAt = 0, estimateFor = "";
async function drawEstimate() {
  // The estimate changes slowly (hourly inputs), so it is asked for once a minute or on a symbol change.
  if (estimateFor === symbol && Date.now() - estimateAt < 60000) return;
  const fresh = estimateFor !== symbol;
  const sym = symbol;
  estimateAt = Date.now(); estimateFor = sym;
  const note = root.querySelector(".dv-est-note");
  try {
    const m = await getJson("/derivs/liqmap", { symbol });
    if (sym !== symbol) return;
    drawBuckets(m, "dv-est");
    const box = root.querySelector(".dv-est"), now = box.querySelector(".dv-now, .now"), pane = box.closest(".dv-map");
    if (fresh && now) pane.scrollTop += now.getBoundingClientRect().top - pane.getBoundingClientRect().top - (pane.clientHeight + pane.querySelector(".dv-top").offsetHeight) / 2;      // opens at the price, longs below and shorts above
    note.textContent = `${m.hours}시간, 현재가 ${px(m.last)}`;
    note.title = `최근 ${m.hours}시간의 미결제약정 증가분, 레버리지 ${m.leverages.join("·")}배 균등 가정`;
  } catch (e) { if (sym === symbol) note.textContent = "조회 실패: " + e.message; }
}

export function mount(el) {
  root = el;
  el.innerHTML = `
    <header class="view-bar"><h1>파생</h1><div class="sgroup dv-symbols" role="group" aria-label="종목"></div><span class="sub dv-miss" role="status" hidden></span>
      <select class="mc-market dv-all" aria-label="다른 종목"><option value="">다른 종목</option></select>
      <span class="view-note" title="바이비트 USDT 무기한 선물 기준입니다. 업비트 자료가 아니며, 이 지표로 만든 매매 규칙은 검증하지 않았습니다">Bybit 무기한, 미검증</span></header>
    <p class="dv-err mc-msg warn" hidden></p>
    <dl class="rv-stats dv-stats"></dl>
    <div class="dv-body">
      <section class="panel"><div class="ph"><h2 class="ttl">미결제약정</h2><span class="sub">1시간 간격, 계약 수량</span></div><div class="dv-chart" data-c="oi"></div></section>
      <section class="panel"><div class="ph"><h2 class="ttl">펀딩비</h2><span class="sub">정산 회차별, %</span></div><div class="dv-chart" data-c="funding"></div></section>
      <section class="panel"><div class="ph"><h2 class="ttl" title="순매수 포지션인 계정의 비율">롱 비율</h2><span class="sub">1시간 간격, %</span></div><div class="dv-chart" data-c="ratio"></div></section>
      <section class="panel dv-liq"><div class="ph"><h2 class="ttl" title="강제 청산 체결">강제 청산</h2><span class="sub dv-liq-state"></span><span class="sub right dv-use"></span></div>
        <dl class="mk-sum dv-liq-sum"></dl>
        <div class="dv-liq-body">
          <div class="dv-map"><div class="dv-top"><div class="dv-h"><h3 title="추정 강제 청산 가격대">추정 청산</h3><span class="dv-est-note"></span></div>
            <p class="dv-caveat" title="미결제약정이 늘어난 시간의 가격에 포지션이 열렸다고 보고, 롱·숏 반반, 레버리지 균등으로 가정했습니다. 이미 지나간 가격대는 뺐고, 그 뒤 정리된 포지션은 빼지 못해 실제보다 많게 나옵니다">추정값, 실제보다 과대</p>
            <div class="dv-brow dv-head"><span></span><span>롱 청산</span><span>가격대</span><span>숏 청산</span><span></span></div></div>
            <div class="dv-est"></div><p class="rv-rows-empty dv-est-empty">표시할 가격대가 없습니다</p></div>
          <div class="dv-map"><div class="dv-top"><div class="dv-h" title="왼쪽 롱 청산, 오른쪽 숏 청산. 수신 시작 이후 실제 체결만 센다"><h3 title="실제 강제 청산 체결">실제 청산</h3><span>수신 이후</span></div>
            <div class="dv-brow dv-head"><span></span><span>롱 청산</span><span>가격대</span><span>숏 청산</span><span></span></div></div>
            <div class="dv-buckets"></div><p class="rv-rows-empty dv-buckets-empty">수신을 시작한 뒤 강제 청산 체결이 아직 없습니다</p></div>
          <div class="mk-scroll"><table class="tbl dv-tape"><thead><tr><th class="l">시각</th><th class="l">구분</th><th>가격</th><th>금액</th></tr></thead><tbody></tbody></table>
            <p class="rv-rows-empty dv-tape-empty">체결 없음</p></div>
        </div>
      </section>
    </div>`;
  root.querySelector(".dv-symbols").replaceChildren(...MAJOR.map((s) => {
    const b = document.createElement("button");
    b.type = "button"; b.textContent = s.slice(0, -4); b.dataset.s = s; b.onclick = () => pick(s);
    return b;
  }));
  root.querySelector(".dv-all").onchange = (e) => { if (e.target.value) pick(e.target.value); else mark(); };
  mark();
  const f = { oi: (v) => v.toLocaleString("en-US", { maximumFractionDigits: 0 }), funding: (v) => v.toFixed(4) + "%", ratio: (v) => v.toFixed(1) + "%" };
  for (const box of el.querySelectorAll(".dv-chart")) charts[box.dataset.c] = lineChart(box, f[box.dataset.c]);
}
// The coin picked in the top bar is the coin shown here, when Bybit has a perpetual for it.
let asked = null;
addEventListener("argus:selected", (e) => {
  if (e.auto) return;
  asked = e.detail;
  if (root && document.body.dataset.view === "derivs") follow();
});
async function list() {
  try { listed = await contracts(); } catch { return; }      // the five majors still work without it
  const sel = root.querySelector(".dv-all");
  if (sel.options.length === listed.length - MAJOR.length + 1) return;
  const names = new Map(markets().map((m) => [m.market.slice(4), m.name]));
  const rest = listed.map((c) => c.symbol).filter((s) => !MAJOR.includes(s)).sort();
  sel.replaceChildren(new Option("다른 종목", ""), ...rest.map((s) => new Option(`${s.slice(0, -4)}  ${names.get(s.slice(0, -4)) || names.get(coinOf(s)) || ""}`, s)));
  mark();
}
function follow() {
  if (!asked || !listed.length) return;
  const want = asked, has = contractFor(want, listed), miss = root.querySelector(".dv-miss");
  asked = null;
  if (has && has !== symbol) pick(has);
  miss.hidden = !!has; miss.textContent = has ? "" : `${want.slice(4)} 선물 없음`;
}
export function show() { draw(); list().then(follow); timer = setInterval(draw, 5000); }
export function hide() { clearInterval(timer); }
