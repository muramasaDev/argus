// A chart pane with its own market and timeframe. The order screen places these beside or below its main chart.
import { UNITS, INK, makeChart, getCandles } from "./chartkit.js";
import { markets, fmtPrice, fmtPct, signClass } from "../shell.js";
import * as drawing from "./drawing.js";
import { API } from "./http.js";
import { contracts, contractFor } from "./contracts.js";

// With the futures ticket open the panes show the same kind of market as the main chart: the Bybit USDT perpetual.
// A coin without a contract there keeps its won chart.
let perp = false, listed = [];
const cells = new Set();
addEventListener("argus:ticket", (e) => {
  if (e.detail.on === perp) return;
  perp = e.detail.on;
  for (const c of cells) { c.quote(); c.reload(true); }
});

contracts().then((c) => { listed = c; for (const x of cells) x.reload(true); }, () => {});

const MA = [[20, INK.level], [60, INK.muted]];

// One chart with its own market, timeframe, averages and drawing tools. `cfg` is a plain object the caller stores;
// `save` is called whenever the pane changes it. With `onClose` the pane shows a close button.
export function pane(cfg, save, onClose) {
  const el = document.createElement("section");
  el.className = "panel mc-cell";
  el.innerHTML = `
    <header class="mc-head">
      <img class="coin mc-logo" alt="" width="20" height="20"><select class="mc-market" aria-label="종목"></select>
      <span class="num mc-px">--</span><span class="num mc-chg">--</span><span class="tag warn mc-young" hidden></span>
      <div class="sgroup mc-units" role="group" aria-label="봉 주기"></div>
      <button class="chip mc-ma" aria-pressed="${cfg.ma}" title="종가 이동평균 20, 60">이평</button>
      <div class="sgroup mc-tools" role="group" aria-label="작도">
        <button data-tool="level" aria-pressed="false" title="수평선: 차트에서 가격을 한 번 누릅니다">수평선</button>
        <button data-tool="trend" aria-pressed="false" title="추세선: 두 지점을 차례로 누릅니다">추세선</button>
        <button data-tool="fib" aria-pressed="false" title="피보나치 되돌림: 시작점과 끝점을 차례로 누릅니다">피보나치</button>
        <button data-clear title="이 종목·주기의 작도를 모두 지웁니다. 두 번 눌러야 지워집니다">모두 지우기</button>
      </div>
      <button class="mc-close" hidden aria-label="이 차트 창 닫기" title="창 닫기"><svg class="ico" viewBox="0 0 16 16" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8"/></svg></button>
    </header>
    <div class="mc-chart"></div>
    <p class="mc-msg" hidden></p>
    <p class="mc-hint" hidden></p>`;
  const sel = el.querySelector(".mc-market");
  const units = el.querySelector(".mc-units");
  if (onClose) { const x = el.querySelector(".mc-close"); x.hidden = false; x.onclick = () => onClose(cell); }
  for (const [u, label] of UNITS) {
    const b = document.createElement("button");
    b.textContent = label; b.dataset.u = u; b.setAttribute("aria-pressed", u === cfg.unit);
    b.onclick = () => { cfg.unit = u; save(); units.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", x === b)); cell.reload(true); };
    units.append(b);
  }
  const kit = makeChart(el.querySelector(".mc-chart"));
  const hint = () => el.querySelector(".mc-hint");
  const draw = drawing.attach(kit, ({ tool, step }) => {
    el.querySelectorAll(".mc-tools [data-tool]").forEach((b) => b.setAttribute("aria-pressed", b.dataset.tool === tool));
    hint().hidden = !tool;
    hint().textContent = !tool ? "" : tool === "level" ? "가격을 누르세요" : step === 2 ? "끝점을 누르세요" : "시작점을 누르세요";
  });
  el.querySelectorAll(".mc-tools [data-tool]").forEach((b) => (b.onclick = () => draw.start(b.dataset.tool)));
  drawing.eraser(el.querySelector(".mc-tools [data-clear]"), draw);
  const applyMa = () => MA.forEach(([n, color]) => (cfg.ma ? kit.setOverlay("ma" + n, kit.maOverlay(n), color) : kit.removeOverlay("ma" + n)));
  applyMa();
  el.querySelector(".mc-ma").onclick = (e) => { cfg.ma = !cfg.ma; e.currentTarget.setAttribute("aria-pressed", cfg.ma); save(); applyMa(); };
  const mark = el.querySelector(".mc-logo");
  mark.onerror = () => mark.classList.add("none");
  const setLogo = () => { mark.classList.remove("none"); mark.src = `${API}/market/logo?symbol=${cfg.market.slice(4)}`; };
  setLogo();
  sel.onchange = () => { cfg.market = sel.value; unlisted = false; save(); setLogo(); cell.reload(true); };
  const msg = el.querySelector(".mc-msg");
  let req = 0, inflight = 0, loaded = false, alive = true, unlisted = false, bars = [];
  const code = () => (perp && !unlisted ? contractFor(cfg.market, listed) || cfg.market.slice(4) + "USDT" : cfg.market);
  const cell = {
    el, kit, cfg,
    fillMarkets() {
      const list = markets();
      if (!list.length || sel.options.length === list.length) return;
      sel.replaceChildren(...list.map((m) => new Option(`${m.market.slice(4)}  ${m.name}`, m.market)));
      if (!list.some((m) => m.market === cfg.market)) { cfg.market = list[0].market; setLogo(); }
      sel.value = cfg.market;
    },
    quote() {
      const m = markets().find((x) => x.market === cfg.market);
      if (!m) return;
      const young = el.querySelector(".mc-young");       // EXP-018: new listings lagged BTC for at least a month
      young.hidden = m.young_days == null;
      if (m.young_days != null) { young.textContent = `상장 ${m.young_days}일`; young.title = "상장 180일 이내 종목은 과거에 기존 종목보다 약했습니다 (EXP-018, EXP-020)"; }
      const px = el.querySelector(".mc-px"), chg = el.querySelector(".mc-chg");
      if (code() !== cfg.market) {                       // the last bar is the price; the change needs a bar from 24 hours ago
        const last = loaded ? bars[bars.length - 1] : null, day = last && bars.findLast((b) => b.time <= last.time - 86400), c = day ? last.close / day.close - 1 : null;
        px.textContent = !last ? "--" : last.close >= 100 ? last.close.toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 2 }) : fmtPrice(last.close); px.className = "num mc-px " + (c == null ? "" : signClass(c)); px.title = "바이비트 무기한, USDT";
        chg.textContent = c == null ? "" : fmtPct(c); chg.className = "num mc-chg " + (c == null ? "" : signClass(c)); chg.title = "24시간 전 대비";
        return;
      }
      px.title = chg.title = "";
      px.textContent = fmtPrice(m.price); px.className = "num mc-px " + signClass(m.change);
      chg.textContent = fmtPct(m.change); chg.className = "num mc-chg " + signClass(m.change);
    },
    // full: load the whole window again (market or timeframe changed). Otherwise fetch only the newest bars and merge them.
    async reload(full) {
      full = full || !loaded;
      if (!alive || (!full && inflight)) return;
      const seq = full ? ++req : req;
      if (full) { loaded = false; kit.setData([], false); msg.hidden = false; msg.className = "mc-msg"; msg.textContent = "봉 불러오는 중"; }
      inflight++;
      try {
        const asked = code();
        let rows;
        try { rows = await getCandles(asked, cfg.unit, full ? 300 : 3); }
        catch (e) { if (!full || e.status !== 404 || asked === cfg.market || seq !== req) throw e; unlisted = true; rows = await getCandles(cfg.market, cfg.unit, 300); }
        if (!alive || seq !== req) return;                 // the cell was closed or switched to another market meanwhile
        if (full) { kit.setData(rows, true, asked !== cfg.market && !unlisted); draw.use(code(), cfg.unit); loaded = true; bars = rows; }
        else if (rows.length && bars.length && rows[0].time > bars[bars.length - 1].time) return cell.reload(true);      // away for longer than the short refresh covers
        else { kit.merge(rows); const from = rows.length ? rows[0].time : Infinity; bars = [...bars.filter((b) => b.time < from), ...rows]; }
        cell.quote();
        msg.hidden = true;
      } catch (e) {
        if (!alive || seq !== req) return;
        msg.hidden = false; msg.className = "mc-msg warn"; msg.textContent = "봉 조회 실패: " + e.message;
      } finally { inflight--; }
    },
    close() { alive = false; cells.delete(cell); requestAnimationFrame(() => requestAnimationFrame(() => kit.destroy())); },
  };
  cells.add(cell);
  return cell;
}
