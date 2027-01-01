// The futures paper books side by side, one row per leverage: five large contracts (EXP-037) and thirty contracts (EXP-058).
// Same signal and same margin in every row of a column, so a row differs from the next only by its leverage. No order is sent.
import { getJson } from "./http.js";

const $ = (id) => document.getElementById(id);
const KEY = "argus.tier.v1";
const BOOKS = [["/paper/futures", "5종목"], ["/paper/futures/tiers", "30종목"]];
let wanted = 1, data = [null, null], failed = [false, false];

const cls = (x) => (x > 0 ? "gain" : x < 0 ? "loss" : "");
const round = (x, d) => Math.round(x * 10 ** d) / 10 ** d || 0;      // no "-0", and a shown zero takes no colour
const signed = (x, d) => { const v = round(x, d); return (v > 0 ? "+" : "") + v.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }); };
const cell = (tr, text, c = "num") => { const td = tr.insertCell(); td.textContent = text; td.className = c; return td; };
// What stands in the way of a book's figures: no answer, not started yet, or the ledger's own note.
const state = (d, i) => (failed[i] ? "조회 실패" : !d ? "" : !d.started && d.start ? `${d.start.slice(5)} 09:00 시작` : d.note || "");
const book = (d, lev) => (d && d.started ? d.books.find((b) => b.leverage === lev) : null);

function draw() {
  const levs = [...new Set(data.flatMap((d) => (d && d.started ? d.books.map((b) => b.leverage) : [])))].sort((a, b) => a - b);
  const notes = data.map((d, i) => { const t = state(d, i); return t && `${BOOKS[i][1]} ${t}`; }).filter(Boolean).join(", ");
  $("tr-empty").hidden = levs.length > 0;
  $("tr-body").hidden = !levs.length;
  if (!levs.length) { $("tr-empty").textContent = notes || "기록 대기"; return; }
  const picked = levs.includes(wanted) ? wanted : levs[0];      // the choice stays while its book is missing
  const focused = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.lev : null;
  $("tr-rows").replaceChildren(...levs.map((lev) => {
    const tr = document.createElement("tr"), b = document.createElement("button");
    tr.dataset.lev = lev;
    tr.setAttribute("aria-selected", String(lev === picked));
    b.type = "button"; b.className = "tr-lev"; b.dataset.lev = lev; b.textContent = lev + "배"; b.setAttribute("aria-pressed", String(lev === picked));
    tr.insertCell().append(b);
    for (const d of data) {
      const x = book(d, lev);
      const pct = x ? round(x.return * 100, 2) : null;
      const r = cell(tr, x ? signed(x.return * 100, 2) + "%" : "--", "num " + cls(pct)), n = cell(tr, x ? x.liquidations + "회" : "--");
      if (x) r.title = n.title = `자산 ${x.equity.toLocaleString("en-US", { maximumFractionDigits: 0 })} USDT, 보유 ${x.positions.length}, 최대 낙폭 ${(x.max_drawdown * 100).toFixed(1)}%, 수수료 ${x.fees.toFixed(1)}, 펀딩비 ${signed(-x.funding, 1)}`;
    }
    return tr;
  }));
  if (focused) { const again = $("tr-rows").querySelector(`[data-lev="${focused}"].tr-lev`); if (again) again.focus({ preventScroll: true }); }
  $("tr-late").hidden = !notes; $("tr-late").textContent = notes;

  const held = data.flatMap((d, i) => ((book(d, picked) || {}).positions || []).map((p) => ({ ...p, book: BOOKS[i][1] })));
  $("tr-held-ttl").textContent = `${picked}배 보유 ${held.length}`;
  $("tr-held").replaceChildren(...held.map((p) => {
    const tr = document.createElement("tr"), gap = p.mark ? Math.abs(p.liq / p.mark - 1) * 100 : null;
    cell(tr, p.symbol.replace("USDT", ""), "");
    cell(tr, p.book, "l");
    cell(tr, p.side > 0 ? "매수" : "매도", "l " + (p.side > 0 ? "gain" : "loss"));
    cell(tr, signed(p.pnl, 2), "num " + cls(round(p.pnl, 2)));
    cell(tr, gap == null ? "--" : gap.toFixed(1) + "%");
    tr.title = `진입가 ${p.entry.toPrecision(6)}, 청산가 ${p.liq.toPrecision(6)}, 증거금 ${p.margin.toFixed(0)} USDT`;
    return tr;
  }));
}

async function load() {
  data = await Promise.all(BOOKS.map(([path], i) => getJson(path).then((d) => { failed[i] = false; return d; }, () => { failed[i] = true; return data[i]; })));
  draw();
}

export function init() {
  try { wanted = Number(localStorage.getItem(KEY)) || 1; } catch { /* private mode: starts at 1x */ }
  $("tr-rows").addEventListener("click", (e) => {
    const tr = e.target.closest("tr");
    if (!tr) return;
    wanted = Number(tr.dataset.lev);
    try { localStorage.setItem(KEY, String(wanted)); } catch { /* the choice lasts for this page only */ }
    draw();
  });
  load();
  setInterval(() => { if (document.body.dataset.view === "trade" && !document.hidden && !$("view-tiers").hidden) load(); }, 10_000);
}
