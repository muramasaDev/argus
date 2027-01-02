// Market overview: a treemap of traded value coloured by the day's change, and a sortable table of every KRW market.
import { markets, marketsMeta, fmtPrice, fmtPct, fmtValue, signClass, go } from "../shell.js";
import { INK, tint } from "./chartkit.js";
import * as watch from "./watchlist.js";
import { logo } from "./http.js";

let root, sort = { key: "value_24h", dir: -1 }, timer = null, filter = "", favOnly = false, alertFor = null;
const STAR = '<svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><path d="M8 1.8l1.9 3.9 4.3.6-3.1 3 .7 4.3L8 11.6l-3.8 2 .7-4.3-3.1-3 4.3-.6z" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/></svg>';
const BELL = '<svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><path d="M4 11V7.5a4 4 0 018 0V11l1.2 1.5H2.8zM6.6 14h2.8" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round"/></svg>';
const SURGE_NOTE = "전일 거래량이 이 종목의 직전 30일보다 크게 늘었습니다. 2024~2025년에 이런 종목은 다음 날 다른 종목보다 평균 0.28% 낮았습니다 (EXP-051). 과거 빈도이고 예측이 아닙니다";
const TOP = 48, TILE_AREA = 7000;     // most tiles drawn, and the average area a tile needs to stay a target one can hit

// Squarified treemap (Bruls, Huizing, van Wijk 2000): rectangles with area proportional to weight and aspect ratios near 1.
function squarify(items, x, y, w, h) {
  const out = [];
  const total = items.reduce((s, i) => s + i.weight, 0);
  let rest = items.map((i) => ({ ...i, area: (i.weight / total) * w * h }));
  while (rest.length) {
    const side = Math.min(w, h);
    let row = [], best = Infinity, sum = 0;
    for (const it of rest) {
      const s = sum + it.area;
      const worst = Math.max(...[...row, it].map((r) => Math.max((side * side * r.area) / (s * s), (s * s) / (side * side * r.area))));
      if (worst > best) break;
      row.push(it); sum = s; best = worst;
    }
    const thick = sum / side;
    let off = 0;
    for (const r of row) {
      const len = r.area / thick;
      out.push(w >= h ? { ...r, x, y: y + off, w: thick, h: len } : { ...r, x: x + off, y, w: len, h: thick });
      off += len;
    }
    if (w >= h) { x += thick; w -= thick; } else { y += thick; h -= thick; }
    rest = rest.slice(row.length);
  }
  return out;
}

const strength = (change) => 0.1 + 0.62 * Math.min(Math.abs(change) / 0.1, 1);     // full strength at ±10%
function tone(change) {
  return change > 0 ? tint(INK.upRgb, strength(change)) : change < 0 ? tint(INK.downRgb, strength(change)) : "var(--raise)";
}
// Text colour for a tile: the fill is the colour at that strength over black. Above a relative luminance of 0.18
// black text reads better than white, and both pass 4.5:1 at the crossing.
function inkOn(change) {
  if (!change) return "var(--ink)";
  const lin = (v) => { const c = (v * strength(change)) / 255; return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; };
  const [r, g, b] = (change > 0 ? INK.upRgb : INK.downRgb).split(",").map(Number);
  return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b) > 0.18 ? "var(--black)" : "var(--ink)";
}

function drawMap() {
  const box = root.querySelector(".mk-map");
  const { width, height } = box.getBoundingClientRect();
  if (width < 50 || height < 50) return;
  const top = [...markets()].sort((a, b) => b.value_24h - a.value_24h).slice(0, Math.max(16, Math.min(TOP, Math.floor((width * height) / TILE_AREA)))).filter((m) => m.value_24h > 0);
  const tiles = squarify(top.map((m) => ({ m, weight: m.value_24h })), 0, 0, width, height);
  box.replaceChildren(...tiles.map((t) => {
    const b = document.createElement("button");
    b.className = "mk-tile";
    b.style.cssText = `left:${t.x}px;top:${t.y}px;width:${t.w}px;height:${t.h}px;background:${tone(t.m.change)};color:${inkOn(t.m.change)}`;
    b.title = `${t.m.name} (${t.m.market}) ${fmtPct(t.m.change)}, 거래대금 ${fmtValue(t.m.value_24h)}`;
    const code = t.m.market.slice(4), pct = fmtPct(t.m.change), fits = (text) => t.w >= text.length * 8 + 4;      // 13px mono; the title holds the rest
    if (t.h > 22 && t.w > 36) b.innerHTML = `<b>${code}</b>${t.h > 46 && fits(pct) ? `<span class="num">${pct}</span>` : ""}`;
    b.onclick = () => { go("trade"); dispatchEvent(new CustomEvent("argus:open", { detail: t.m.market })); };
    return b;
  }));
}

function drawTable() {
  const q = filter.trim().toUpperCase();
  const waiting = new Set(watch.alerts().filter((a) => !a.hit).map((a) => a.market));
  const rows = markets().filter((m) => (!favOnly || watch.isFav(m.market)) && (!q || m.market.includes(q) || m.name.includes(filter.trim())))
    .sort((a, b) => (typeof a[sort.key] === "string" ? a[sort.key].localeCompare(b[sort.key]) : a[sort.key] - b[sort.key]) * sort.dir);
  const tb = root.querySelector(".mk-table tbody");
  tb.replaceChildren(...rows.map((m, i) => {
    const tr = document.createElement("tr");
    tr.tabIndex = 0;
    const cell = (text, cls) => { const td = tr.insertCell(); td.textContent = text; if (cls) td.className = cls; return td; };
    cell(i + 1, "num rank");
    const act = tr.insertCell(); act.className = "mk-act";
    const icon = (svg, on, label, fn) => {
      const b = document.createElement("button");
      b.type = "button"; b.className = "mk-ico"; b.innerHTML = svg; b.title = label; b.setAttribute("aria-label", `${m.market.slice(4)} ${label}`);
      b.setAttribute("aria-pressed", String(on));
      b.onclick = (e) => { e.stopPropagation(); fn(); };
      b.onkeydown = (e) => e.stopPropagation();
      act.append(b);
    };
    icon(STAR, watch.isFav(m.market), watch.isFav(m.market) ? "관심 종목에서 빼기" : "관심 종목에 넣기", () => watch.toggleFav(m.market));
    icon(BELL, waiting.has(m.market), "가격 알림", () => { alertFor = m.market; drawAlerts(true); });
    const name = tr.insertCell(); name.className = "l mk-name"; name.title = m.name;
    name.innerHTML = `<b>${m.market.slice(4)}</b> <span class="muted"></span>`; name.lastChild.textContent = m.name; name.prepend(logo(m.market));
    cell(fmtPrice(m.price), "num " + signClass(m.change));
    cell(fmtPct(m.change), "num " + signClass(m.change));
    cell(fmtValue(m.value_24h), "num");
    cell(fmtPrice(m.high), "num"); cell(fmtPrice(m.low), "num");
    const tags = [m.warning ? "유의" : "", m.young_days != null ? `상장 ${m.young_days}일` : "", m.vol_surge ? "거래량 급증" : ""].filter(Boolean).join(", ");
    const tagCell = cell(tags, tags ? "warn" : "");
    if (m.vol_surge) tagCell.title = SURGE_NOTE;      // EXP-051: a past frequency, not a forecast
    tr.onclick = () => { go("trade"); dispatchEvent(new CustomEvent("argus:open", { detail: m.market })); };
    tr.onkeydown = (e) => { if (e.key === "Enter") tr.onclick(); };
    tr.title = "주문 화면에서 열기";
    return tr;
  }));
  root.querySelectorAll(".mk-table th[data-k]").forEach((th) => th.setAttribute("aria-sort", th.dataset.k === sort.key ? (sort.dir < 0 ? "descending" : "ascending") : "none"));
}

function drawAlerts(focus) {
  const bar = root.querySelector(".mk-alerts"), list = watch.alerts();
  bar.hidden = !alertFor && !list.length;
  const form = bar.querySelector("form");
  form.hidden = !alertFor;
  if (alertFor) {
    const m = markets().find((x) => x.market === alertFor);
    bar.querySelector(".mk-al-mkt").textContent = alertFor.slice(4);
    bar.querySelector(".mk-al-now").textContent = m ? "현재가 " + fmtPrice(m.price) : "";
    if (focus) { const i = bar.querySelector("input"); i.value = ""; i.focus(); }
  }
  bar.querySelector(".mk-al-list").replaceChildren(...list.map((a) => {
    const c = document.createElement("button");
    c.type = "button"; c.className = "chip mk-al" + (a.hit ? " hit" : "");
    c.textContent = `${a.market.slice(4)} ${fmtPrice(a.price)} ${a.up ? "이상" : "이하"}${a.hit ? ", 도달" : ""}`;
    c.title = "눌러서 지우기";
    c.onclick = () => watch.removeAlert(a.id);
    return c;
  }));
}

function drawSummary() {
  const list = markets(), meta = marketsMeta();
  const up = list.filter((m) => m.change > 0).length, down = list.filter((m) => m.change < 0).length;
  const total = list.reduce((s, m) => s + m.value_24h, 0);
  const el = root.querySelector(".mk-sum");
  el.innerHTML = `<div title="원화 시장 상장 종목 수"><dt>종목</dt><dd class="num">${list.length}</dd></div>
    <div><dt>상승</dt><dd class="num up">${up}</dd></div><div><dt>하락</dt><dd class="num down">${down}</dd></div>
    <div><dt>보합</dt><dd class="num">${list.length - up - down}</dd></div>
    <div title="24시간 거래대금 합계"><dt>거래대금</dt><dd class="num">${fmtValue(total)}</dd></div>`;
  const age = root.querySelector(".mk-age");
  if (meta.error) { age.textContent = "시세 조회 실패: " + meta.error; age.className = "view-note mk-age warn"; }
  else if (meta.ts) { age.textContent = `${Math.max(0, Math.round((Date.now() - meta.ts) / 1000))}초 전`; age.title = "전 종목 시세를 마지막으로 받은 때"; age.className = "view-note mk-age"; }
}

function draw() { drawSummary(); drawMap(); drawTable(); drawAlerts(); }

export function mount(el) {
  root = el;
  el.innerHTML = `
    <header class="view-bar">
      <h1>시세</h1>
      <span class="wt-lbl">업비트 현물, 원화</span>
      <dl class="mk-sum"></dl>
      <span class="view-note mk-age"></span>
    </header>
    <div class="mk-body">
      <section class="panel mk-map-panel" aria-label="거래대금 지도">
        <div class="ph"><h2 class="ttl">거래대금 지도</h2><span class="sub" title="면적은 24시간 거래대금, 색은 전일 대비 등락률">상위 ${TOP}종목</span>
          <span class="right mk-legend" aria-hidden="true"><i style="background:${tone(-0.1)}"></i>-10%<i style="background:${tone(-0.03)}"></i><i style="background:var(--raise)"></i>0<i style="background:${tone(0.03)}"></i><i style="background:${tone(0.1)}"></i>+10%</span></div>
        <div class="mk-map"></div>
      </section>
      <section class="panel mk-list" aria-label="전 종목 시세">
        <div class="ph"><h2 class="ttl" title="전 종목 시세">전 종목</h2><button type="button" class="chip mk-fav" aria-pressed="false" title="관심 종목만 보기">관심</button><input class="mk-filter" type="search" placeholder="종목 검색" aria-label="종목 검색"></div>
        <div class="mk-alerts" hidden>
          <form autocomplete="off"><b class="mk-al-mkt"></b><span class="muted mk-al-now"></span>
            <input class="tk-input num" inputmode="decimal" placeholder="알림 가격" aria-label="알림 가격">
            <button type="submit" class="chip fill">알림 추가</button><button type="button" class="chip mk-al-cancel">취소</button>
            <span class="mk-al-msg" role="status"></span></form>
          <div class="mk-al-list"></div>
        </div>
        <div class="mk-scroll"><table class="tbl mk-table">
          <thead><tr><th>순위</th><th aria-label="관심·알림"></th><th data-k="market" class="l">종목</th><th data-k="price">현재가</th><th data-k="change">등락률</th>
            <th data-k="value_24h">거래대금</th><th data-k="high">고가</th><th data-k="low">저가</th><th title="상장 180일 이내, 유의 종목 표시">비고</th></tr></thead>
          <tbody></tbody></table></div>
      </section>
    </div>`;
  el.querySelectorAll(".mk-table th[data-k]").forEach((th) => (th.onclick = () => {
    sort = { key: th.dataset.k, dir: sort.key === th.dataset.k ? -sort.dir : th.dataset.k === "market" ? 1 : -1 };
    drawTable();
  }));
  el.querySelector(".mk-filter").oninput = (e) => { filter = e.target.value; drawTable(); };
  el.querySelector(".mk-fav").onclick = (e) => { favOnly = !favOnly; e.currentTarget.setAttribute("aria-pressed", String(favOnly)); drawTable(); };
  el.querySelector(".mk-al-cancel").onclick = () => { alertFor = null; drawAlerts(); };
  el.querySelector(".mk-alerts form").onsubmit = (e) => {
    e.preventDefault();
    const m = markets().find((x) => x.market === alertFor), msg = el.querySelector(".mk-al-msg");
    const price = Number(e.currentTarget.querySelector("input").value.replace(/,/g, ""));
    if (!m || !watch.addAlert(alertFor, price, m.price)) { msg.textContent = "현재가와 다른 0보다 큰 가격을 입력하세요"; return; }
    msg.textContent = ""; alertFor = null;
    drawAlerts();
  };
  addEventListener("argus:watch", () => { if (root) { drawTable(); drawAlerts(); } });
  new ResizeObserver(() => drawMap()).observe(el.querySelector(".mk-map"));
}
export function show() { draw(); timer = setInterval(draw, 5000); }
export function hide() { clearInterval(timer); }
