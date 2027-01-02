// Order form and positions of the paper account for perpetual contracts: side, leverage, isolated margin, liquidation price.
// Nothing here reaches an exchange account. The terminal fills a typed order against the public order book.
import { getJson } from "./http.js";
import { contracts, contractFor } from "./contracts.js";

const $ = (id) => document.getElementById(id);
const KEY = "argus.perp.v2";
const state = { on: true, side: "long", lev: 1, want: 1, symbol: null, quote: null, acct: null, sentAt: 0 };

const usd = (x, d = 2) => (x == null ? "--" : x.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }));
const signed = (x) => (x == null ? "--" : (x > 0 ? "+" : "") + usd(x));
const px = (x) => (x == null ? "--" : x >= 100000 ? usd(x, 0) : x.toLocaleString("en-US", { maximumSignificantDigits: 6 }));
const qty = (x) => (x == null ? "--" : x.toLocaleString("en-US", { maximumSignificantDigits: 8 }));
const pnl = (x) => (x > 0 ? "gain" : x < 0 ? "loss" : "");
const num = (v) => Number(String(v).replace(/,/g, "")) || 0;
const save = () => { try { localStorage.setItem(KEY, JSON.stringify({ on: state.on, side: state.side, lev: state.want })); } catch { /* private mode */ } };

// The contract of the market shown on the order screen: KRW-BTC is traded there as BTCUSDT, KRW-PEPE as 1000PEPEUSDT.
let listed = [];
function selected() {
  const tab = document.querySelector('#tabs [aria-selected="true"]');
  return tab && tab.dataset.m ? contractFor(tab.dataset.m, listed) || tab.dataset.m.replace(/^KRW-/, "") + "USDT" : null;
}

function say(text, kind) { const m = $("pp-msg"); m.textContent = text; m.className = "tk-msg" + (kind ? " " + kind : ""); }

// What the order would be if it were filled at the best price. The terminal walks the book, so a large order fills worse.
const GROUPS = { BTC: "BTC", ETH: "ETH", large: "대형 종목", mid: "중형 종목", small: "소형 종목" };

const typed = (id) => { const v = $(id).value.trim(); return v ? num(v) : null; };      // an empty level is none
const CLOSES = [["0.5", "절반", "절반 종료"], ["1", "종료", "전량 종료"]];

// The same checks the terminal makes: both levels on their own side of the market, the stop before the liquidation price.
// Says which field is wrong and why, or nothing.
function wrongLevel(sign, q, liq, held) {
  const stop = typed("pp-stop") ?? (held ? held.stop : null), target = typed("pp-target") ?? (held ? held.target : null);      // a level left empty stays as it is
  const low = Math.min(q.bid, q.mark ?? q.bid), high = Math.max(q.ask, q.mark ?? q.ask);      // the levels are watched on the mark price
  if (stop != null && sign * (stop - (sign > 0 ? low : high)) >= 0) return { at: "stop", why: `손절가는 현재가보다 ${sign > 0 ? "낮아야" : "높아야"} 함` };
  if (stop != null && sign * (stop - liq) <= 0) return { at: "stop", why: "손절가가 강제 청산가보다 멂" };
  if (target != null && sign * (target - (sign > 0 ? high : low)) <= 0) return { at: "target", why: `목표가는 현재가보다 ${sign > 0 ? "높아야" : "낮아야"} 함` };
  return null;
}

function estimate() {
  const q = state.quote, margin = num($("pp-margin").value), free = state.acct ? state.acct.available : null;
  if (state.acct && state.acct.halted) return { why: "비상 정지 중" };
  if (!q || !q.listed) return { why: q ? "바이비트 무기한 계약 없음" : "" };
  const price = state.side === "long" ? q.ask : q.bid, sign = state.side === "long" ? 1 : -1;
  if (!price) return { why: "호가 없음" };
  const steps = q.step > 0 ? Math.floor((margin * state.lev) / price / q.step + 1e-9) : 0;
  const size = q.step > 0 ? steps * q.step : (margin * state.lev) / price;
  const out = { price, size, value: size * price, fee: size * price * q.fee, liq: price * (1 - sign * (1 / state.lev - q.mmr)) };
  const held = ((state.acct && state.acct.positions) || []).find((p) => p.symbol === state.symbol);
  if (held && held.side === state.side && held.leverage === state.lev) {      // an addition: the liquidation price of the whole position, as it will be
    const all = held.qty + size, entry = (held.qty * held.entry + out.value) / all;
    out.liq = entry - sign * ((held.margin + out.value / state.lev) / all - q.mmr * entry);
    out.held = held;
  }
  const wrong = size ? wrongLevel(sign, q, out.liq, out.held) : null;
  if (wrong) out.wrong = wrong.at;
  if (state.lev > q.max_leverage) out.why = `레버리지 한도 ${q.max_leverage}배`;
  else if (held && held.side !== state.side) out.why = `${held.side === "long" ? "롱" : "숏"} 보유 중, 먼저 종료`;
  else if (held && held.leverage !== state.lev) out.why = `${held.leverage}배로 보유 중, 같은 배율만 추가`;
  else if (!margin) { out.why = ""; out.hint = "증거금 입력"; }
  else if (size < q.min_qty || out.value < q.min_notional) out.why = "최소 주문 수량 미만";
  else if (wrong) out.why = wrong.why;
  else if (free != null && margin * (1 + state.lev * q.fee) > free + 1e-9) out.why = "가용 증거금 부족";
  else out.ok = true;
  return out;
}

// An order takes two presses, the second within four seconds and for the same order. Enter in a field counts as a press.
const press = { key: "", at: 0, timer: 0 };
const orderKey = () => [state.symbol, state.side, state.lev, ...["pp-margin", "pp-stop", "pp-target"].map((id) => $(id).value.trim())].join("|");
function disarm() { clearTimeout(press.timer); press.key = ""; }

function drawForm() {
  // An open position fixes the leverage of anything added to it. The trader's own choice comes back with the next contract.
  const open = ((state.acct && state.acct.positions) || []).find((p) => p.symbol === state.symbol);
  state.lev = open ? open.leverage : state.want;
  const q = state.quote, levs = ((state.acct && state.acct.leverages) || [1, 3, 5, 10, 20]).filter((l) => !q || !q.listed || l <= q.max_leverage);
  if (open && !levs.includes(open.leverage)) levs.push(open.leverage);
  levs.sort((a, b) => a - b);
  if (levs.length && !levs.includes(state.lev)) state.lev = levs.filter((l) => l <= state.lev).pop() || levs[0];
  const e = estimate(), long = state.side === "long";
  $("pp-long").setAttribute("aria-pressed", String(long));
  $("pp-short").setAttribute("aria-pressed", String(!long));
  $("pp-symbol").textContent = state.symbol || "--";
  $("pp-avail").textContent = state.acct && state.acct.enabled ? `가용 ${usd(state.acct.available)} USDT` : "";
  if ($("pp-levs").dataset.set !== levs.join()) {
    $("pp-levs").dataset.set = levs.join();
    $("pp-levs").replaceChildren(...levs.map((l) => {
      const b = document.createElement("button");
      b.type = "button"; b.className = "chip"; b.dataset.l = l; b.textContent = l + "배";
      return b;
    }));
  }
  for (const b of $("pp-levs").children) {
    b.setAttribute("aria-pressed", String(Number(b.dataset.l) === state.lev));
    b.disabled = !!open && Number(b.dataset.l) !== open.leverage;
    b.title = b.disabled ? `${open.leverage}배로 보유 중` : "";
  }
  $("pp-lev-note").textContent = q && q.listed ? `격리 증거금, 한도 ${q.max_leverage}배` : "격리 증거금";
  $("pp-px").textContent = e.price ? px(e.price) + " USDT" : "--";
  $("pp-size").textContent = e.size ? `${qty(e.size)} (${usd(e.value)} USDT)` : "--";
  $("pp-liq").textContent = e.liq > 0 ? `${px(e.liq)} USDT (${(Math.abs(e.liq / e.price - 1) * 100).toFixed(1)}%)` : "--";
  $("pp-fee").textContent = e.size ? `${usd(e.fee)} USDT` : q && q.listed ? `${(q.fee * 100).toFixed(3)}%` : "--";
  for (const k of ["stop", "target"]) {      // what each level would bring, both fees taken off
    $("pp-" + k).placeholder = e.held && e.held[k] != null ? px(e.held[k]) : "없음";
    const at = typed("pp-" + k), dd = $(`pp-${k}-pnl`), v = at && e.size ? (long ? 1 : -1) * (at - e.price) * e.size - (e.value + at * e.size) * q.fee : null;
    const bad = e.wrong === k;
    if (bad) $("pp-" + k).setAttribute("aria-invalid", "true"); else $("pp-" + k).removeAttribute("aria-invalid");
    $(`pp-${k}-row`).hidden = v == null;
    if (v != null) { dd.textContent = bad ? "--" : `${signed(v)} USDT`; dd.className = "num " + (bad ? "" : pnl(v)); }      // a refused level has no result
  }
  const past = q && q.listed && q.past, rates = past && past[state.side] && past[state.side][String(state.lev)];
  $("pp-past").hidden = !rates;
  if (rates) {
    $("pp-past-note").textContent = `${GROUPS[past.group] || past.group} ${past.from}~${past.to}`;
    for (const h of ["1", "7", "30"]) $("pp-past-" + h).textContent = rates[h] == null ? "--" : (rates[h] * 100).toFixed(1) + "%";
  }
  const b = $("pp-send");
  b.classList.toggle("short", !long);
  b.disabled = !e.ok || !(state.acct && state.acct.enabled);
  if (press.key && (b.disabled || press.key !== orderKey())) disarm();      // the order changed, so the first press no longer stands for it
  b.classList.toggle("sure", !!press.key);
  b.textContent = press.key ? `확인: ${state.lev}배 ${long ? "롱" : "숏"}` : long ? "모의 롱" : "모의 숏";
  tell(e);
  if (press.key) return say("한 번 더 누르면 주문");
  if (Date.now() - state.sentAt > 8000) say(e.ok ? "" : e.why || e.hint || "", e.why ? "err" : "");      // the result of the last order stays for eight seconds, or until the next input
}

// The chart, the book and the trades follow this ticket: its contract, the position in it and the liquidation price being estimated.
function tell(e = estimate()) {
  const p = state.acct && state.acct.enabled ? state.acct.positions.find((x) => x.symbol === state.symbol) : null;
  const shown = num($("pp-margin").value) > 0 && e.size && e.liq > 0;
  dispatchEvent(new CustomEvent("argus:ticket", { detail: { on: state.on && !(state.acct && !state.acct.enabled), position: p || null, estimate: shown ? { liq: e.liq, stop: typed("pp-stop"), target: typed("pp-target") } : null } }));
}

function drawAccount() {
  const a = state.acct;
  if (!a || !a.enabled) {
    $("tab-perp").hidden = true; $("hold-perp").replaceChildren();
    if (a) { $("tk-perp").hidden = true; if (state.on) show(false, false); }      // a real-order session has no futures paper account: the spot form stays
    return;
  }
  // Futures holdings join the strip under the chart, after the spot ones.
  $("hold-perp").replaceChildren(...a.positions.map((p) => {
    const e = document.createElement("button"), name = document.createElement("b"), v = document.createElement("span");
    e.type = "button"; e.className = "hold-i"; e.title = "수동 선물 표 열기"; e.onclick = () => $("tab-perp").click();
    name.textContent = `${p.symbol} ${p.side === "long" ? "롱" : "숏"} ${p.leverage}배`;
    v.className = "num " + pnl(p.pnl); v.textContent = `${signed(p.pnl)} USDT`;
    e.append(name, v);
    return e;
  }));
  $("perp-n").textContent = a.positions.length || "";
  $("pp-equity").textContent = usd(a.equity);
  $("pp-free").textContent = usd(a.available);
  $("pp-used").textContent = usd(a.margin);
  // Realized is shown after fees, as an exchange shows it: equity less the seed is this, the open result and the funding.
  for (const [id, v] of [["pp-open", a.open_pnl], ["pp-real", a.realized - a.fees], ["pp-fund", a.funding]]) { $(id).textContent = signed(v); $(id).className = "num " + pnl(v); }
  $("pp-real").title = `가격 손익 ${signed(a.realized)}, 수수료 -${usd(a.fees)}`;
  // How the last order ended, wherever it was typed: the form, or the command line.
  const last = $("pp-last");
  last.hidden = !a.last;
  if (a.last) {
    const d = new Date(a.last.ts), two = (n) => String(n).padStart(2, "0");
    last.textContent = `${two(d.getHours())}:${two(d.getMinutes())}:${two(d.getSeconds())} ${a.last.ok ? "" : "거절: "}${a.last.text}`;
    last.className = "pp-last" + (a.last.ok ? "" : " err");
  }
  $("pp-all").hidden = a.positions.length < 2;
  $("pp-empty").hidden = a.positions.length > 0;
  $("pp-empty").textContent = a.note || "보유 포지션 없음";
  document.querySelector(".pp-table").hidden = !a.positions.length;
  const sure = $("pp-rows").querySelector(".pp-close.sure"), keep = sure && sure.dataset.s + sure.dataset.share, at = document.activeElement, focus = at && at.matches(".pp-close, .pp-set") ? at.dataset.s + at.dataset.share : "";
  $("pp-rows").replaceChildren(...a.positions.map((p) => {
    const tr = document.createElement("tr"), cell = (text, cls) => { const td = document.createElement("td"); td.textContent = text; td.className = "num" + (cls ? " " + cls : ""); tr.append(td); return td; };
    const first = cell(p.symbol), side = document.createElement("span");
    first.className = "";
    side.className = "pp-side " + (p.side === "long" ? "up" : "down"); side.textContent = `${p.side === "long" ? "롱" : "숏"} ${p.leverage}배`;
    first.append(side);
    const under = (text, cls) => { const s = document.createElement("span"); s.className = "pp-under" + (cls ? " " + cls : ""); s.textContent = text; return s; };
    cell(qty(p.qty)); cell(px(p.entry)).append(under(`마크 ${px(p.mark)}`, "pp-mk")); cell(px(p.mark));
    cell(px(p.liquidation)).append(under(p.distance == null ? "" : `거리 ${(p.distance * 100).toFixed(1)}%`));
    cell(usd(p.margin));
    const roe = document.createElement("span");
    roe.className = "pp-roe"; roe.textContent = `(${p.roe == null ? "--" : (p.roe > 0 ? "+" : "") + (p.roe * 100).toFixed(1) + "%"})`;
    cell(signed(p.pnl), pnl(p.pnl)).append(roe);
    cell(signed(p.funding), pnl(p.funding));
    const lv = document.createElement("button");
    lv.type = "button"; lv.className = "pp-set"; lv.dataset.s = p.symbol;
    if (p.stop == null && p.target == null) lv.textContent = "설정";
    else lv.append(...[["stop", "손절"], ["target", "목표"]].map(([k, name]) => { const s = document.createElement("span"); s.textContent = `${name} ${p[k] == null ? "--" : px(p[k])}`; return s; }));
    lv.setAttribute("aria-label", `${p.symbol} 손절가와 목표가 변경`);
    cell("").append(lv);
    const td = document.createElement("td");
    for (const [share, text, spoken] of CLOSES) {
      const b = document.createElement("button");
      b.type = "button"; b.className = "pp-close"; b.dataset.s = p.symbol; b.dataset.share = share; b.dataset.text = b.textContent = text;
      b.setAttribute("aria-label", `${p.symbol} 포지션 ${spoken}`);
      if (keep === p.symbol + share) { b.classList.add("sure"); b.textContent = "확인"; }
      td.append(b);
    }
    tr.append(td);
    tr.title = `수량 ${qty(p.qty)}, 마크 가격 ${px(p.mark)}, 증거금 ${usd(p.margin)} USDT, 펀딩비 ${signed(p.funding)} USDT`;      // the two columns a narrow panel leaves out
    return tr;
  }));
  if (focus) { const again = [...$("pp-rows").querySelectorAll(".pp-close, .pp-set")].find((b) => b.dataset.s + b.dataset.share === focus); if (again) again.focus(); }
  if (a.last && a.last.ts >= state.sentAt - 2000 && state.sentAt && Date.now() - state.sentAt < 8000) say(a.last.text, a.last.ok ? "done" : "err");
}

async function loadAccount() {
  try { state.acct = await getJson("/paper/perp"); } catch { return; }
  drawAccount(); drawForm();
}
async function loadQuote() {
  const s = selected();
  if (s !== state.symbol) {
    $("pp-stop").value = $("pp-target").value = "";      // prices of another contract
    state.symbol = s; state.quote = null; drawForm();
  }
  if (!s || !state.on) return;
  try { const q = await getJson("/paper/perp/quote", { symbol: s }); if (q.symbol === state.symbol) state.quote = q; }
  catch { if (s === state.symbol) state.quote = null; }
  drawForm();
}

function send(msg) {
  const detail = { msg, sent: false };
  dispatchEvent(new CustomEvent("argus:send", { detail }));
  state.sentAt = Date.now();
  if (!detail.sent) { say("터미널과 연결이 끊겨 주문을 보내지 못했습니다.", "err"); return false; }
  say("주문을 보냈습니다.", "done");
  setTimeout(loadAccount, 700); setTimeout(loadAccount, 2000);
  return true;
}

function show(on, keep = true) {
  state.on = on;
  $("tk-spot").setAttribute("aria-pressed", String(!on));
  $("tk-perp").setAttribute("aria-pressed", String(on));
  $("view-order").hidden = on;
  $("pp-form").hidden = !on;
  $("acct-fee").hidden = on;      // the spot fee; the perpetual's rate is in the form
  if (keep) save();
  if (on) { loadQuote(); loadAccount(); } else tell();
}

export function init() {
  try { const s = JSON.parse(localStorage.getItem(KEY)); if (s) Object.assign(state, { on: !!s.on, side: s.side === "short" ? "short" : "long", lev: Number(s.lev) || 1, want: Number(s.lev) || 1 }); } catch { /* first run */ }
  $("tk-spot").onclick = () => show(false);
  $("tk-perp").onclick = () => show(true);
  $("pp-long").onclick = () => { state.side = "long"; save(); drawForm(); };
  $("pp-short").onclick = () => { state.side = "short"; save(); drawForm(); };
  $("pp-levs").addEventListener("click", (e) => { const l = e.target.dataset && e.target.dataset.l; if (l) { state.want = Number(l); save(); drawForm(); } });
  $("pp-margin").addEventListener("input", (e) => { e.target.value = e.target.value.replace(/[^0-9.]/g, "").replace(/(\..*)\./g, "$1"); state.sentAt = 0; drawForm(); });
  $("pp-fracs").addEventListener("click", (e) => {
    const f = e.target.dataset && e.target.dataset.f, q = state.quote;
    if (!f || !state.acct || !state.acct.enabled) return;
    const most = state.acct.available / (1 + state.lev * (q && q.listed ? q.fee : 0.0011));      // the fee comes out of the same balance
    $("pp-margin").value = (Math.floor(most * Number(f) * 100) / 100).toFixed(2);
    state.sentAt = 0; drawForm();
  });
  $("pp-form").addEventListener("keydown", (e) => { if (e.key === "Enter" && e.repeat) e.preventDefault(); });      // a held key is one press too
  $("pp-form").addEventListener("submit", (e) => {
    e.preventDefault();
    if ($("pp-send").disabled || !state.symbol) return;
    if (press.key !== orderKey()) {
      disarm(); press.key = orderKey(); press.at = Date.now(); state.sentAt = 0;
      press.timer = setTimeout(() => { disarm(); drawForm(); }, 4000);
      return drawForm();
    }
    if (Date.now() - press.at < 400) return;      // a double click is one press
    disarm();
    if (!send({ cmd: "perp_order", symbol: state.symbol, side: state.side, margin: num($("pp-margin").value), leverage: state.lev, stop: typed("pp-stop"), target: typed("pp-target") })) return;      // not sent: what was typed stays
    for (const id of ["pp-margin", "pp-stop", "pp-target"]) $(id).value = "";
    $("tab-perp").click();      // where the position and its close buttons are
    drawForm();
  });
  for (const id of ["pp-stop", "pp-target", "pp-edit-stop", "pp-edit-target"]) $(id).addEventListener("input", (e) => { e.target.value = e.target.value.replace(/[^0-9.]/g, "").replace(/(\..*)\./g, "$1"); state.sentAt = 0; drawForm(); });
  // The levels of an open position: the cell opens a line above the table, which the refresh of the rows leaves alone.
  const editor = $("pp-edit"), shut = () => { editor.hidden = true; const b = $("pp-rows").querySelector(`.pp-set[data-s="${editor.dataset.s}"]`); if (b) b.focus(); };
  $("pp-rows").addEventListener("click", (e) => {
    const b = e.target.closest(".pp-set"), p = b && state.acct.positions.find((x) => x.symbol === b.dataset.s);
    if (!p) return;
    editor.dataset.s = p.symbol; $("pp-edit-symbol").textContent = p.symbol;
    $("pp-edit-stop").value = p.stop ?? ""; $("pp-edit-target").value = p.target ?? "";
    editor.hidden = false; $("pp-edit-stop").focus();
  });
  editor.addEventListener("submit", (e) => { e.preventDefault(); if (send({ cmd: "perp_levels", symbol: editor.dataset.s, stop: typed("pp-edit-stop"), target: typed("pp-edit-target") })) shut(); });
  editor.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); shut(); } });
  $("pp-edit-x").onclick = shut;
  // Closing takes two presses of the same button, the second within three seconds.
  $("pp-rows").addEventListener("click", (e) => {
    const b = e.target.closest(".pp-close");
    if (!b) return;
    if (!b.classList.contains("sure")) {
      for (const o of $("pp-rows").querySelectorAll(".pp-close.sure")) { o.classList.remove("sure"); o.textContent = o.dataset.text; }      // one at a time
      b.classList.add("sure"); b.textContent = "확인";
      const me = b.dataset.s + b.dataset.share;
      setTimeout(() => { const now = $("pp-rows").querySelector(".pp-close.sure"); if (now && now.dataset.s + now.dataset.share === me) { now.classList.remove("sure"); now.textContent = now.dataset.text; } }, 3000);
      return;
    }
    b.classList.remove("sure"); b.textContent = b.dataset.text;
    send({ cmd: "perp_close", symbol: b.dataset.s, share: Number(b.dataset.share) });
  });
  const all = $("pp-all");
  let armed = 0;
  const rest = () => { clearTimeout(armed); armed = 0; all.classList.remove("sure"); all.textContent = "전체 종료"; };
  all.onclick = () => {
    if (!armed) { all.classList.add("sure"); all.textContent = "확인"; armed = setTimeout(rest, 3000); return; }
    rest();
    for (const p of state.acct.positions) if (!send({ cmd: "perp_close", symbol: p.symbol, share: 1 })) return;
  };
  // The book beside the form is read every second, the quote every three: the fill price follows the book.
  addEventListener("argus:board", (e) => {
    const d = e.detail;
    if (!state.quote || !state.quote.listed || d.symbol !== state.quote.symbol) return;
    Object.assign(state.quote, { bid: d.bid, ask: d.ask, mark: d.mark ?? state.quote.mark });
    drawForm();
  });
  contracts().then((c) => { listed = c; loadQuote(); }, () => {});
  addEventListener("argus:selected", () => setTimeout(loadQuote, 0));
  show(state.on);
  loadAccount();
  setInterval(() => { if (document.body.dataset.view === "trade" && !document.hidden) loadAccount(); }, 5000);
  setInterval(() => { if (document.body.dataset.view === "trade" && !document.hidden) loadQuote(); }, 3000);
}
