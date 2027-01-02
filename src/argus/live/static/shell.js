// Application shell: left navigation, view switching and the market snapshot shared by the views.
// The order and quote screen (app.js) keeps running underneath; the other views poll only while visible.
import * as panes from "./views/panes.js";
import { getJson } from "./views/http.js";
import * as pairs from "./views/pairs.js";
import * as perp from "./views/perp.js";
import * as tiers from "./views/tiers.js";
import * as market from "./views/market.js";
import * as system from "./views/system.js";
import * as review from "./views/review.js";
import * as analysis from "./views/analysis.js";
import * as derivs from "./views/derivs.js";
import * as watch from "./views/watch.js";
import * as depth from "./views/depth.js";

const VIEWS = { trade: null, depth, analysis, watch, market, derivs, review, system };
// Views that share one entry of the left rail. The first is the entry itself; the rest are tabs shown above the view.
const FAMILY = { analysis: [["analysis", "차트"], ["watch", "패턴"]], market: [["market", "시세"], ["depth", "호가 히트맵"]] };
const HOME = Object.fromEntries(Object.entries(FAMILY).flatMap(([home, tabs]) => tabs.map(([v]) => [v, home])));
const KEY = "argus.shell.v1";
let snapshot = { ts: null, error: null, markets: [] };
let current = "trade";
const mounted = new Set();

import * as watchlist from "./views/watchlist.js";
export const markets = () => snapshot.markets;
export const marketsMeta = () => ({ ts: snapshot.ts, error: snapshot.error });
export const signClass = (x) => (x > 0 ? "up" : x < 0 ? "down" : "");      // price direction
export const pnlClass = (x) => (x > 0 ? "gain" : x < 0 ? "loss" : "");       // profit and loss
export const fmtPct = (x) => (x == null ? "--" : (x > 0 ? "+" : "") + (x * 100).toFixed(2) + "%");
export function fmtPrice(px) {
  if (px == null) return "--";
  const d = px >= 100 ? 0 : px >= 1 ? 2 : px >= 0.01 ? 4 : 6;
  return px.toLocaleString("ko-KR", { minimumFractionDigits: d, maximumFractionDigits: d });
}
export function fmtValue(krw) {
  if (krw == null) return "--";
  if (krw >= 1e12) return (krw / 1e12).toFixed(2) + "조";
  if (krw >= 1e8) return Math.round(krw / 1e8).toLocaleString("ko-KR") + "억";
  return Math.round(krw / 1e6).toLocaleString("ko-KR") + "백만";
}

// A fired price alert stays on screen until it is dismissed: it is the one message that must not scroll away.
function toast(a) {
  const host = document.getElementById("toasts"), el = document.createElement("div");
  el.className = "toast";
  const text = document.createElement("span"), close = document.createElement("button");
  text.textContent = `${a.market.slice(4)} ${fmtPrice(a.at)}, 알림가 ${fmtPrice(a.price)} ${a.up ? "이상" : "이하"} 도달`;
  close.type = "button"; close.textContent = "닫기"; close.className = "chip";
  close.onclick = () => el.remove();
  el.append(text, close);
  host.append(el);
}

async function pollMarkets() {
  try {
    snapshot = await getJson("/market/tickers");
    for (const a of watchlist.check(snapshot.markets)) toast(a);
  } catch { /* keep the last snapshot; its age shows in the views */ }
}

function drawSubnav(name) {
  const nav = document.getElementById("subnav"), tabs = FAMILY[HOME[name]];
  nav.hidden = !tabs;
  nav.replaceChildren(...(tabs || []).map(([v, label]) => {
    const b = document.createElement("button");
    b.type = "button"; b.textContent = label; b.setAttribute("aria-current", v === name ? "page" : "false");
    b.onclick = () => go(v);
    return b;
  }));
}

const known = (name) => Object.hasOwn(VIEWS, name);
const labelOf = (name) => (FAMILY[HOME[name]] || []).find(([v]) => v === name)?.[1] || document.querySelector(`.rail [data-go="${name}"]`).textContent.trim();

// Each view has an address (#market), so the browser's Back button and bookmarks work. "how" is push for a move the user made,
// replace for the first view of the page, none when the address is already right.
export function go(name, how = "push") {
  if (name === "multi") { go("trade"); panes.all(); return; }      // the multi-chart screen now lives on the order screen
  if (!known(name)) return;
  if (how !== "none" && location.hash !== "#" + name) history[how + "State"](null, "", "#" + name);
  const prev = VIEWS[current];
  if (prev && current !== name) prev.hide();
  current = name;
  for (const el of document.querySelectorAll(".view")) el.hidden = el.dataset.view !== name;
  for (const a of document.querySelectorAll(".rail [data-go]")) a.setAttribute("aria-current", a.dataset.go === (HOME[name] || name) ? "page" : "false");
  drawSubnav(name);
  document.body.dataset.view = name;
  dispatchEvent(new CustomEvent("argus:view", { detail: labelOf(name) }));
  const v = VIEWS[name];
  if (v) {
    if (!mounted.has(name)) { v.mount(document.querySelector(`.view[data-view="${name}"]`)); mounted.add(name); }
    v.show();
  }
  save();
}

function save() {
  localStorage.setItem(KEY, JSON.stringify({ view: current, narrow: document.body.classList.contains("rail-narrow") }));
}

function init() {
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(KEY)) || {}; } catch { /* first run */ }
  document.body.classList.toggle("rail-narrow", !!saved.narrow);
  for (const a of document.querySelectorAll(".rail [data-go]")) {
    a.onclick = () => go(a.dataset.go);
    a.title = a.textContent.trim();      // the name still shows on hover when the rail is narrowed to icons
  }
  const toggle = document.getElementById("rail-toggle");
  toggle.onclick = () => {
    const narrow = document.body.classList.toggle("rail-narrow");
    toggle.setAttribute("aria-expanded", !narrow);
    save();
    window.dispatchEvent(new Event("resize"));
  };
  toggle.setAttribute("aria-expanded", !saved.narrow);
  addEventListener("argus:go", (e) => go(e.detail));      // typed in the command line (app.js)
  addEventListener("popstate", () => { const v = location.hash.slice(1); if (known(v) && v !== current) go(v, "none"); });
  const first = [location.hash.slice(1), saved.view].find((v) => v && known(v)) || "trade";
  pollMarkets().then(() => { go(first, "replace"); panes.init(); pairs.init(); perp.init(); tiers.init(); });
  setInterval(pollMarkets, 5000);
}
init();
