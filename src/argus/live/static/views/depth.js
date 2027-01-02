// Depth heatmap: resting order-book size by price over time, with trade prints on top.
// The history lives in the terminal's memory, one book a second, so it starts when the terminal starts.
import { getJson } from "./http.js";
import { fmtPrice, fmtPct, fmtValue } from "../shell.js";
import { INK, tint } from "./chartkit.js";

const KEY = "argus.depth.v1";
const KST = 9 * 3600;
const WINDOWS = [[300, "5분"], [900, "15분"], [1800, "30분"]];
const AXIS_W = 100, AXIS_H = 24, KEEP = 1800, MAX_GAP_S = 3;
const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const clock = (t) => new Date((t + KST) * 1000).toISOString().slice(11, 19);

let root, canvas, ctx, state, timer = null, seq = 0;
let rows = [], trades = [], walls = [], marketList = [], view = null;

function load() {
  try { state = JSON.parse(localStorage.getItem(KEY)); } catch { state = null; }
  state = { market: "KRW-BTC", window: 900, ...(state || {}) };
}
const save = () => localStorage.setItem(KEY, JSON.stringify(state));

// The coin picked in the top bar is the coin shown here.
addEventListener("argus:selected", (e) => {
  if (e.auto) return;      // a reconnect, not a choice: the market picked here stays
  if (!state) load();
  if (state.market === e.detail) return;
  state.market = e.detail; save();
  if (root && document.body.dataset.view === "depth") reset();
});

function controls() {
  dispatchEvent(new CustomEvent("argus:shown", { detail: { view: "depth", market: state.market } }));
  const g = root.querySelector(".dp-markets");
  if (g.children.length !== marketList.length) {
    g.replaceChildren(...marketList.map((m) => {
      const b = document.createElement("button");
      b.textContent = m.slice(4); b.dataset.m = m;
      b.onclick = () => { state.market = m; save(); reset(); };
      return b;
    }));
  }
  g.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", b.dataset.m === state.market));
  root.querySelectorAll(".dp-windows button").forEach((b) => b.setAttribute("aria-pressed", Number(b.dataset.w) === state.window));
}

function reset() { rows = []; trades = []; walls = []; view = null; controls(); draw(); poll(); }

// 98th percentile of the level values on screen: the size that maps to full brightness
function reference(vis) {
  const sample = [];
  const step = Math.max(1, Math.floor(vis.length / 120));
  for (let i = 0; i < vis.length; i += step) {
    const [, ap, as, bp, bs] = vis[i];
    for (let k = 0; k < ap.length; k++) sample.push(ap[k] * as[k]);
    for (let k = 0; k < bp.length; k++) sample.push(bp[k] * bs[k]);
  }
  sample.sort((a, b) => a - b);
  return sample.length ? sample[Math.floor(sample.length * 0.98)] || 1 : 1;
}

function draw() {
  const box = canvas.parentElement.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  if (canvas.width !== Math.round(box.width * dpr) || canvas.height !== Math.round(box.height * dpr)) {
    canvas.width = Math.round(box.width * dpr); canvas.height = Math.round(box.height * dpr);
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const W = box.width - AXIS_W, H = box.height - AXIS_H;
  ctx.clearRect(0, 0, box.width, box.height);
  const empty = root.querySelector(".dp-empty");
  const end = rows.length ? rows[rows.length - 1][0] : 0;
  const vis = rows.filter((r) => r[0] > end - state.window);
  empty.hidden = vis.length > 0;
  if (!vis.length || W <= 0 || H <= 0) { view = null; return; }

  let lo = Infinity, hi = -Infinity;
  for (const [, ap, , bp] of vis) { hi = Math.max(hi, ap[ap.length - 1]); lo = Math.min(lo, bp[bp.length - 1]); }
  const last = vis[vis.length - 1];
  let tick = Infinity;
  for (let k = 1; k < last[1].length; k++) tick = Math.min(tick, Math.abs(last[1][k] - last[1][k - 1]) || Infinity);
  if (!isFinite(tick)) tick = (hi - lo) / 60 || 1;
  lo -= tick; hi += tick;
  const x = (t) => ((t - (end - state.window)) / state.window) * W;
  const y = (p) => H - ((p - lo) / (hi - lo)) * H;
  const cell = Math.max(1, (tick / (hi - lo)) * H);
  const ref = Math.log1p(reference(vis));
  const colW = W / state.window;

  for (let i = 0; i < vis.length; i++) {
    const [t, ap, as, bp, bs] = vis[i];
    const next = i + 1 < vis.length ? vis[i + 1][0] : t + 1;
    const w = Math.max(1, Math.min(next - t, MAX_GAP_S) * colW + 0.5);      // a gap in the feed stays empty
    const x0 = x(t);
    for (const [ps, ss] of [[ap, as], [bp, bs]]) {
      for (let k = 0; k < ps.length; k++) {
        const a = Math.min(1, Math.log1p(ps[k] * ss[k]) / ref);
        ctx.fillStyle = tint(INK.textRgb, (0.03 + 0.92 * a * a * a).toFixed(3));
        ctx.fillRect(x0, y(ps[k]) - cell / 2, w, cell);
      }
    }
  }
  // best bid and ask
  for (const [idx, color] of [[1, css("--faint")], [3, css("--faint")]]) {
    ctx.strokeStyle = color; ctx.lineWidth = 1; ctx.beginPath();
    let prev = null;
    for (const r of vis) {
      const px = x(r[0]), py = y(r[idx][0]);
      if (prev == null || r[0] - prev > MAX_GAP_S) ctx.moveTo(px, py); else ctx.lineTo(px, py);
      prev = r[0];
    }
    ctx.stroke();
  }
  // trade prints: taker buys in the up colour, taker sells in the down colour, area by traded value
  const tmax = Math.max(1, ...trades.map((t) => t[1] * t[2]));
  for (const [ts, p, v, buy] of trades) {
    const t = ts / 1000;
    if (t <= end - state.window || p < lo || p > hi) continue;
    ctx.fillStyle = buy ? css("--up") : css("--down");
    ctx.beginPath(); ctx.arc(x(t), y(p), 1.5 + 5 * Math.sqrt((p * v) / tmax), 0, Math.PI * 2); ctx.fill();
  }
  // axes
  ctx.fillStyle = css("--bg"); ctx.fillRect(W, 0, AXIS_W, box.height); ctx.fillRect(0, H, box.width, AXIS_H);
  ctx.strokeStyle = css("--line"); ctx.beginPath(); ctx.moveTo(W + 0.5, 0); ctx.lineTo(W + 0.5, H); ctx.moveTo(0, H + 0.5); ctx.lineTo(W, H + 0.5); ctx.stroke();
  ctx.fillStyle = css("--muted"); ctx.font = `13px ${css("--mono")}`; ctx.textBaseline = "middle"; ctx.textAlign = "left";
  const mid = (last[1][0] + last[3][0]) / 2;
  for (let i = 0; i <= 6; i++) { const p = lo + ((hi - lo) * i) / 6; if (Math.abs(y(p) - y(mid)) > 16) ctx.fillText(fmtPrice(Math.round(p / tick) * tick), W + 8, Math.min(H - 6, Math.max(6, y(p)))); }      // a price the book can hold
  ctx.textAlign = "center";
  for (let i = 1; i < 5; i++) { const t = end - state.window + (state.window * i) / 5; ctx.fillText(clock(Math.round(t)), x(t), H + AXIS_H / 2); }
  ctx.fillStyle = css("--ink"); ctx.textAlign = "left"; ctx.fillRect(W, y(mid) - 8, AXIS_W, 16);
  ctx.fillStyle = "#000"; ctx.fillText(fmtPrice(mid), W + 8, y(mid));
  view = { vis, x, lo, hi, H, W, end, tick };

  const first = vis[0][0];
  root.querySelector(".dp-age").textContent = `${clock(first)} ~ ${clock(end)} KST, 호가 ${vis.length.toLocaleString("ko-KR")}건, 밝기 기준 ${fmtValue(Math.expm1(ref))}`;
}

function drawWalls() {
  const tb = root.querySelector(".dp-walls tbody");
  tb.replaceChildren(...walls.map((w) => {
    const tr = document.createElement("tr");
    for (const [text, cls] of [[w.side === "ask" ? "매도" : "매수", "l " + (w.side === "ask" ? "down" : "up")], [fmtPrice(w.price), "num"],
      [fmtValue(w.krw), "num"], [fmtPct(w.gap), "num muted"]]) {
      const td = tr.insertCell(); td.textContent = text; td.className = cls;
    }
    return tr;
  }));
}

function readout(e) {
  const out = root.querySelector(".dp-read");
  if (!view) { out.textContent = ""; return; }
  const r = canvas.getBoundingClientRect();
  const px = e.clientX - r.left, py = e.clientY - r.top;
  if (px > view.W || py > view.H) { out.textContent = ""; return; }
  const t = view.end - state.window + (px / view.W) * state.window;
  const price = view.lo + ((view.H - py) / view.H) * (view.hi - view.lo);
  let row = null;
  for (const v of view.vis) { if (v[0] <= t) row = v; else break; }
  if (!row || t - row[0] > MAX_GAP_S) { out.textContent = `${clock(Math.round(t))}, 기록 없음`; return; }
  let best = null;
  for (const [ps, ss, side] of [[row[1], row[2], "매도"], [row[3], row[4], "매수"]]) {
    for (let k = 0; k < ps.length; k++) if (!best || Math.abs(ps[k] - price) < Math.abs(best[0] - price)) best = [ps[k], ss[k], side];
  }
  out.textContent = Math.abs(best[0] - price) > view.tick ? `${clock(row[0])}, ${fmtPrice(price)}, 호가 범위 밖`
    : `${clock(row[0])}, ${best[2]} ${fmtPrice(best[0])}, 잔량 ${fmtValue(best[0] * best[1])}`;
}

async function poll() {
  const my = ++seq, market = state.market;
  const since = rows.length ? rows[rows.length - 1][0] : 0;
  const msg = root.querySelector(".dp-msg");
  try {
    const d = await getJson("/market/depth", { market, since, limit: KEEP });
    if (my !== seq || market !== state.market) return;
    marketList = d.markets;
    if (!marketList.includes(state.market)) { state.market = marketList[0]; save(); return reset(); }
    rows = rows.concat(d.rows).slice(-KEEP);
    const floor = rows.length ? (rows[0][0] - 1) * 1000 : 0;
    trades = trades.concat(d.trades).filter((t) => t[0] > floor);
    walls = d.walls;
    msg.hidden = true;
  } catch (e) {
    if (my !== seq) return;
    msg.hidden = false; msg.textContent = "호가 이력 조회 실패: " + e.message;
  }
  controls(); draw(); drawWalls();
}

export function mount(el) {
  root = el;
  load();
  el.innerHTML = `
    <header class="view-bar">
      <h1>호가 히트맵</h1>
      <div class="sgroup dp-markets" role="group" aria-label="종목"></div>
      <div class="sgroup dp-windows" role="group" aria-label="표시 구간">${WINDOWS.map(([w, l]) => `<button data-w="${w}">${l}</button>`).join("")}</div>
      <span class="dp-read num" aria-live="off"></span>
      <span class="view-note dp-age"></span>
    </header>
    <p class="ra-err dp-msg" hidden></p>
    <div class="dp-body">
      <section class="panel dp-map" aria-label="가격대별 호가 잔량">
        <div class="ph"><h2 class="ttl">가격대별 잔량</h2><span class="sub" title="밝을수록 그 가격에 걸린 금액이 큽니다, 점은 체결(초록 매수, 빨강 매도), 크기는 체결 금액">밝기: 잔량, 점: 체결</span></div>
        <div class="dp-canvas"><canvas></canvas>
          <p class="empty dp-empty" hidden>아직 쌓인 호가 이력이 없습니다. 터미널이 시세를 받기 시작하면 1초에 한 장씩 쌓입니다.</p></div>
      </section>
      <section class="panel dp-side" aria-label="큰 호가">
        <div class="ph"><h2 class="ttl">큰 호가</h2><span class="sub" title="지금 호가창에서 금액이 큰 순">금액순</span></div>
        <div class="mk-scroll"><table class="tbl dp-walls"><thead><tr><th class="l">구분</th><th>가격</th><th title="잔량 금액">금액</th><th title="중간가 대비 거리">거리</th></tr></thead><tbody></tbody></table></div>
        <p class="an-note" title="이력은 터미널 메모리에만 있고 최대 30분입니다. 터미널을 다시 켜면 처음부터 쌓입니다. 큰 호가는 체결 전에 취소될 수 있어 지지나 저항의 근거가 되지 않습니다.">30분 이력. 지지·저항 근거 아님</p>
      </section>
    </div>`;
  canvas = el.querySelector("canvas");
  ctx = canvas.getContext("2d");
  canvas.onmousemove = readout;
  canvas.onmouseleave = () => { el.querySelector(".dp-read").textContent = ""; };
  el.querySelectorAll(".dp-windows button").forEach((b) => (b.onclick = () => { state.window = Number(b.dataset.w); save(); controls(); draw(); }));
  new ResizeObserver(() => draw()).observe(canvas.parentElement);
}

export function show() { controls(); poll(); timer = setInterval(poll, 1000); }
export function hide() { clearInterval(timer); }
