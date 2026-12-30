// Market overview: a treemap of traded value coloured by the day's change, and a sortable table of every KRW market.
import { markets, marketsMeta, fmtPrice, fmtPct, fmtValue, signClass, go } from "../shell.js";
import * as multichart from "./multichart.js";
import { INK, tint } from "./chartkit.js";

let root, sort = { key: "value_24h", dir: -1 }, timer = null, filter = "";
const TOP = 48;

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

function tone(change) {
  const a = 0.1 + 0.62 * Math.min(Math.abs(change) / 0.1, 1);     // full strength at ±10%
  return change > 0 ? tint(INK.upRgb, a) : change < 0 ? tint(INK.downRgb, a) : "var(--raise)";
}

function drawMap() {
  const box = root.querySelector(".mk-map");
  const { width, height } = box.getBoundingClientRect();
  if (width < 50 || height < 50) return;
  const top = [...markets()].sort((a, b) => b.value_24h - a.value_24h).slice(0, TOP).filter((m) => m.value_24h > 0);
  const tiles = squarify(top.map((m) => ({ m, weight: m.value_24h })), 0, 0, width, height);
  box.replaceChildren(...tiles.map((t) => {
    const b = document.createElement("button");
    b.className = "mk-tile";
    b.style.cssText = `left:${t.x}px;top:${t.y}px;width:${t.w}px;height:${t.h}px;background:${tone(t.m.change)}`;
    b.title = `${t.m.name} (${t.m.market}) ${fmtPct(t.m.change)} · 거래대금 ${fmtValue(t.m.value_24h)}`;
    if (t.w > 44 && t.h > 30) b.innerHTML = `<b>${t.m.market.slice(4)}</b>${t.h > 46 ? `<span class="num">${fmtPct(t.m.change)}</span>` : ""}`;
    b.onclick = () => { multichart.open(t.m.market); go("multi"); };
    return b;
  }));
}

function drawTable() {
  const q = filter.trim().toUpperCase();
  const rows = markets().filter((m) => !q || m.market.includes(q) || m.name.includes(filter.trim()))
    .sort((a, b) => (typeof a[sort.key] === "string" ? a[sort.key].localeCompare(b[sort.key]) : a[sort.key] - b[sort.key]) * sort.dir);
  const tb = root.querySelector(".mk-table tbody");
  tb.replaceChildren(...rows.map((m, i) => {
    const tr = document.createElement("tr");
    tr.tabIndex = 0;
    const cell = (text, cls) => { const td = tr.insertCell(); td.textContent = text; if (cls) td.className = cls; };
    cell(i + 1, "num rank");
    const name = tr.insertCell(); name.className = "l";
    name.innerHTML = `<b>${m.market.slice(4)}</b> <span class="muted"></span>`; name.lastChild.textContent = m.name;
    cell(fmtPrice(m.price), "num " + signClass(m.change));
    cell(fmtPct(m.change), "num " + signClass(m.change));
    cell(fmtValue(m.value_24h), "num");
    cell(fmtPrice(m.high), "num"); cell(fmtPrice(m.low), "num");
    const tags = [m.warning ? "유의" : "", m.young_days != null ? `상장 ${m.young_days}일` : ""].filter(Boolean).join(" · ");
    cell(tags, tags ? "warn" : "");
    tr.onclick = () => { multichart.open(m.market); go("multi"); };
    tr.onkeydown = (e) => { if (e.key === "Enter") tr.onclick(); };
    return tr;
  }));
  root.querySelectorAll(".mk-table th[data-k]").forEach((th) => th.setAttribute("aria-sort", th.dataset.k === sort.key ? (sort.dir < 0 ? "descending" : "ascending") : "none"));
}

function drawSummary() {
  const list = markets(), meta = marketsMeta();
  const up = list.filter((m) => m.change > 0).length, down = list.filter((m) => m.change < 0).length;
  const total = list.reduce((s, m) => s + m.value_24h, 0);
  const el = root.querySelector(".mk-sum");
  el.innerHTML = `<div><dt>상장 종목</dt><dd class="num">${list.length}</dd></div>
    <div><dt>상승</dt><dd class="num up">${up}</dd></div><div><dt>하락</dt><dd class="num down">${down}</dd></div>
    <div><dt>보합</dt><dd class="num">${list.length - up - down}</dd></div>
    <div><dt>24시간 거래대금</dt><dd class="num">${fmtValue(total)}</dd></div>`;
  const age = root.querySelector(".mk-age");
  if (meta.error) { age.textContent = "시세 조회 실패: " + meta.error; age.className = "view-note mk-age warn"; }
  else if (meta.ts) { age.textContent = `${Math.max(0, Math.round((Date.now() - meta.ts) / 1000))}초 전 시세`; age.className = "view-note mk-age"; }
}

function draw() { drawSummary(); drawMap(); drawTable(); }

export function mount(el) {
  root = el;
  el.innerHTML = `
    <header class="view-bar">
      <h1>시세 현황</h1>
      <dl class="mk-sum"></dl>
      <span class="view-note mk-age"></span>
    </header>
    <div class="mk-body">
      <section class="panel mk-map-panel" aria-label="거래대금 지도">
        <h2><span class="ttl">거래대금 지도</span><span class="sub">면적은 24시간 거래대금, 색은 전일 대비 등락률 (상위 ${TOP}종목)</span>
          <span class="right mk-legend" aria-hidden="true"><i style="background:${tone(-0.1)}"></i>-10%<i style="background:${tone(-0.03)}"></i><i style="background:var(--raise)"></i>0<i style="background:${tone(0.03)}"></i><i style="background:${tone(0.1)}"></i>+10%</span></h2>
        <div class="mk-map"></div>
      </section>
      <section class="panel mk-list" aria-label="전 종목 시세">
        <h2><span class="ttl">전 종목 시세</span><input class="mk-filter" type="search" placeholder="종목 검색" aria-label="종목 검색"></h2>
        <div class="mk-scroll"><table class="tbl mk-table">
          <thead><tr><th>순위</th><th data-k="market" class="l">종목</th><th data-k="price">현재가</th><th data-k="change">등락률</th>
            <th data-k="value_24h">거래대금</th><th data-k="high">고가</th><th data-k="low">저가</th><th>구분</th></tr></thead>
          <tbody></tbody></table></div>
      </section>
    </div>`;
  el.querySelectorAll(".mk-table th[data-k]").forEach((th) => (th.onclick = () => {
    sort = { key: th.dataset.k, dir: sort.key === th.dataset.k ? -sort.dir : th.dataset.k === "market" ? 1 : -1 };
    drawTable();
  }));
  el.querySelector(".mk-filter").oninput = (e) => { filter = e.target.value; drawTable(); };
  new ResizeObserver(() => drawMap()).observe(el.querySelector(".mk-map"));
}
export function show() { draw(); timer = setInterval(draw, 5000); }
export function hide() { clearInterval(timer); }
