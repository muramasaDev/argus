// Pair search on the order screen, filtered as you type: every KRW market of the exchange, or with the futures ticket open every
// Bybit USDT perpetual. A contract whose coin Upbit does not list cannot be ordered here; it is shown with that reason and opens as a chart.
// Choosing a market opens it on the order screen (the terminal starts following it if it was not);
// the button at the end of a row opens it as a chart pane instead.
import { markets, fmtPrice, fmtPct, fmtValue, signClass, go } from "../shell.js";
import * as panes from "./panes.js";
import { logo } from "./http.js";
import { contracts, contractsNow, marketFor, coinOf, fmtUsd, fmtUsdt } from "./contracts.js";
import * as analysis from "./analysis.js";

const $ = (id) => document.getElementById(id);
const COLS = [["market", "종목"], ["price", "현재가"], ["change", "등락"], ["value_24h", "거래대금"]];
const STEP = { ArrowDown: 1, ArrowUp: -1, PageDown: 10, PageUp: -10 };
let sort = { key: "value_24h", dir: -1 }, watched = new Set(), added = new Set(), cursor = 0, rows = [];

const perp = () => $("tk-perp").getAttribute("aria-pressed") === "true" && !$("tk-perp").hidden;
// Both lists in the same fields. "market" is the won market the order screen follows, null for a contract Upbit has no coin for.
function list() {
  const won = markets();
  if (!perp()) return won.map((m) => ({ ...m, code: m.market.slice(4), coin: m.market }));
  const names = new Map(won.map((m) => [m.market, m.name]));
  return contractsNow().rows.map((c) => {
    const market = marketFor(c.symbol, won);
    return { market, symbol: c.symbol, code: c.symbol.replace(/USDT$/, ""), coin: "KRW-" + coinOf(c.symbol), name: names.get(market) || "", price: c.last, change: c.change_24h, value_24h: c.turnover_24h_usd };
  });
}
function matches(m, q) {
  return !q || m.code.toLowerCase().includes(q) || (m.name || "").toLowerCase().includes(q);
}

function draw() {
  const q = $("pairs-q").value.trim().toLowerCase().replace(/^krw-/, "").replace(/(?<=.)usdt$/, ""), fut = perp(), all = list();
  rows = all.filter((m) => matches(m, q));
  const { key, dir } = sort;
  rows.sort((x, y) => (key === "market" ? x.code.localeCompare(y.code) : (x[key] ?? -Infinity) - (y[key] ?? -Infinity)) * dir);
  cursor = Math.min(cursor, Math.max(0, rows.length - 1));
  $("pairs-q").placeholder = fut ? "선물 종목 검색" : "현물 종목 검색";
  $("pairs-head").querySelector('[data-k="change"]').textContent = fut ? "24시간" : "등락";
  for (const th of $("pairs-head").children) {
    const on = th.dataset.k === key;
    th.setAttribute("aria-sort", on ? (dir > 0 ? "ascending" : "descending") : "none");
    if (on) th.setAttribute("aria-label", `${th.textContent} ${dir > 0 ? "오름차순" : "내림차순"}`);      // a button does not announce aria-sort
    else th.removeAttribute("aria-label");
  }
  $("pairs-empty").hidden = rows.length > 0;
  $("pairs-empty").textContent = all.length ? "맞는 종목이 없습니다" : "종목 목록을 받는 중입니다";
  $("pairs-list").replaceChildren(...rows.map((m, i) => {
    const li = document.createElement("li");
    li.setAttribute("role", "option"); li.setAttribute("aria-selected", String(i === cursor)); li.dataset.i = i; li.id = `pairs-o-${i}`;
    const cell = (text, cls) => { const s = document.createElement("span"); s.textContent = text; if (cls) s.className = cls; return s; };
    const name = document.createElement("span");
    name.className = "pr-name";
    name.append(logo(m.coin), cell(m.code, "pr-code"), cell(m.name || "", "pr-ko"));
    if (!m.market) { name.append(cell("업비트 미상장", "pr-off")); li.title = "주문 불가. 차트 화면에서 열기"; }
    else if (watched.has(m.market)) name.append(cell("감시", "pr-on"));
    const act = document.createElement("button");
    act.type = "button"; act.className = "pr-act";
    if (!m.market) { act.dataset.act = "chart"; act.textContent = "차트"; act.title = "차트 화면에서 엽니다"; }
    else if (added.has(m.market)) { act.dataset.act = "unwatch"; act.textContent = "해제"; act.title = "감시 종목에서 뺍니다"; }
    else { act.dataset.act = "pane"; act.textContent = "차트"; act.title = "차트 창으로 엽니다"; }
    li.append(name, cell(fut ? fmtUsdt(m.price) : fmtPrice(m.price), "num " + signClass(m.change)), cell(fmtPct(m.change), "num " + signClass(m.change)), cell(fut ? fmtUsd(m.value_24h) : fmtValue(m.value_24h), "num"), act);
    return li;
  }));
  point();
}

// The search box keeps the focus; this tells a screen reader which row the arrow keys are on.
function point() {
  if (rows.length) $("pairs-q").setAttribute("aria-activedescendant", `pairs-o-${cursor}`);
  else $("pairs-q").removeAttribute("aria-activedescendant");
}

function show(on) {
  const box = $("pairs");
  box.hidden = !on;
  $("pair-open").setAttribute("aria-expanded", String(on));
  if (!on) return;
  $("pairs-q").value = ""; cursor = 0; draw(); $("pairs-q").focus();
  if (perp()) contracts().then(() => { if (!box.hidden) draw(); }, () => { $("pairs-empty").textContent = "종목 목록 조회 실패"; });
}

function choose(m) {
  show(false);
  if (m.market) return dispatchEvent(new CustomEvent("argus:open", { detail: m.market }));
  const s = analysis.saved();
  analysis.open(m.symbol, s.unit, s.threshold); go("analysis");
}

export function init() {
  $("pair-open").onclick = (e) => { e.stopPropagation(); show($("pairs").hidden); };
  $("pairs-q").oninput = () => { cursor = 0; draw(); };
  $("pairs-head").onclick = (e) => {
    const k = e.target.closest("[data-k]")?.dataset.k;
    if (!k) return;
    sort = { key: k, dir: sort.key === k ? -sort.dir : k === "market" ? 1 : -1 };
    draw();
  };
  $("pairs-list").onclick = (e) => {
    const li = e.target.closest("li");
    if (!li) return;
    const act = e.target.closest("[data-act]")?.dataset.act, m = rows[Number(li.dataset.i)];
    if (act === "pane") { panes.show(m.market); show(false); }
    else if (act === "unwatch") dispatchEvent(new CustomEvent("argus:unwatch", { detail: m.market }));
    else choose(m);
  };
  $("pairs").onkeydown = (e) => {
    if (e.key === "Escape") { show(false); $("pair-open").focus(); }
    else if (e.key in STEP) {
      e.preventDefault();
      cursor = Math.max(0, Math.min(rows.length - 1, cursor + STEP[e.key]));
      const items = $("pairs-list").children;
      for (let i = 0; i < items.length; i++) items[i].setAttribute("aria-selected", String(i === cursor));
      items[cursor]?.scrollIntoView({ block: "nearest" });
      point();
    } else if (e.key === "Enter" && e.target === $("pairs-q") && rows[cursor]) choose(rows[cursor]);
  };
  addEventListener("click", (e) => { if (!$("pairs").hidden && !$("pairs").contains(e.target)) show(false); });
  addEventListener("argus:markets", (e) => {
    watched = new Set(e.detail.markets); added = new Set(e.detail.added);
    if (!$("pairs").hidden) draw();
  });
  for (const b of document.querySelectorAll("#tabs .tab")) watched.add(b.dataset.m);      // the list arrived before this module loaded
}
