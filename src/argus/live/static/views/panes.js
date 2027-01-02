// Extra chart panes on the order screen. The main chart stays the live one-minute chart with the position
// lines; each pane added beside or below it is an independent chart with its own market and timeframe.
import { pane } from "./multichart.js";

const KEY = "argus.panes.v1";
const MAX = 8;
let state = { dir: "row", panes: [], wide: false };
let cells = [], started = false;
const $ = (id) => document.getElementById(id);
const save = () => localStorage.setItem(KEY, JSON.stringify(state));
const monitored = () => [...document.querySelectorAll("#tabs .tab")].map((b) => b.dataset.m);
const selected = () => (document.querySelector('#tabs .tab[aria-selected="true"]') || {}).dataset?.m;

function layout() {
  const n = cells.length, box = $("ch-extra"), split = $("ch-split");
  split.dataset.dir = state.dir;
  split.dataset.n = n;
  const cols = state.dir === "row" ? (n <= 2 ? 1 : n <= 6 ? 2 : 3) : (n <= 4 ? n : Math.ceil(n / 2));
  const grid = document.querySelector('.grid[data-view="trade"]'), was = grid.classList.contains("wide");
  grid.classList.toggle("wide", state.wide);
  $("ch-wide").setAttribute("aria-pressed", String(state.wide));
  $("ch-wide").setAttribute("aria-label", state.wide ? "차트 넓게 보기 끄기" : "차트 넓게 보기");
  if (was !== state.wide) dispatchEvent(new Event("resize"));      // the charts measure their boxes again
  const four = state.dir === "row" && n === 3;      // with the main chart that makes four: two by two, all the same size
  split.classList.toggle("four", four);
  box.style.gridTemplateColumns = `repeat(${cols || 1}, minmax(0, 1fr))`;
  cells.forEach((c, i) => { c.el.style.gridColumn = i === n - 1 && !four ? `span ${cols - (n - 1) % cols}` : ""; });      // the last pane takes what is left of its row
  $("ch-clear").hidden = n === 0;
}

function close(cell) {
  const i = cells.indexOf(cell);
  if (i < 0) return;
  cells.splice(i, 1);
  state.panes.splice(i, 1);
  cell.el.remove();
  cell.close();
  if (!cells.length) state.wide = false;      // the last extra pane is gone: back to the order book and the ticket, as "clear" does
  save(); layout();
}

function add(cfg) {
  if (cells.length >= MAX) return;
  const cell = pane(cfg, save, close);
  cells.push(cell);
  $("ch-extra").append(cell.el);
  cell.fillMarkets(); cell.quote(); cell.reload(true);
}

function open(dir, markets) {
  state.dir = dir;
  for (const market of markets) {
    if (state.panes.length >= MAX) break;
    const cfg = { market, unit: "15", ma: true };
    state.panes.push(cfg);
    add(cfg);
  }
  save(); layout();
}

// A market not yet shown: the first monitored one that is neither the main chart's nor in a pane.
function next() {
  const used = new Set([selected(), ...state.panes.map((p) => p.market)]);
  return monitored().find((m) => !used.has(m)) || selected() || "KRW-BTC";
}

// One more pane for this market, in the direction last used, unless it is already on screen.
export function show(market) {
  if (!state.panes.some((x) => x.market === market)) open(state.dir, [market]);
}

// Every monitored market that is not on screen yet, in the direction last used.
export function all() {
  const used = new Set([selected(), ...state.panes.map((p) => p.market)]);
  const rest = monitored().filter((m) => !used.has(m));
  if (state.panes.length + rest.length >= 3) state.wide = true;      // that many charts do not fit between the book and the ticket
  open(state.dir, rest);
}

function tick() {
  if (document.body.dataset.view !== "trade") return;
  cells.forEach((c) => { c.fillMarkets(); c.quote(); c.reload(false); });
}

// Arrow keys walk the items of an open menu; opening it with the down arrow puts the focus on the first one.
function menuKeys(menu, btn, show) {
  const items = () => [...menu.querySelectorAll("button:not(:disabled)")].filter((b) => b.getClientRects().length);      // shown ones only
  btn.addEventListener("keydown", (e) => { if (e.key === "ArrowDown") { e.preventDefault(); show(true); items()[0]?.focus(); } });
  menu.addEventListener("keydown", (e) => {
    const list = items(), i = list.indexOf(document.activeElement);
    const to = e.key === "ArrowDown" ? i + 1 : e.key === "ArrowUp" ? i - 1 : e.key === "Home" ? 0 : e.key === "End" ? list.length - 1 : null;
    if (to == null || !list.length) return;
    e.preventDefault(); list[(to + list.length) % list.length].focus();
  });
}

export function init() {
  if (started) return;
  started = true;
  try { const s = JSON.parse(localStorage.getItem(KEY)); if (s && Array.isArray(s.panes)) state = { dir: s.dir === "col" ? "col" : "row", panes: s.panes.slice(0, MAX), wide: !!s.wide }; } catch { /* first run */ }
  const menu = $("ch-menu"), btn = $("ch-add");
  const show = (on) => { menu.hidden = !on; btn.setAttribute("aria-expanded", String(on)); if (on) { menu.style.right = "auto"; menu.style.left = Math.min(btn.offsetLeft, menu.parentElement.clientWidth - menu.offsetWidth) + "px"; } };      // opens under its own button
  btn.onclick = (e) => { e.stopPropagation(); show(menu.hidden); };
  addEventListener("click", (e) => { if (!menu.hidden && !menu.contains(e.target)) show(false); });
  addEventListener("keydown", (e) => { if (e.key === "Escape" && !menu.hidden) { show(false); btn.focus(); } });
  menuKeys(menu, btn, show);
  menu.onclick = (e) => {
    const act = e.target.closest("[data-act]")?.dataset.act;
    if (!act) return;
    if (act === "right") open("row", [next()]);
    else if (act === "below") open("col", [next()]);
    else if (act === "all") all();
    else if (act === "clear") { state.wide = false; [...cells].forEach(close); save(); layout(); }
    show(false);
  };
  $("ch-wide").onclick = () => { state.wide = !state.wide; save(); layout(); };
  for (const cfg of state.panes) add(cfg);
  layout();
  setInterval(tick, 5000);
}
