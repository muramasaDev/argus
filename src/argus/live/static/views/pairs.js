// Pair search on the order screen: every KRW market of the exchange, filtered as you type.
// Choosing a market opens it on the order screen (the terminal starts following it if it was not);
// the button at the end of a row opens it as a chart pane instead.
import { markets, fmtPrice, fmtPct, fmtValue, signClass } from "../shell.js";
import * as panes from "./panes.js";
import { logo } from "./http.js";

const $ = (id) => document.getElementById(id);
const COLS = [["market", "종목"], ["price", "현재가"], ["change", "등락"], ["value_24h", "거래대금"]];
const STEP = { ArrowDown: 1, ArrowUp: -1, PageDown: 10, PageUp: -10 };
let sort = { key: "value_24h", dir: -1 }, watched = new Set(), added = new Set(), cursor = 0, rows = [];

function matches(m, q) {
  if (!q) return true;
  return m.market.slice(4).toLowerCase().includes(q) || (m.name || "").toLowerCase().includes(q);
}

function draw() {
  const q = $("pairs-q").value.trim().toLowerCase().replace(/^krw-/, "");
  rows = markets().filter((m) => matches(m, q));
  const { key, dir } = sort;
  rows.sort((x, y) => (key === "market" ? x.market.localeCompare(y.market) : (x[key] ?? -Infinity) - (y[key] ?? -Infinity)) * dir);
  cursor = Math.min(cursor, Math.max(0, rows.length - 1));
  for (const th of $("pairs-head").children) {
    const on = th.dataset.k === key;
    th.setAttribute("aria-sort", on ? (dir > 0 ? "ascending" : "descending") : "none");
    if (on) th.setAttribute("aria-label", `${th.textContent} ${dir > 0 ? "오름차순" : "내림차순"}`);      // a button does not announce aria-sort
    else th.removeAttribute("aria-label");
  }
  $("pairs-empty").hidden = rows.length > 0;
  $("pairs-empty").textContent = markets().length ? "맞는 종목이 없습니다" : "종목 목록을 받는 중입니다";
  $("pairs-list").replaceChildren(...rows.map((m, i) => {
    const li = document.createElement("li");
    li.setAttribute("role", "option"); li.setAttribute("aria-selected", String(i === cursor)); li.dataset.m = m.market; li.id = `pairs-o-${i}`;
    const cell = (text, cls) => { const s = document.createElement("span"); s.textContent = text; if (cls) s.className = cls; return s; };
    const name = document.createElement("span");
    name.className = "pr-name";
    name.append(logo(m.market), cell(m.market.slice(4), "pr-code"), cell(m.name || "", "pr-ko"));
    if (watched.has(m.market)) name.append(cell("감시", "pr-on"));
    const act = document.createElement("button");
    act.type = "button"; act.className = "pr-act";
    if (added.has(m.market)) { act.dataset.act = "unwatch"; act.textContent = "해제"; act.title = "감시 목록에서 뺍니다"; }
    else { act.dataset.act = "pane"; act.textContent = "차트"; act.title = "차트 창으로 엽니다"; }
    li.append(name, cell(fmtPrice(m.price), "num " + signClass(m.change)), cell(fmtPct(m.change), "num " + signClass(m.change)), cell(fmtValue(m.value_24h), "num"), act);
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
  if (on) { $("pairs-q").value = ""; cursor = 0; draw(); $("pairs-q").focus(); }
}

function choose(market) {
  show(false);
  dispatchEvent(new CustomEvent("argus:open", { detail: market }));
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
    const act = e.target.closest("[data-act]")?.dataset.act;
    if (act === "pane") { panes.show(li.dataset.m); show(false); }
    else if (act === "unwatch") dispatchEvent(new CustomEvent("argus:unwatch", { detail: li.dataset.m }));
    else choose(li.dataset.m);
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
    } else if (e.key === "Enter" && e.target === $("pairs-q") && rows[cursor]) choose(rows[cursor].market);
  };
  addEventListener("click", (e) => { if (!$("pairs").hidden && !$("pairs").contains(e.target)) show(false); });
  addEventListener("argus:markets", (e) => {
    watched = new Set(e.detail.markets); added = new Set(e.detail.added);
    if (!$("pairs").hidden) draw();
  });
  for (const b of document.querySelectorAll("#tabs .tab")) watched.add(b.dataset.m);      // the list arrived before this module loaded
}
