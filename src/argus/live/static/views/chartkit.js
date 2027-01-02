import { usdtDigits } from "./contracts.js";
import { getJson } from "./http.js";
// Candle chart factory shared by the multi-chart and analysis views.
// Times from the server are bar-open UTC seconds; the axis is shown in KST like the rest of the terminal.
const LW = window.LightweightCharts;
const KST = 9 * 3600;
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

// Colours for what is drawn on a canvas, where CSS variables do not reach. They are read once from the tokens in
// style.css, so a chart cannot drift from the rest of the screen. Documented in docs/DESIGN_SYSTEM.md.
const rgb = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)).join(",");
export const INK = {
  text: css("--text"), muted: css("--muted"), faint: css("--faint"), level: css("--level"),
  gain: css("--gain"), down: css("--down"), extra: css("--s2"), line: css("--s3"),
  upRgb: rgb(css("--up")), downRgb: rgb(css("--down")), textRgb: rgb(css("--text")),
};
export const tint = (rgb, alpha) => `rgba(${rgb},${alpha})`;
export const UNITS = [["1", "1분"], ["5", "5분"], ["15", "15분"], ["60", "1시간"], ["240", "4시간"], ["D", "일"]];

export function sma(values, n) {
  const out = new Array(values.length).fill(null);
  let sum = 0;
  for (let i = 0; i < values.length; i++) {
    sum += values[i];
    if (i >= n) sum -= values[i - n];
    if (i >= n - 1) out[i] = sum / n;
  }
  return out;
}

export function priceFormat(px) {
  const precision = px >= 100 ? 0 : px >= 1 ? 2 : px >= 0.01 ? 4 : 6;
  const digits = { minimumFractionDigits: precision, maximumFractionDigits: precision };
  // Thousands separators on the axis: 68,737,000 reads at a glance, 68737000 does not.
  return { type: "custom", minMove: 1 / 10 ** precision, formatter: (v) => v.toLocaleString("ko-KR", digits) };
}

// The same for a price in USDT, whose ticks are far finer than a won's.
function usdtFormat(px) {
  const d = usdtDigits(px), digits = { minimumFractionDigits: d, maximumFractionDigits: d };
  return { type: "custom", minMove: 10 ** -d, formatter: (v) => v.toLocaleString("en-US", digits) };
}

export function makeChart(el) {
  const up = css("--up"), down = css("--down"), grid = css("--line-soft");
  const chart = LW.createChart(el, {
    autoSize: true,
    layout: { background: { color: "transparent" }, textColor: css("--muted"), fontFamily: css("--mono"), fontSize: 13 },
    grid: { vertLines: { color: grid }, horzLines: { color: grid } },
    rightPriceScale: { borderColor: css("--line") },
    timeScale: { borderColor: css("--line"), timeVisible: true, secondsVisible: false, rightOffset: 4 },
    crosshair: { mode: LW.CrosshairMode.Normal },
    localization: { locale: "ko-KR" },
  });
  const candles = chart.addCandlestickSeries({ upColor: up, downColor: down, borderUpColor: up, borderDownColor: down, wickUpColor: up, wickDownColor: down });
  const volume = chart.addHistogramSeries({ priceFormat: { type: "volume" }, priceScaleId: "vol", lastValueVisible: false, priceLineVisible: false });
  chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
  const overlays = new Map();   // id -> line series
  let rows = [], usdt = false;

  function setData(next, fit, inUsdt = usdt) {
    rows = next; usdt = inUsdt;
    if (!rows.length) { candles.setData([]); volume.setData([]); return; }
    candles.applyOptions({ priceFormat: (usdt ? usdtFormat : priceFormat)(rows[rows.length - 1].close) });
    candles.setData(rows.map((c) => ({ time: c.time + KST, open: c.open, high: c.high, low: c.low, close: c.close })));
    volume.setData(rows.map((c) => ({ time: c.time + KST, value: c.volume, color: c.close >= c.open ? tint(INK.upRgb, 0.42) : tint(INK.downRgb, 0.42) })));
    for (const [id, o] of overlays) o.series.setData(o.compute(rows));
    if (fit) chart.timeScale().fitContent();
  }

  // Newer bars from a short refresh replace the bar with the same open time or are appended; older history is kept.
  function merge(tail) {
    if (!rows.length) return setData(tail, true);
    const next = rows.slice();
    for (const c of tail) {
      const last = next[next.length - 1];
      if (c.time === last.time) next[next.length - 1] = c;
      else if (c.time > last.time) next.push(c);
      else { const i = next.findIndex((r) => r.time === c.time); if (i >= 0) next[i] = c; }
    }
    setData(next, false);
  }

  // compute(rows) returns [{time, value}] in chart time; rows without a value are left out, never interpolated.
  function setOverlay(id, compute, color) {
    removeOverlay(id);
    const series = chart.addLineSeries({ color, lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
    overlays.set(id, { series, compute });
    if (rows.length) series.setData(compute(rows));
  }
  function removeOverlay(id) {
    const o = overlays.get(id);
    if (o) { chart.removeSeries(o.series); overlays.delete(id); }
  }
  const maOverlay = (n) => (r) => {
    const v = sma(r.map((c) => c.close), n);
    return r.map((c, i) => (v[i] == null ? null : { time: c.time + KST, value: v[i] })).filter(Boolean);
  };

  return { chart, candles, setData, merge, setOverlay, removeOverlay, maOverlay, toChartTime: (t) => t + KST, destroy: () => chart.remove() };
}

export async function getCandles(market, unit, count = 300) {
  return (await getJson("/market/candles", { market, unit, count })).candles;
}
