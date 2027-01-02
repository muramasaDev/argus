import { INK } from "./chartkit.js";
// Drawing tools on a chart: horizontal level, trend line, Fibonacci retracement.
// Drawings are the operator's own marks. They are stored in this browser per market and timeframe and never sent anywhere.
const KEY = "argus.drawings.v1";
const FIB = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1];
const COLOR = { level: INK.level, trend: INK.text, fib: INK.muted };

const loadAll = () => { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch { return {}; } };
const saveAll = (all) => localStorage.setItem(KEY, JSON.stringify(all));

/** Erasing every drawing takes two presses of the button, the second within three seconds. */
export function eraser(b, draw) {
  const text = b.textContent;
  let timer = 0;
  const rest = () => { clearTimeout(timer); timer = 0; b.textContent = text; };
  b.onclick = () => {
    if (timer) { rest(); draw.clear(); return; }
    if (!draw.count()) return;
    b.textContent = "확인"; timer = setTimeout(rest, 3000);
  };
}

export function attach(kit, onChange) {
  let slot = null, items = [], drawn = [], tool = null, first = null;

  function clearDrawn() {
    for (const d of drawn) d();
    drawn = [];
  }
  function render() {
    clearDrawn();
    for (const it of items) {
      if (it.type === "level") {
        const line = kit.candles.createPriceLine({ price: it.price, color: COLOR.level, lineWidth: 1, lineStyle: 0, axisLabelVisible: true, title: "" });
        drawn.push(() => kit.candles.removePriceLine(line));
      } else if (it.type === "trend") {
        const [a, b] = it.a.time <= it.b.time ? [it.a, it.b] : [it.b, it.a];
        if (a.time === b.time) continue;
        const s = kit.chart.addLineSeries({ color: COLOR.trend, lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
        s.setData([{ time: a.time, value: a.price }, { time: b.time, value: b.price }]);
        drawn.push(() => kit.chart.removeSeries(s));
      } else if (it.type === "fib") {
        for (const r of FIB) {
          const price = it.b.price + (it.a.price - it.b.price) * r;      // 0 at the second point, 1 at the first
          const line = kit.candles.createPriceLine({ price, color: COLOR.fib, lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: (r * 100).toFixed(1) + "%" });
          drawn.push(() => kit.candles.removePriceLine(line));
        }
      }
    }
  }
  function persist() {
    const all = loadAll();
    if (items.length) all[slot] = items; else delete all[slot];
    saveAll(all);
  }

  // The chart reports a second press within its double-click interval as a double click, not a click.
  // Both count as placing a point, so two quick presses still draw a line.
  const place = (p) => {
    if (!tool || !p.point || p.time == null) return;
    const price = kit.candles.coordinateToPrice(p.point.y);
    if (price == null) return;
    const pt = { time: p.time, price };
    if (tool === "level") { items.push({ type: "level", price }); finish(); }
    else if (!first) { first = pt; onChange?.({ tool, step: 2 }); }
    else { items.push({ type: tool, a: first, b: pt }); finish(); }
  };
  kit.chart.subscribeClick(place);
  kit.chart.subscribeDblClick(place);
  function finish() {
    tool = null; first = null;
    persist(); render();
    onChange?.({ tool: null, step: 0 });
  }

  return {
    // market + timeframe decide which stored drawings are shown; trend lines and Fibonacci anchors depend on bar times.
    use(market, unit) { slot = `${market}|${unit}`; items = loadAll()[slot] || []; tool = null; first = null; render(); onChange?.({ tool: null, step: 0 }); },
    start(name) { tool = tool === name ? null : name; first = null; onChange?.({ tool, step: tool ? 1 : 0 }); },
    undo() { if (items.length) { items.pop(); persist(); render(); } },
    clear() { items = []; persist(); render(); },
    count: () => items.length,
    detach: clearDrawn,
  };
}
