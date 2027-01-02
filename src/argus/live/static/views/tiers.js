// The futures paper books side by side, one row per leverage: five large contracts (EXP-037), thirty contracts (EXP-058), and those thirty entered in three parts with a volatility weight (EXP-061).
// Same signal and same margin in every row of a column, so a row differs from the next only by its leverage. No order is sent.
import { getJson } from "./http.js";

const $ = (id) => document.getElementById(id);
const KEY = "argus.tier.v1";
const BOOKS = [["/paper/futures", "5종목"], ["/paper/futures/tiers", "30종목"], ["/paper/futures/split", "30종목 분할"]];
const IN_HEADER = 2;      // the top bar has room for the first two
let wanted = 1, data = BOOKS.map(() => null), failed = BOOKS.map(() => false);

const cls = (x) => (x > 0 ? "gain" : x < 0 ? "loss" : "");
const round = (x, d) => Math.round(x * 10 ** d) / 10 ** d || 0;      // no "-0", and a shown zero takes no colour
const signed = (x, d) => { const v = round(x, d); return (v > 0 ? "+" : "") + v.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }); };
const cell = (tr, text, c = "num") => { const td = tr.insertCell(); td.textContent = text; td.className = c; return td; };
// What stands in the way of a book's figures: no answer, not started yet, or the ledger's own note.
const state = (d, i) => (failed[i] ? "조회 실패" : !d ? "" : !d.started && d.start ? `${d.start.slice(5)} 09:00 시작` : d.note || "");
// How long a book has run and when it was last valued: the two books began on different days and are valued every ten minutes.
const since = (d) => (d && d.started ? `${d.days}일${d.marked_at ? ", " + new Date(d.marked_at).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "Asia/Seoul" }) + " 기준" : ""}` : "");
// After a restart a book holding positions has no mark price yet; the server then values it at the entry prices, which is not a result.
const unvalued = (d, x) => !!x && d.marked_at == null && x.positions.length > 0;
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
      const pct = x ? round(x.return * 100, 2) : null, wait = unvalued(d, x);
      const r = cell(tr, wait ? "평가 전" : x ? signed(x.return * 100, 2) + "%" : d && d.started ? "미운영" : "--", x && !wait ? "num " + cls(pct) : "muted"), n = cell(tr, x ? x.liquidations + "회" : "--");
      if (x && !wait) r.title = n.title = `자산 ${x.equity.toLocaleString("en-US", { maximumFractionDigits: 0 })} USDT, 보유 ${x.positions.length}, 최대 낙폭 ${(x.max_drawdown * 100).toFixed(1)}%, 수수료 ${x.fees.toFixed(1)}, 펀딩비 ${signed(-x.funding, 1)}`;
    }
    return tr;
  }));
  if (focused) { const again = $("tr-rows").querySelector(`[data-lev="${focused}"].tr-lev`); if (again) again.focus({ preventScroll: true }); }
  data.forEach((d, i) => { const s = $("tr-since-" + i); s.textContent = d && d.started ? d.days + "일" : ""; s.title = since(d); });
  drawHeader(picked);
  $("tr-late").hidden = !notes; $("tr-late").textContent = notes;

  const held = data.flatMap((d, i) => ((book(d, picked) || {}).positions || []).map((p) => ({ ...p, book: BOOKS[i][1] })));
  $("tr-held-ttl").textContent = `${picked}배 보유 ${held.length}`;
  $("tr-held").replaceChildren(...held.map((p) => {
    const tr = document.createElement("tr"), gap = p.mark ? Math.abs(p.liq / p.mark - 1) * 100 : null;
    cell(tr, p.symbol.replace("USDT", ""), "");
    cell(tr, p.book, "l");
    cell(tr, p.side > 0 ? "롱" : "숏", "l " + (p.side > 0 ? "gain" : "loss"));
    cell(tr, p.mark ? signed(p.pnl, 2) : "--", "num " + (p.mark ? cls(round(p.pnl, 2)) : ""));
    cell(tr, gap == null ? "--" : gap.toFixed(1) + "%");
    tr.title = `진입가 ${p.entry.toPrecision(6)}, 강제 청산가 ${p.liq.toPrecision(6)}, 증거금 ${p.margin.toFixed(0)} USDT` + (p.part ? `, 분할 ${p.part}/3, 비중 ${p.weight == null ? "--" : p.weight.toFixed(2)}` : "");
    return tr;
  }));
}

// The chosen tier's result stays in the top bar on every screen, one figure per book.
function drawHeader(lev) {
  const got = data.slice(0, IN_HEADER).map((d) => book(d, lev));
  $("p-fut").hidden = !got.some(Boolean);
  $("p-fut-k").textContent = `선물 전략 ${lev}배`;
  $("p-fut-v").replaceChildren(...got.flatMap((x, i) => {
    if (!x) return [];
    const el = document.createElement("span"), k = document.createElement("small"), pct = round(x.return * 100, 2), wait = unvalued(data[i], x);
    k.textContent = BOOKS[i][1]; el.className = wait ? "muted" : cls(pct); el.title = `${BOOKS[i][1]} 장부, 시작 자산 대비, ${since(data[i])}`;
    el.append(k, wait ? "평가 전" : signed(x.return * 100, 2) + "%");
    return [el];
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
    const box = $("view-tiers"), held = $("tr-held-ttl").closest("table");      // stacked under the tiers on a narrow screen: bring what changed into view
    if (held.getBoundingClientRect().top > box.getBoundingClientRect().bottom - 96) box.scrollTop += held.getBoundingClientRect().top - box.getBoundingClientRect().top;
  });
  $("tab-tiers").addEventListener("click", () => { $("view-tiers").scrollTop = 0; });
  load();
  setInterval(() => { if (!document.hidden) load(); }, 10_000);
}
