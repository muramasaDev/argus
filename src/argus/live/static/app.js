/* ARGUS terminal client. Renders what the local engine pushes; it holds no trading logic. */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const KST = 9 * 3600;
  const API = "/api/v1";      // the same prefix views/http.js uses; this script is not a module
  const S = {
    markets: [], sel: null, fee: 0, strategy: null,
    books: {}, tickers: {}, candles: {}, trades: {}, logs: [], blotter: [],
    account: null, status: null, lastMsg: 0, bookAt: {}, lastPx: {},
  };

  // ---------- formatting ----------
  const krw = (n) => (n == null ? "--" : Math.round(n).toLocaleString("en-US"));
  // Prices under 100 won trade in fractions of a won, and a perpetual has its own tick: a rounded price would show several levels as one.
  const wonPx = (v) => (v == null ? "--" : v.toLocaleString("en-US", v >= 100 ? { maximumFractionDigits: 0 } : v >= 1 ? { minimumFractionDigits: 2, maximumFractionDigits: 2 } : { minimumFractionDigits: 4, maximumFractionDigits: 4 }));
  const signed = (n) => (n == null ? "--" : (n > 0 ? "+" : "") + Math.round(n).toLocaleString("en-US"));
  const pct = (x, d = 2) => (x == null ? "--" : (x > 0 ? "+" : "") + (x * 100).toFixed(d) + "%");
  const qty = (x) => (x == null ? "--" : x.toFixed(x >= 100 ? 2 : 4));
  const cls = (x) => (x > 0 ? "up" : x < 0 ? "down" : "");          // price direction: green up, red down
  const pnl = (x) => (x > 0 ? "gain" : x < 0 ? "loss" : "");        // profit and loss: green gain, red loss
  const clock = (ms, tz) => new Date(ms).toLocaleTimeString("en-GB", { hour12: false, timeZone: tz });
  const setNum = (el, text, sign, kind = cls) => { el.textContent = text; el.className = "num " + (sign === undefined ? "" : kind(sign)); };

  // ---------- charts ----------
  const LW = window.LightweightCharts;
  const css = getComputedStyle(document.documentElement);
  const C = (v) => css.getPropertyValue(v).trim();
  const chartOpts = {
    layout: { background: { color: "transparent" }, textColor: C("--muted"), fontFamily: C("--mono"), fontSize: 13 },
    grid: { vertLines: { color: C("--line-soft") }, horzLines: { color: C("--line-soft") } },
    rightPriceScale: { borderColor: C("--line") },
    timeScale: { borderColor: C("--line"), timeVisible: true, secondsVisible: false },
    crosshair: { mode: 0 },
    autoSize: true,
  };
  const chart = LW.createChart($("chart"), chartOpts);
  const LEVEL_REACH = 0.5;      // a level within half the visible price range beyond its edge is pulled into view
  let levelPrices = [];
  const candle = chart.addCandlestickSeries({
    upColor: C("--up"), downColor: C("--down"), borderVisible: false, wickUpColor: C("--up"), wickDownColor: C("--down"),
    priceFormat: { type: "custom", minMove: 1, formatter: (v) => px(v) },      // 68,737,000, not 68737000
    // A resting order or an exit level close to the visible bars stays on the scale; one far away does not flatten the candles.
    autoscaleInfoProvider: (original) => {
      const r = original();
      if (!r || !r.priceRange) return r;
      const { minValue: lo, maxValue: hi } = r.priceRange, reach = (hi - lo) * LEVEL_REACH;
      const near = levelPrices.filter((x) => x >= lo - reach && x <= hi + reach);
      return { ...r, priceRange: { minValue: Math.min(lo, ...near), maxValue: Math.max(hi, ...near) } };
    },
  });
  const volume = chart.addHistogramSeries({ priceScaleId: "vol", priceFormat: { type: "volume" }, lastValueVisible: false, priceLineVisible: false });
  chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.84, bottom: 0 }, visible: false });
  candle.priceScale().applyOptions({ scaleMargins: { top: 0.06, bottom: 0.2 } });

  const eqChart = LW.createChart($("eq-chart"), {
    ...chartOpts, handleScroll: false, handleScale: false,
    layout: { ...chartOpts.layout, attributionLogo: false }, // credited in the footer and on the main chart
    rightPriceScale: { visible: false }, timeScale: { visible: false }, grid: { vertLines: { visible: false }, horzLines: { visible: false } },
    crosshair: { vertLine: { visible: false }, horzLine: { visible: false } },
  });
  const eqLine = eqChart.addLineSeries({ color: C("--ink"), lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
  let eqBase = null;

  const bar = (c) => ({ time: c.time + KST, open: c.open, high: c.high, low: c.low, close: c.close });
  const vbar = (c) => ({ time: c.time + KST, value: c.volume, color: c.close >= c.open ? C("--up-vol") : C("--down-vol") });

  // ---------- which market the chart, the book and the trades show ----------
  // With the futures ticket open they show the Bybit perpetual that ticket trades; with the spot ticket, Upbit won.
  // Spot is pushed by the engine; the perpetual is asked for once a second while the order screen is visible.
  const ARMED = new Map();      // a top-bar button waiting for its second press -> the command it will send
  const V = { want: false, d: null, at: 0, pos: null, est: null };      // at: when the perpetual last answered
  // Small coins are listed by the thousand (1000PEPEUSDT): the contract list knows the name. Until it has arrived the plain name is used.
  const CON = { list: [], find: null };
  import("/static/views/contracts.js").then(async (c) => { CON.list = await c.contracts(); CON.find = c.contractFor; readPerp(); drawContext(); }).catch(() => {});
  const contractOf = (coin) => (CON.find && CON.find(coin, CON.list)) || coin + "USDT";
  const perpOf = (m) => (m ? contractOf(m.replace(/^KRW-/, "")) : null);
  const perp = () => V.want && V.d && V.d.listed && V.d.symbol === perpOf(S.sel);
  const code = () => (perp() ? V.d.symbol : S.sel);
  const px = (v) => (v == null ? "--" : perp() ? v.toLocaleString("en-US", { minimumFractionDigits: V.d.decimals, maximumFractionDigits: V.d.decimals }) : wonPx(v));
  const size = (v) => (v >= 1000 ? krw(v) : perp() ? v.toLocaleString("en-US", { maximumFractionDigits: v >= 10 ? 2 : 4 }) : v.toFixed(4));
  const book = () => (perp() ? V.d : S.books[S.sel]);
  const quote = () => { const t = S.tickers[S.sel] || {}; return perp() ? { price: V.d.price, prev: V.d.prev, high: V.d.high, low: V.d.low, chg: V.d.prev ? V.d.price / V.d.prev - 1 : null, chg_abs: V.d.price - V.d.prev } : t; };
  let venueKey = "";
  function venue() {      // after anything that may have changed the market shown: a full redraw only when it did
    const key = (perp() ? V.d.symbol + V.d.decimals : S.sel) + "|" + V.want;
    if (key !== venueKey) {
      venueKey = key;
      const p = perp(), tick = p ? 10 ** -V.d.decimals : null, last = (S.tickers[S.sel] || {}).price;
      candle.applyOptions({ priceFormat: { type: "custom", minMove: tick || (last >= 100 ? 1 : last >= 1 ? 0.01 : 0.0001), formatter: (v) => px(v) } });
      $("bk-h-amt").textContent = p ? "금액" : "금액(백만)"; $("bk-h-amt").title = p ? "금액, USDT" : "금액, 백만 원"; $("bk-h-px").title = p ? "가격, USDT" : "가격, 원";
      $("tp-h-amt").textContent = p ? "금액" : "금액(만)"; $("tp-h-amt").title = p ? "금액, USDT" : "금액, 만 원";
      $("mid-chg").title = $("ch-chg").title = p ? "24시간 전 대비" : "전일 종가 대비";
      hover.side = null;
      drawHeader(); drawBook(); drawTape(); drawChart(); drawPosition(); drawInd();
      chart.timeScale().scrollToRealTime();
    }
  }
  async function readPerp() {
    const sym = perpOf(S.sel);
    if (V.want && sym && !document.hidden && document.body.dataset.view === "trade") {
      let d = null;
      try { const r = await fetch(`${API}/paper/perp/board?${new URLSearchParams({ symbol: sym })}`); d = r.ok ? await r.json() : null; } catch { d = null; }
      if (d && V.want && d.symbol === perpOf(S.sel)) {
        V.d = d; V.at = Date.now();
        if (d.listed && d.a.length && d.b.length) dispatchEvent(new CustomEvent("argus:board", { detail: { symbol: d.symbol, bid: d.b[0][0], ask: d.a[0][0], mark: d.mark } }));
        const was = venueKey; venue();
        if (perp() && was === venueKey) { drawHeader(); drawBook(); drawTape(); followPerp(); }
      }
    } else V.at = Date.now();      // nothing was asked, so nothing is late
  }
  const pollPerp = () => readPerp().finally(() => setTimeout(pollPerp, 1000));
  // The last trade moves the last bar until the 15-second refresh brings the exchange's own figure.
  function followPerp() {
    const last = U.rows[U.rows.length - 1], p = V.d.price;
    if (U.key === code() + "|" + U.unit && last && V.d.ts / 1000 >= last.time + UNIT_S[U.unit] && Date.now() - U.turn > 2500 && document.body.dataset.view === "trade") {
      U.turn = Date.now(); loadUnit(false);      // a new bar began: ask for it now, not at the next 15-second refresh
    }
    if (U.key !== code() + "|" + U.unit || !last || p == null || V.d.ts / 1000 >= last.time + UNIT_S[U.unit]) return;
    last.close = p; last.high = Math.max(last.high, p); last.low = Math.min(last.low, p);
    candle.update(bar(last));
  }
  addEventListener("argus:ticket", (e) => {      // from the futures ticket: whether it is open, its position here and the estimate being typed
    const opened = e.detail.on && !V.want;
    V.want = e.detail.on; V.pos = e.detail.position; V.est = e.detail.estimate;
    if (!S.sel) return;
    if (opened) readPerp();
    venue(); drawLevels(); drawPosition();
  });

  // ---------- timeframe of the main chart ----------
  // One-minute bars come live from the terminal. Longer bars are asked from the exchange for the selected market,
  // refreshed every 15 seconds, and their last bar follows the live price in between. A period without a trade has no bar.
  const UNITS = [["1", "1분"], ["5", "5분"], ["15", "15분"], ["60", "1시간"], ["240", "4시간"], ["D", "일"]];
  const UNIT_S = { 1: 60, 5: 300, 15: 900, 60: 3600, 240: 14400, D: 86400 };
  const U = { unit: "1", rows: [], key: "", seq: 0, turn: 0 };
  try { const u = localStorage.getItem("argus.chart.unit"); if (UNIT_S[u]) U.unit = u; } catch { /* private mode */ }
  const pushed = () => U.unit === "1" && !perp();      // the engine pushes one-minute spot bars; every other chart is asked for
  const chartRows = () => (pushed() ? S.candles[S.sel] || [] : U.key === code() + "|" + U.unit ? U.rows : []);
  async function loadUnit(full) {
    if (pushed() || !S.sel) return;
    const market = code(), key = market + "|" + U.unit, seq = ++U.seq;
    let rows;
    try {
      const r = await fetch(`${API}/market/candles?${new URLSearchParams({ market, unit: U.unit, count: full ? 300 : 3 })}`);
      if (!r.ok) throw new Error("HTTP " + r.status);
      rows = (await r.json()).candles;
    } catch { if (full && seq === U.seq && key === code() + "|" + U.unit) $("ch-note-t").textContent = "봉 조회 실패. 15초 뒤 다시 시도합니다"; return; }
    if (seq !== U.seq || key !== code() + "|" + U.unit) return;          // another market or timeframe was chosen meanwhile
    if (!full && U.key === key && rows.length && U.rows.length && rows[0].time > U.rows[U.rows.length - 1].time) return loadUnit(true);      // away for longer than the short refresh covers: the bars between are missing
    if (full || U.key !== key) { U.rows = rows; U.key = key; }
    else for (const k of rows) {
      const i = U.rows.findIndex((x) => x.time === k.time);
      if (i >= 0) U.rows[i] = k; else if (k.time > U.rows[U.rows.length - 1].time) U.rows.push(k);
    }
    paintChart(full);
  }
  setInterval(() => { if (!pushed() && document.body.dataset.view === "trade") loadUnit(U.key !== code() + "|" + U.unit); }, 15000);
  function paintChart(fit) {
    const cs = chartRows();
    candle.setData(cs.map(bar));
    volume.setData(cs.map(vbar));
    $("ch-note-t").textContent = UNITS.find((x) => x[0] === U.unit)[1] + " 봉, KST" + (perp() ? ", 바이비트 무기한" : "");
    drawMarkers();
    if (fit) chart.timeScale().scrollToRealTime();
  }
  function setUnit(u) {
    U.unit = u;
    try { localStorage.setItem("argus.chart.unit", u); } catch { /* private mode */ }
    for (const b of $("ch-units").children) b.setAttribute("aria-pressed", String(b.dataset.u === u));
    drawChart(); drawInd();
  }
  $("ch-units").replaceChildren(...UNITS.map(([u, label]) => {
    const b = document.createElement("button");
    b.type = "button"; b.dataset.u = u; b.textContent = label; b.setAttribute("aria-pressed", String(u === U.unit));
    b.onclick = () => setUnit(u);
    return b;
  }));
  // The live one-minute bar moves the last longer bar until the next refresh brings the exchange's own figure.
  function followLive(k) {
    const last = U.rows[U.rows.length - 1];
    if (perp() || U.unit === "1" || U.key !== S.sel + "|" + U.unit || !last || k.time < last.time) return;
    if (k.time >= last.time + UNIT_S[U.unit]) return;                    // a new bar began: the refresh adds it
    last.close = k.close; last.high = Math.max(last.high, k.high); last.low = Math.min(last.low, k.low);
    candle.update(bar(last));
  }

  // ---------- indicators on the main chart ----------
  // Lines the server computes on the exchange's closed bars of the selected market and timeframe, with each indicator's
  // default settings. Up to four at once; one colour per indicator, so a band reads as one thing.
  const IND_KEY = "argus.chart.ind.v1", IND_MAX = 4, IND_INK = ["--s1", "--s2", "--s3", "--s4"];
  const IND = { list: [], on: [], series: [], failed: new Set(), seq: 0 };
  try { const v = JSON.parse(localStorage.getItem(IND_KEY)); if (Array.isArray(v)) IND.on = v.filter((x) => typeof x === "string").slice(0, IND_MAX); } catch { /* private mode */ }
  const indLabel = (c) => (c.name_ko.replace(/ \(.*\)$/, "") + " " + c.params.filter((p) => p.name !== "displacement").map((p) => p.default).join(", ")).trim();
  async function drawInd() {
    const seq = ++IND.seq, market = code(), unit = U.unit;
    if (!market) return;
    const got = await Promise.all(IND.on.map((id) => fetch(`${API}/analysis/indicator?${new URLSearchParams({ market, unit, count: 300, id })}`)
      .then((r) => (r.ok ? r.json() : null), () => null)));
    if (seq !== IND.seq) return;                                          // another market, timeframe or choice came meanwhile
    for (const s of IND.series) chart.removeSeries(s);
    IND.series = []; IND.failed = new Set();
    IND.on.forEach((id, n) => {
      const d = got[n], meta = IND.list.find((c) => c.id === id);
      if (!d || !meta) { IND.failed.add(id); return; }
      for (const o of meta.outputs) {
        if (o.pane !== "price" || o.hidden || !d.outputs[o.name]) continue;
        const s = chart.addLineSeries({ color: C(IND_INK[n]), lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
        const shift = ((d.shifts && d.shifts[o.name]) || 0) * UNIT_S[unit];
        s.setData(d.outputs[o.name].map(([t, v]) => ({ time: t + KST + shift, value: v })));
        IND.series.push(s);
      }
    });
    drawIndMenu();
  }
  function drawIndMenu() {
    const full = IND.on.length >= IND_MAX;
    $("ch-ind").setAttribute("aria-pressed", String(IND.on.length > 0));
    const at = [...$("ch-ind-menu").children].indexOf(document.activeElement);      // the menu is rebuilt: keep the keyboard where it was
    $("ch-ind-menu").replaceChildren(...IND.list.map((c) => {
      const n = IND.on.indexOf(c.id), b = document.createElement("button"), sw = document.createElement("i");
      b.type = "button"; b.setAttribute("role", "menuitemcheckbox"); b.setAttribute("aria-checked", String(n >= 0));
      b.disabled = n < 0 && full; b.title = b.disabled ? "네 개까지 켤 수 있습니다" : c.group;
      sw.className = "sw"; if (n >= 0) sw.dataset.n = n;
      b.append(sw, indLabel(c));
      b.onclick = () => {
        IND.on = n >= 0 ? IND.on.filter((x) => x !== c.id) : [...IND.on, c.id];
        try { localStorage.setItem(IND_KEY, JSON.stringify(IND.on)); } catch { /* private mode */ }
        drawInd();
      };
      return b;
    }));
    const more = document.createElement("button");      // oscillators need a pane of their own: they live on the chart screen
    more.type = "button"; more.setAttribute("role", "menuitem"); more.textContent = "RSI, MACD 등은 차트 화면";
    more.onclick = () => { $("ch-ind-menu").hidden = true; $("ch-ind").setAttribute("aria-expanded", "false"); dispatchEvent(new CustomEvent("argus:go", { detail: "analysis" })); };
    $("ch-ind-menu").append(more);
    if (at >= 0) $("ch-ind-menu").children[at]?.focus();
    $("ch-legend").replaceChildren(...IND.on.map((id, n) => {
      const c = IND.list.find((x) => x.id === id), el = document.createElement("span");
      if (!c) return el;
      el.dataset.n = n; el.textContent = indLabel(c);
      if (IND.failed.has(id)) { el.className = "off"; el.title = "이 봉 주기에서는 계산할 봉이 모자라거나 조회에 실패했습니다"; }
      return el;
    }));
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
  {
    const menu = $("ch-ind-menu"), btn = $("ch-ind");
    const show = (on) => { menu.hidden = !on; btn.setAttribute("aria-expanded", String(on)); if (on) { menu.style.right = "auto"; menu.style.left = Math.min(btn.offsetLeft, menu.parentElement.clientWidth - menu.offsetWidth) + "px"; } };      // opens under its own button
    btn.onclick = (e) => { e.stopPropagation(); show(menu.hidden); };
    menu.onclick = (e) => e.stopPropagation();
    document.addEventListener("click", () => show(false));
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !menu.hidden) { show(false); btn.focus(); } });
    menuKeys(menu, btn, show);
    fetch(`${API}/analysis/catalog`).then((r) => r.json()).then((d) => {
      IND.list = d.indicators.filter((c) => c.kind === "series" && c.outputs.some((o) => o.pane === "price" && !o.hidden));
      IND.on = IND.on.filter((id) => IND.list.some((c) => c.id === id));
      drawIndMenu(); drawInd();
    }, () => { btn.disabled = true; btn.title = "지표 목록 조회 실패"; });
    setInterval(() => { if (IND.on.length && document.body.dataset.view === "trade") drawInd(); }, 30000);
  }

  function drawChart() {
    if (!pushed() && U.key !== code() + "|" + U.unit) { candle.setData([]); volume.setData([]); candle.setMarkers([]); loadUnit(true); }
    else paintChart(false);
    drawLevels();
  }
  // Levels of the open position on the selected market: average entry, take-profit and stop of the running strategy.
  let levelLines = [], levelKey = "";
  function drawPerpLevels() {
    const p = V.pos, e = p ? null : V.est;
    const key = `${V.d.symbol}|${p ? p.side + p.entry + "|" + p.liquidation + "|" + p.stop + "|" + p.target : ""}|${e ? [e.liq, e.stop, e.target] : ""}`;
    if (key === levelKey) return;
    levelKey = key;
    for (const l of levelLines) candle.removePriceLine(l);
    levelLines = []; levelPrices = [];
    const add = (price, title, color, style) => levelPrices.push(price) && levelLines.push(candle.createPriceLine({ price, title, color, lineWidth: 1, lineStyle: style, axisLabelVisible: true }));
    const at = p || e;
    if (at && at.stop) add(at.stop, "손절가", C("--loss"), 0);
    if (at && at.target) add(at.target, "목표가", C("--gain"), 0);
    if (p) { add(p.entry, "진입", C("--amber"), 0); add(p.liquidation, "강제 청산가", C("--loss"), 2); }
    else if (e) add(e.liq, "예상 강제 청산가", C("--loss"), 1);
  }
  function drawLevels() {
    if (perp()) return drawPerpLevels();
    const p = S.account && S.account.positions.find((x) => x.market === S.sel);
    const prm = S.strategy && S.strategy.params;
    const entry = p ? p.avg_cost / (1 + S.fee) : null;
    const resting = ((S.account && S.account.orders) || []).filter((o) => o.market === S.sel);
    const key = `${S.sel}|${p ? entry : ""}|${prm && prm.tp}|${prm && prm.sl}|${resting.map((o) => o.oid + ":" + o.price).join(",")}`;
    if (key === levelKey) return;
    levelKey = key;
    for (const l of levelLines) candle.removePriceLine(l);
    levelLines = []; levelPrices = [];
    const add = (price, title, color, style) => levelPrices.push(price) && levelLines.push(candle.createPriceLine({ price, title, color, lineWidth: 1, lineStyle: style, axisLabelVisible: true }));
    for (const o of resting) add(o.price, o.side === "buy" ? "매수 대기" : "매도 대기", C(o.side === "buy" ? "--up" : "--down"), 1);
    if (!p) return;
    add(entry, "매수 평균단가", C("--amber"), 0);
    if (prm && prm.tp) add(entry * (1 + prm.tp), "익절 기준", C("--gain"), 2);
    if (prm && prm.sl) add(entry * (1 - prm.sl), "손절 기준", C("--loss"), 2);
  }
  function drawPosition() {
    // Status box over the chart: what is held in this market and how far the exits are. The figures come from position.js.
    if (perp()) {
      const q = V.pos, rows = q ? [["수동 선물", `${q.side === "long" ? "롱" : "숏"} ${q.leverage}배`, q.side === "long" ? "up" : "down"], ["손익", `${q.pnl > 0 ? "+" : ""}${q.pnl.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} USDT`, pnl(q.pnl)], ["청산 거리", q.distance == null ? "--" : (q.distance * 100).toFixed(1) + "%", ""]] : [["수동 선물", "없음", ""]];
      $("ch-pos").innerHTML = rows.map(([k, v, c]) => `<div><dt>${k}</dt><dd class="num ${c}">${v}</dd></div>`).join("");
      return;
    }
    const p = S.account && S.account.positions.find((x) => x.market === S.sel);
    const resting = ((S.account && S.account.orders) || []).filter((o) => o.market === S.sel);
    const items = window.ArgusPosition.positionItems(p, S.sel || "", S.fee, S.strategy && S.strategy.params, S.status && S.status.auto, resting);
    $("ch-pos").innerHTML = items.map(([k, v, cls]) => `<div><dt>${k}</dt><dd class="num ${cls}">${v}</dd></div>`).join("");
  }
  function drawMarkers() {
    const first = chartRows()[0], step = UNIT_S[U.unit];
    if (!first || perp()) return candle.setMarkers([]);
    const ms = S.logs
      .filter((l) => l.market === S.sel && (l.kind === "ENTRY" || l.kind === "EXIT") && l.ts / 1000 >= first.time)
      .map((l) => ({
        time: (U.unit === "D" ? Math.floor(l.ts / 86400000) * 86400 : Math.floor((l.ts / 1000 + KST) / step) * step - KST) + KST,
        position: l.kind === "ENTRY" ? "belowBar" : "aboveBar",
        shape: l.kind === "ENTRY" ? "arrowUp" : "arrowDown",
        color: C("--amber"),
        text: l.kind === "ENTRY" ? "매수" : pct(l.ret),
      }))
      .sort((a, b) => a.time - b.time);
    candle.setMarkers(ms);
  }

  // ---------- order book ----------
  const N = 15;
  const mkRows = (host, side) => Array.from({ length: N }, () => {
    const r = document.createElement("div");
    r.className = "lv " + side;
    r.innerHTML = '<i></i><span class="px"></span><span class="sz"></span><span class="amt"></span>';
    host.appendChild(r);
    return { r, bar: r.children[0], px: r.children[1], sz: r.children[2], amt: r.children[3] };
  });
  const askRows = mkRows($("asks"), "ask");
  askRows.forEach((o, i) => { o.r.style.order = N - i; }); // best ask sits next to the spread row
  const bidRows = mkRows($("bids"), "bid");

  // Pointing at a level sums the book from the best price to that level: what a market order of that size would pay.
  const hover = { side: null, i: -1 };
  function drawBookSum() {
    const b = book(), box = $("bk-sum");
    const lv = b && hover.side ? (hover.side === "ask" ? b.a : b.b).slice(0, hover.i + 1) : [];
    const rows = hover.side === "ask" ? askRows : bidRows;
    for (const set of [askRows, bidRows]) set.forEach((o, i) => o.r.classList.toggle("in", set === rows && hover.side != null && i <= hover.i));
    box.hidden = !lv.length;
    if (!lv.length) return;
    const q = lv.reduce((s, l) => s + l[1], 0), v = lv.reduce((s, l) => s + l[0] * l[1], 0);
    $("bk-avg").textContent = px(v / q);
    $("bk-qty").textContent = size(q);
    $("bk-amt").textContent = krw(v) + (perp() ? " USDT" : "원");
    box.style.top = (rows[hover.i].r.getBoundingClientRect().top - box.offsetParent.getBoundingClientRect().top) + "px";
  }
  for (const [set, side] of [[askRows, "ask"], [bidRows, "bid"]]) set.forEach((o, i) => {
    o.r.addEventListener("mouseenter", () => { hover.side = side; hover.i = i; drawBookSum(); });
    o.r.addEventListener("mouseleave", () => { if (hover.side === side && hover.i === i) { hover.side = null; drawBookSum(); } });
  });

  function drawBook() {
    const b = book();
    if (!b || !b.a.length || !b.b.length) return;
    const tk = quote(), prev = tk.prev;
    const pos = perp() ? V.pos : S.account && S.account.positions.find((p) => p.market === S.sel);
    const max = Math.max(...b.a.slice(0, N).map((l) => l[1]), ...b.b.slice(0, N).map((l) => l[1]), 1e-9);
    const fill = (rows, lv, i, best) => {
      const o = rows[i], l = lv[i];
      if (!l) { o.r.style.visibility = "hidden"; return; }
      o.r.style.visibility = "";
      o.px.textContent = px(l[0]);
      o.sz.textContent = size(l[1]);
      o.amt.textContent = perp() ? krw(l[0] * l[1]) : (l[0] * l[1] / 1e6).toFixed(1);
      o.bar.style.width = Math.min(100, l[1] / max * 100).toFixed(1) + "%";
      o.r.classList.toggle("best", best);
    };
    // asks: best ask sits next to the spread row, so draw them bottom-up
    for (let i = 0; i < N; i++) { fill(askRows, b.a, i, i === 0); fill(bidRows, b.b, i, i === 0); }

    const ask = b.a[0][0], bid = b.b[0][0];
    $("mid-spread").textContent = ((ask - bid) / ((ask + bid) / 2) * 100).toFixed(perp() ? 4 : 3) + "%";
    $("mid-spread").parentNode.title = `매도 1호가와 매수 1호가의 차이 ${px(ask - bid)}${perp() ? " USDT" : "원"}`;
    const last = tk.price != null ? tk.price : (ask + bid) / 2;
    $("mid-px").textContent = px(last);
    $("mid-px").className = "mid-px num " + (prev ? cls(last - prev) : "");
    $("mid-chg").textContent = prev ? pct(last / prev - 1) : "";
    $("mid-chg").className = "mid-chg num " + (prev ? cls(last - prev) : "");
    drawBookSum();
    const d = (S.strategy && S.strategy.params.depth) || 5;
    const sa = b.a.slice(0, d).reduce((s, l) => s + l[1], 0), sb = b.b.slice(0, d).reduce((s, l) => s + l[1], 0);
    const imb = sa + sb > 0 ? (sb - sa) / (sb + sa) : 0;
    const share = Math.round(sb / (sa + sb) * 100);
    $("mid-imb").textContent = "매수 " + share + "%";
    $("mid-imb-s").textContent = (100 - share) + "% 매도";
    $("imb-bar").style.transform = `scaleX(${(sb / (sa + sb)).toFixed(3)})`;
    bidRows[0].r.classList.toggle("mine", !!pos);
    if (!perp()) drawSignal(ask, bid, imb);
  }
  // The running strategy trades spot, so its figures always come from the spot book.
  function drawSignal(ask, bid, imb) {
    if (S.strategy && S.strategy.trend) {
      // The daily rule compares yesterday's close with its 20-day mean; the book only decides what the entry costs.
      const g = S.status && S.status.trend && S.status.trend[S.sel];
      if (!S.strategy.params.markets.includes(S.sel)) setNum($("f-imb"), "대상 종목 아님");
      else if (!g) setNum($("f-imb"), "일봉 대기 중");
      else if (S.strategy.combo) { setNum($("f-imb"), score2(g.score), g.score); $("f-imb").title = `0 초과면 보유. 전일 종가 ${wonPx(g.close)}, ${S.strategy.params.ma_days}일 평균 대비 ${pct(g.close / g.ma - 1)}`; }
      else { setNum($("f-imb"), pct(g.close / g.ma - 1), g.on ? 1 : undefined); $("f-imb").title = `전일 종가 ${wonPx(g.close)} / 평균 ${wonPx(g.ma)}`; }
      drawVotes(S.strategy.combo && S.strategy.params.markets.includes(S.sel) ? g : null);
      $("f-cost").textContent = ((2 * S.fee + (ask - bid) / ((ask + bid) / 2)) * 100).toFixed(3) + "%";
    } else if (S.strategy && S.strategy.passive) {
      // A resting order earns the spread instead of paying it: what matters is whether the spread clears the fees.
      const edge = (ask - bid) / bid, need = 2 * S.fee + S.strategy.params.margin;
      setNum($("f-imb"), (edge * 100).toFixed(3) + "% / 기준 " + (need * 100).toFixed(2) + "% 초과", edge > need ? 1 : undefined);
      $("f-cost").textContent = (2 * S.fee * 100).toFixed(2) + "%";
    } else if (S.strategy) {
      setNum($("f-imb"), (imb > 0 ? "+" : "") + imb.toFixed(2) + " / 기준 +" + S.strategy.params.imb_enter.toFixed(2), imb >= S.strategy.params.imb_enter ? 1 : undefined);
      const cost = 2 * S.fee + (ask - bid) / ((ask + bid) / 2);
      $("f-cost").textContent = (cost * 100).toFixed(3) + "%";
    }
  }
  // The votes behind the combined score: five groups, each with its mean and its components. Redrawn only when the day or market changes.
  const score2 = (x) => (x > 0 ? "+" : x < 0 ? "−" : "") + Math.abs(x).toFixed(2);
  let votesKey = "";
  function drawVotes(g) {
    const box = $("votes"), key = g ? `${S.sel}|${g.day}|${g.score}` : "";
    box.hidden = $("votes-h").hidden = !g;
    if (key === votesKey) return;
    votesKey = key;
    box.textContent = "";
    if (!g) return;
    $("votes-day").textContent = `${g.day} 종가 기준`;
    for (const grp of g.groups) {
      const row = document.createElement("div"), head = document.createElement("div"), mean = document.createElement("b"), items = document.createElement("div");
      row.className = "vt"; head.className = "vt-h"; items.className = "vt-i";
      head.textContent = grp.name;
      mean.className = "num " + cls(grp.mean); mean.textContent = score2(grp.mean);
      head.appendChild(mean);
      for (const it of grp.items) {
        const el = document.createElement("div"), name = document.createElement("span"), val = document.createElement("span"), vote = document.createElement("b");
        el.className = "vt-row"; el.title = it.rule || "";
        name.className = "vt-n"; name.textContent = it.name;
        val.className = "vt-v num"; val.textContent = (it.value || "").replace(/-(?=\d)/g, "−"); val.title = val.textContent;
        vote.className = "num " + (it.vote > 0 ? "up" : it.vote < 0 ? "down" : "flat");
        vote.textContent = it.vote > 0 ? "+1" : it.vote < 0 ? "−1" : "0";
        el.append(name, val, vote);
        items.appendChild(el);
      }
      row.append(head, items);
      box.appendChild(row);
    }
  }

  // ---------- market context beside the votes ----------
  // Readings from the futures market for the selected coin, shown for reference only: none of them enters the score.
  const CTX = { symbols: null, seq: 0 };
  const usd = (x) => (x >= 1e9 ? (x / 1e9).toFixed(2) + "B" : x >= 1e6 ? (x / 1e6).toFixed(1) + "M" : x >= 1e3 ? (x / 1e3).toFixed(1) + "K" : x.toFixed(0)) + " USD";
  async function drawContext() {
    const seq = ++CTX.seq, sym = perpOf(S.sel) || "";
    const show = (on) => { $("ctx").hidden = $("ctx-h").hidden = !on; };
    if (!sym || (CTX.symbols && !CTX.symbols.includes(sym))) return show(false);
    let d, liq;
    try {
      [d, liq] = await Promise.all([`${API}/derivs/summary?symbol=${sym}`, `${API}/derivs/liquidations?symbol=${sym}`].map((u) => fetch(u).then((r) => (r.ok ? r.json() : null))));
    } catch { d = null; }
    if (seq !== CTX.seq) return;                                         // another market was chosen meanwhile
    if (!d || !d.summary) return show(false);
    CTX.symbols = d.symbols;
    const m = d.summary, oi = d.oi || [], ratio = d.ratio || [];
    $("cx-fund").textContent = pct(m.funding_rate, 4);                  // no rise or fall colour: these are readings, not verdicts
    const then = oi.length > 24 ? oi[oi.length - 25][1] : null, now = oi.length ? oi[oi.length - 1][1] : null;
    const chg = then ? now / then - 1 : null;
    $("cx-oi").textContent = usd(m.open_interest_usd) + (chg === null ? "" : " (" + pct(chg) + ")");
    $("cx-ratio").textContent = ratio.length ? (ratio[ratio.length - 1][1] * 100).toFixed(1) + "%" : "--";
    $("cx-liq").textContent = liq && liq.tracked ? usd(liq.long_usd) + " / " + usd(liq.short_usd) : "수신 안 함";
    $("cx-gap").textContent = d.upbit && d.upbit.gap != null ? pct(d.upbit.gap) : "--";
    show(true);
  }
  setInterval(() => { if (document.body.dataset.view === "trade") drawContext(); }, 30000);

  // How old the visible book is. Past one second it turns amber: the numbers may no longer be the market.
  function drawAge() {
    const at = perp() ? V.d.ts : S.bookAt[S.sel], el = $("book-age"), slow = perp() ? 4 : 1;      // the perpetual is read once a second, so a second old is normal there
    if (!at) { el.textContent = ""; return; }
    const age = (Date.now() - at) / 1000;
    el.textContent = age < slow ? "방금 갱신" : age.toFixed(0) + "초 전 갱신";
    el.classList.toggle("old", age >= slow);
  }

  function drawFlow() {
    if (!S.strategy) return;
    if (S.strategy.trend) {
      const g = S.status && S.status.trend && S.status.trend[S.sel];
      const el = $("f-flow");
      if (!S.strategy.params.markets.includes(S.sel) || !g) { el.textContent = "--"; el.className = "num"; }
      else if (!g.fresh) { el.textContent = "갱신 대기"; el.className = "num"; }
      else setNum(el, g.on ? "보유" : "관망", g.on ? 1 : undefined);
      $("f-tp").textContent = g ? g.day : "--";
      return;
    }
    if (S.strategy.passive) {
      const o = ((S.account && S.account.orders) || []).find((x) => x.market === S.sel);
      $("f-flow").textContent = o ? `${o.side === "buy" ? "매수" : "매도"} ${wonPx(o.price)}, 앞 물량 ${qty(o.queue)}` : "없음";
      return;
    }
    const w = S.strategy.params.flow_window_s * 1000, now = Date.now();
    let buy = 0, sell = 0;
    for (const t of S.trades[S.sel] || []) if (t.ts > now - w - 2000) (t.b ? (buy += t.p * t.v) : (sell += t.p * t.v));
    const tot = buy + sell, f = tot > 0 ? (buy - sell) / tot : 0;
    const ok = f >= S.strategy.params.flow_enter && tot >= S.strategy.params.min_flow_krw;
    setNum($("f-flow"), (f > 0 ? "+" : "") + f.toFixed(2) + " / 기준 +" + S.strategy.params.flow_enter.toFixed(2), ok ? 1 : undefined);
  }

  // ---------- tape ----------
  function tapeRow(t, fresh) {
    const r = document.createElement("div");
    r.className = "tp" + (fresh ? " new" : "");
    r.innerHTML = `<span>${clock(t.ts, "Asia/Seoul")}</span><span class="${t.b ? "up" : "down"}">${px(t.p)}</span><span>${size(t.v)}</span><span>${krw(t.p * t.v / (perp() ? 1 : 1e4))}</span>`;
    r.title = `수량 ${size(t.v)}`;      // the column a narrow panel leaves out
    return r;
  }
  function drawTape(fresh) {
    const host = $("tape");
    if (!fresh) {
      host.replaceChildren(...(perp() ? V.d.trades : S.trades[S.sel] || []).slice(-60).reverse().map((t) => tapeRow(t, false)));
      return;
    }
    for (const t of fresh) host.prepend(tapeRow(t, true));
    while (host.children.length > 60) host.lastChild.remove();
  }

  const SUBS = { tiers: "선물 모의 장부", account: "수수료 차감 후", log: "결정과 거절 사유", blotter: "수수료 차감 후", racct: "조회 전용", perp: "USDT 무기한" };
  function showLower(which) {
    for (const k of Object.keys(SUBS)) {
      $("view-" + k).hidden = k !== which;
      $("tab-" + k).setAttribute("aria-selected", String(k === which));
    }
    $("lower-sub").textContent = SUBS[which];
    try { localStorage.setItem("argus.lower.v2", which); } catch { /* private mode: the choice lasts for this page only */ }
  }
  $("tab-blotter").onclick = () => showLower("blotter");
  for (const k of ["tiers", "account", "log", "racct", "perp"]) $("tab-" + k).onclick = () => showLower(k);

  // ---------- traded value of the last closed quarter-hour bar against the hours before (EXP-056): shown, never acted on ----------
  const LIFT_NOTE = "거래대금이 2.4배 이상으로 늘며 오른 봉입니다. 2024~2025년에 이런 봉 뒤 60분은 다른 봉보다 평균 0.10% 낮았습니다 (EXP-056). 과거 빈도이고 예측이 아닙니다";
  const LIFT_BASE = "직전에 닫힌 15분 봉의 거래대금을 그 앞 6시간 평균으로 나눈 값";
  async function drawLift() {
    const market = S.sel, o = $("tk-lift");
    if (!market) return;
    let d = null;
    try { const r = await fetch(`${API}/market/lift?${new URLSearchParams({ market })}`); d = r.ok ? await r.json() : null; } catch { d = null; }
    if (market !== S.sel) return;
    o.textContent = !d || d.ratio == null ? "--" : d.ratio.toFixed(1) + "배" + (d.lift ? " 급증" : "");
    o.className = "num" + (d && d.lift ? " warn" : "");
    $("tk-lift-row").title = d && d.lift ? LIFT_NOTE : LIFT_BASE;
  }
  setInterval(() => { if (document.body.dataset.view === "trade") drawLift(); }, 60000);

  // ---------- order ticket (paper, market orders) ----------
  const T = { side: "buy", share: 1 };
  const num = (v) => Number(String(v).replace(/[^0-9.]/g, "")) || 0;
  function drawTicket() {
    if (!S.sel) return;
    const b = S.books[S.sel], a = S.account;
    const pos = a && a.positions.find((x) => x.market === S.sel);
    const buy = T.side === "buy";
    $("tk-market").textContent = S.sel;
    $("tk-buy").setAttribute("aria-pressed", String(buy));
    $("tk-sell").setAttribute("aria-pressed", String(!buy));
    $("tk-buy-row").hidden = !buy;
    $("tk-sell-row").hidden = buy;
    $("tk-avail").textContent = buy ? `주문 가능 ${a ? krw(a.cash) : "--"}원` : `보유 ${pos ? qty(pos.qty) : "0"}`;
    for (const c of $("tk-sell-row").querySelectorAll("[data-s]")) c.setAttribute("aria-pressed", String(Number(c.dataset.s) === T.share));
    const px = b && (buy ? b.a[0] && b.a[0][0] : b.b[0] && b.b[0][0]);
    const amount = buy ? Math.min(num($("tk-krw").value), a ? a.cash : 0) : 0;
    const q = buy ? (px ? amount / (px * (1 + S.fee)) : 0) : (pos ? pos.qty * T.share : 0);
    $("tk-px").textContent = px ? wonPx(px) : "--";
    $("tk-qty").textContent = q > 0 ? qty(q) : "--";
    $("tk-fee").textContent = q > 0 && px ? krw(q * px * S.fee) + "원" : "--";
    const send = $("tk-send");
    send.textContent = buy ? "모의 매수" : "모의 매도";
    send.classList.toggle("sell", !buy);
    const over = buy && a && num($("tk-krw").value) > a.cash;      // more than the cash is refused here, not cut down in silence
    send.disabled = buy ? amount < 5000 || over : !pos;
    const why = !send.disabled ? "" : over ? "주문 가능 금액 초과" : buy ? "금액 5,000원 이상" : "보유 수량 없음";
    send.title = why;
    const o = $("tk-msg");      // the reason the button is off is written out; a result message stays until the next input
    if (!o.textContent || o.dataset.why) { o.textContent = why; o.className = "tk-msg"; o.dataset.why = why ? "1" : ""; }
  }
  const ticketSay = (text, kind) => { const o = $("tk-msg"); o.textContent = text; o.className = "tk-msg " + (kind || ""); o.dataset.why = ""; };
  $("tk-buy").onclick = () => { T.side = "buy"; ticketSay(""); drawTicket(); };
  $("tk-sell").onclick = () => { T.side = "sell"; ticketSay(""); drawTicket(); };
  $("tk-krw").addEventListener("input", (e) => { const v = num(e.target.value); e.target.value = v ? krw(Math.floor(v)) : ""; ticketSay(""); drawTicket(); });
  $("tk-buy-row").addEventListener("click", (e) => {
    const f = e.target.dataset && e.target.dataset.f;
    if (!f || !S.account) return;
    $("tk-krw").value = krw(Math.floor(S.account.cash * Number(f)));
    drawTicket();
  });
  $("tk-sell-row").addEventListener("click", (e) => { const s = e.target.dataset && e.target.dataset.s; if (s) { T.share = Number(s); drawTicket(); } });
  $("view-order").addEventListener("submit", (e) => {
    e.preventDefault();
    if (!S.sel || $("tk-send").disabled) return;
    const o = T.side === "buy" ? { cmd: "order", market: S.sel, side: "buy", krw: num($("tk-krw").value) } : { cmd: "order", market: S.sel, side: "sell", share: T.share };
    if (!ws || ws.readyState !== 1) return ticketSay("터미널과 연결이 끊겨 주문을 보내지 못했습니다.", "err");
    send(o);
    ticketSay("주문을 보냈습니다. 결과는 판단 기록에 남습니다.", "done");
    if (T.side === "buy") $("tk-krw").value = "";
  });
  { const last = localStorage.getItem("argus.lower.v2"); if (last && SUBS[last] && last !== "tiers" && last !== "racct") showLower(last); }

  // ---- real account: balances only, polled; this page has no way to send a real order ----
  const fmtQty = (x) => (x >= 100 ? x.toLocaleString("ko-KR", { maximumFractionDigits: 2 }) : x.toFixed(x >= 1 ? 4 : 8).replace(/0+$/, "").replace(/\.$/, ""));
  const fmtPx = (x) => (x == null ? "--" : x >= 100 ? Math.round(x).toLocaleString("ko-KR") : x.toLocaleString("ko-KR", { maximumFractionDigits: 4 }));
  const wonText = (x) => (x == null ? "--" : Math.round(x).toLocaleString("ko-KR") + "원");
  function drawRealAccount(a) {
    const box = $("racct");
    box.hidden = !a || !a.linked;
    $("tab-racct").hidden = box.hidden;
    if (box.hidden && !$("view-racct").hidden) showLower("account");
    if (box.hidden) return;
    const stale = a.ts == null || Date.now() - a.ts > 60000;
    $("ra-age").textContent = a.ts == null ? "조회 전" : stale ? Math.round((Date.now() - a.ts) / 1000) + "초 전 값" : "방금 조회";
    $("ra-age").classList.toggle("warn", stale);
    $("ra-err").hidden = !a.error;
    $("ra-err").textContent = a.error ? "조회 실패: " + a.error : "";
    if (a.ts == null) return;
    $("ra-total").textContent = wonText(a.total) + (a.unpriced.length ? " +" : "");
    $("ra-krw").textContent = wonText(a.krw);
    const tb = $("ra-coins");
    tb.textContent = "";
    if (!a.coins.length) {
      const td = tb.insertRow().insertCell();
      td.colSpan = 5; td.className = "none"; td.textContent = "보유 코인 없음.";
    }
    for (const c of a.coins) {
      const tr = tb.insertRow();
      const cell = (t, k) => { const td = tr.insertCell(); td.textContent = t; if (k) td.className = k; };
      cell(c.currency, "l");
      cell(fmtQty(c.qty), "num");
      cell(fmtPx(c.avg_px), "num");
      cell(c.value == null ? "원화 시세 없음" : wonText(c.value), "num");
      cell(pct(c.ret), "num " + pnl(c.ret));
    }
  }
  function loadRealAccount() {
    fetch(API + "/accounts/upbit").then((r) => r.json()).then(drawRealAccount).catch(() => {});
    fetch(API + "/accounts/bybit").then((r) => r.json()).then((b) => {
      $("ra-bybit-row").hidden = !b.linked;
      if (!b.linked) return;
      $("ra-bybit").textContent = b.total_equity == null ? "조회 실패" : "$" + b.total_equity.toLocaleString("en-US", { maximumFractionDigits: 2 });
      $("ra-bybit").title = b.error || "USD 총 평가, 조회 전용";
      $("ra-bybit").classList.toggle("warn", !!b.error);
    }).catch(() => {});
  }
  loadRealAccount();
  setInterval(loadRealAccount, 15000);

  // ---------- log and blotter ----------
  const KIND = { ENTRY: "진입", EXIT: "매도", ORDER: "주문", CANCEL: "취소", REJECT: "거절", RISK: "위험", WARN: "경고", INFO: "안내" };
  function logRow(l) {
    const r = document.createElement("div");
    r.className = "lg " + l.kind;
    let extra = "";
    if (l.kind === "ENTRY") extra = `<small>${wonPx(l.px)}원 × ${qty(l.qty)} = ${krw(l.value)}원, 수수료 ${krw(l.fee)}원</small>`;
    if (l.kind === "EXIT") extra = `<small>${wonPx(l.px)}원, 손익 <b class="${pnl(l.pnl)}">${signed(l.pnl)}원 (${pct(l.ret)})</b>, 수수료 ${krw(l.fee)}원</small>`;
    r.innerHTML = `<span class="t">${clock(l.ts, "Asia/Seoul")}</span><span class="k ${l.kind}">${KIND[l.kind] || l.kind}</span><span class="m">${(l.market || "").replace("KRW-", "")}</span><span class="x"></span>`;
    r.lastChild.textContent = l.text;
    r.lastChild.insertAdjacentHTML("beforeend", extra);
    return r;
  }
  function addLogs(ls, reset) {
    const host = $("log");
    if (reset) host.replaceChildren();
    const con = $("console-list");          // the same lines in the console drawer, which every view can open
    if (reset) con.replaceChildren();
    for (const l of ls) { host.prepend(logRow(l)); con.prepend(logRow(l)); }
    while (host.children.length > 300) host.lastChild.remove();
    while (con.children.length > 300) con.lastChild.remove();
    $("console-n").textContent = con.children.length ? con.children.length + "건" : "기록 없음";
  }
  // A holding time in the largest two units that matter: seconds for a scalp, days and hours for the daily rule.
  function holdText(s) {
    if (s < 60) return s + "초";
    if (s < 3600) return Math.floor(s / 60) + "분 " + (s % 60) + "초";
    if (s < 86400) return Math.floor(s / 3600) + "시간 " + Math.floor(s % 3600 / 60) + "분";
    return Math.floor(s / 86400) + "일 " + Math.floor(s % 86400 / 3600) + "시간";
  }
  // The exit reason as a noun; the full sentence with its figures is the cell's title.
  const WHY = [[/^수동|전량/, "수동 매도"], [/결합 점수/, "점수 하락"], [/익절/, "익절"], [/손절/, "손절"], [/보유 시간/, "보유 시간"], [/불균형/, "호가 반전"], [/지정가/, "지정가"]];
  function blotterRow(t) {
    const r = document.createElement("tr");
    const hold = Math.round((t.exit_ts - t.entry_ts) / 1000);
    const day = new Date(t.exit_ts + KST * 1000).toISOString().slice(5, 10);      // the list runs over more than one day
    r.innerHTML = `<td title="${day} ${clock(t.exit_ts, "Asia/Seoul")}">${day} ${clock(t.exit_ts, "Asia/Seoul").slice(0, 5)}</td><td>${t.market.replace("KRW-", "")}</td><td>${qty(t.qty)}</td><td>${wonPx(t.entry_px)}</td><td>${wonPx(t.exit_px)}</td><td>${holdText(hold)}</td><td>${krw(t.fees)}</td><td class="${pnl(t.pnl)}">${signed(t.pnl)}</td><td class="${pnl(t.ret)}">${pct(t.ret)}</td><td class="l"></td>`;
    r.lastChild.textContent = (WHY.find(([re]) => re.test(t.exit_reason)) || [0, t.exit_reason])[1];
    r.lastChild.title = t.exit_reason;      // the cell is cut to the panel's width; the full reason is one hover away
    r.lastChild.classList.add("why");
    r.title = `보유 ${holdText(hold)}, 수수료 ${krw(t.fees)}원`;      // the two columns a narrow panel leaves out
    return r;
  }
  function addTrades(ts, reset) {
    const host = $("blotter");
    if (reset) host.replaceChildren();
    for (const t of ts) host.prepend(blotterRow(t));
    $("blotter-empty").hidden = host.children.length > 0;
  }

  // ---------- account, status ----------
  function drawHoldings(positions) {
    // The strip under the chart: every holding with its open result, on screen whatever tab or market is showing.
    const held = positions.filter((p) => p.qty > 0);
    $("hold").replaceChildren(...(held.length ? held.map((p) => {
      const b = document.createElement("button"), name = document.createElement("b"), v = document.createElement("span"), code = p.market.replace("KRW-", "");
      b.type = "button"; b.className = "hold-i"; b.disabled = !S.markets.includes(p.market);
      b.setAttribute("aria-label", `${code} 평가손익 ${signed(p.value - p.qty * p.avg_cost)}원, 차트 보기`);
      b.onclick = () => select(p.market);
      name.textContent = code;
      v.className = "num " + pnl(p.ret); v.textContent = `${signed(p.value - p.qty * p.avg_cost)}원 (${pct(p.ret)})`;
      b.append(name, v);
      return b;
    }) : [Object.assign(document.createElement("span"), { className: "hold-none", textContent: "없음" })]));
  }
  function drawAccount() {
    drawLevels();
    drawPosition();
    drawTicket();
    const a = S.account;
    if (!a) return;
    // A held market is marked on its tab, so a position stays visible whichever market or view is open.
    const held = new Set(a.positions.map((x) => x.market));
    for (const b of $("tabs").children) {
      b.classList.toggle("held", held.has(b.dataset.m));
      b.title = b.dataset.m + ", 업비트 현물, 전일 종가 대비" + (held.has(b.dataset.m) ? ", 보유 중" : "");
    }
    $("a-equity").textContent = krw(a.equity) + "원";
    // the strip in the top bar: equity, today and since the start, each as won and percent
    const amount = (el, won, ratio) => {
      el.textContent = (won > 0 ? "+" : "") + krw(won);
      const s = document.createElement("small"); s.textContent = pct(ratio); el.append(s);
      el.className = "num " + pnl(won);
    };
    $("p-equity").textContent = krw(a.equity);
    amount($("p-day"), a.equity - a.equity / (1 + a.risk.day_pnl), a.risk.day_pnl);
    amount($("p-total"), a.equity - a.seed, a.equity / a.seed - 1);
    setNum($("a-ret"), pct(a.ret), a.ret, pnl);
    $("a-seed").textContent = krw(a.seed);
    $("a-cash").textContent = krw(a.cash);
    $("a-pos").textContent = krw(a.position_value);
    setNum($("a-unreal"), signed(a.unrealized), a.unrealized, pnl);
    setNum($("a-real"), signed(a.realized), a.realized, pnl);
    $("a-fees").textContent = krw(a.fees);
    $("a-trades").textContent = a.trades;
    $("a-win").textContent = a.win_rate == null ? "--" : (a.win_rate * 100).toFixed(0) + "%";
    drawHoldings(a.positions);
    const body = $("pos");
    if (!a.positions.length) body.innerHTML = '<tr><td class="none" colspan="5">보유 종목 없음</td></tr>';
    else body.innerHTML = a.positions.map((p) => `<tr><td>${p.market.replace("KRW-", "")}</td><td>${qty(p.qty)}</td><td>${wonPx(p.avg_cost)}</td><td>${krw(p.value)}</td><td class="${pnl(p.ret)}">${pct(p.ret)}</td></tr>`).join("");
    const r = a.risk;
    setNum($("r-day"), pct(r.day_pnl), r.day_pnl, pnl);
    $("r-daylim").textContent = "-" + (r.daily_loss * 100).toFixed(1) + "%";
    $("r-hour").textContent = r.entries_hour + " / " + r.max_trades_per_hour;
    $("r-frac").textContent = (r.position_frac * 100).toFixed(0) + "%";
    $("r-listed").textContent = r.min_listed_days == null ? "--" : r.min_listed_days + "일 이내";
    const kill = $("btn-kill");
    kill.setAttribute("aria-pressed", r.kill);
    if (!ARMED.has(kill)) kill.innerHTML = (r.kill ? "정지 중 (해제)" : "비상 정지") + " <kbd>K</kbd>";
  }

  const cut = () => !ws || ws.readyState !== 1;
  function drawStatus() {
    const s = S.status;
    if (!s) {      // the page opened while the engine was down: there is no status to draw yet
      const b = $("banner");
      if (ws && ws.readyState === 3) { b.hidden = false; b.className = "banner bad"; b.textContent = "ARGUS 엔진과 연결이 끊겼습니다. 엔진이 실행 중인지 확인하세요. 자동으로 다시 연결합니다."; }
      return;
    }
    const live = s.connected && Date.now() - S.lastMsg < 3000;
    $("st-conn").firstChild.className = "dot " + (live ? "ok" : "bad");
    $("st-conn-t").textContent = live ? "정상" : s.connected ? "지연" : "끊김";
    // The perpetual comes from another exchange: while the order screen shows one, its own state stands beside the spot feed's.
    const asks = perp() && document.body.dataset.view === "trade", age = Date.now() - V.at;
    $("st-bybit").hidden = !asks;
    if (asks) {
      $("st-bybit-d").className = "dot " + (age < 5000 ? "ok" : "bad");
      $("st-bybit-t").textContent = age < 5000 ? "정상" : `${Math.round(age / 1000)}초 전`;
    }
    const lag = $("st-lag");
    lag.textContent = s.lag_ms == null ? "--" : Math.round(s.lag_ms) + " ms";
    // A negative lag is impossible: it means this PC's clock runs behind the exchange.
    lag.className = "num" + (s.lag_ms < -100 ? " warn" : "");
    lag.parentElement.title = s.lag_ms < -100
      ? "음수 지연은 이 PC 시계가 거래소보다 늦다는 뜻입니다. NTP 보정이 아직 적용되지 않았습니다."
      : s.clock_offset_ms == null
        ? "거래소 시각과 이 PC 수신 시각의 차이입니다. NTP 측정 전이라 PC 시계 오차가 포함됩니다."
        : "거래소 시각과 수신 시각의 차이입니다. PC 시계를 NTP 기준으로 " + s.clock_offset_ms + " ms 보정했습니다.";
    if (s.live && $("mode").textContent !== "실거래") {
      $("mode").textContent = "실거래"; $("mode").classList.add("real");
      $("mode").title = "실제 주문이 거래소로 전송됩니다.";
      document.body.classList.add("real");
      $("acct-ttl").textContent = "실거래 계좌";
      $("ft-note").textContent = "실거래: 실제 주문이 전송됩니다";
      titled();
    }
    $("st-rate").textContent = s.msgs_per_s + " /초";
    $("st-rec").textContent = s.recording ? "저장 중" : "꺼짐";
    const auto = $("btn-auto");
    auto.setAttribute("aria-pressed", s.auto);
    if (!ARMED.has(auto)) auto.innerHTML = "현물 자동 진입 <b>" + (s.auto ? "켜짐" : "꺼짐") + "</b> <kbd>A</kbd>";
    const late = perp() ? 5 : 3, stale = perp() ? Date.now() - V.at > late * 1000 : s.stale.includes(S.sel);
    document.body.classList.toggle("stale", stale || !live);
    const b = $("banner");
    const kill = S.account && S.account.risk.kill;
    if (cut()) { b.hidden = false; b.className = "banner bad"; b.textContent = "ARGUS 엔진과 연결이 끊겼습니다. 비상 정지와 주문을 보낼 수 없습니다. 자동으로 다시 연결합니다."; }
    else if (!s.connected) { b.hidden = false; b.className = "banner bad"; b.textContent = "업비트 시세 연결이 끊겼습니다. 자동으로 다시 연결하는 중이며, 그동안 현물 신규 진입은 일어나지 않습니다. 수동 선물 주문은 가능합니다."; }
    else if (stale) { b.hidden = false; b.className = "banner warn"; b.textContent = code() + " 호가가 " + late + "초 넘게 갱신되지 않았습니다. 화면의 호가는 마지막으로 받은 값입니다."; }
    else if (kill) { b.hidden = false; b.className = "banner warn"; b.textContent = "비상 정지 중: 현물과 수동 선물의 신규 진입 차단. 현물 매도 규칙과 배율별 선물 장부는 계속 작동합니다."; }
    else b.hidden = true;
  }

  function drawHeader() {
    const t = quote();
    $("ch-code").textContent = code();
    const mark = $("ch-logo"), src = `${API}/market/logo?symbol=${S.sel.slice(4)}`;
    if (mark.dataset.src !== src) { mark.dataset.src = src; mark.classList.remove("none"); mark.onerror = () => mark.classList.add("none"); mark.src = src; }
    $("book-code").textContent = code();
    $("tape-code").textContent = code();
    setNum($("ch-px"), px(t.price), t.chg);
    $("ch-px").classList.add("px");
    // A changed number that does not move is easy to miss, so the last price flashes in its direction.
    const was = S.lastPx[code()];
    if (was != null && t.price != null && t.price !== was) {
      const el = $("ch-px");
      el.classList.add(t.price > was ? "tick-up" : "tick-down");
      setTimeout(() => el.classList.remove("tick-up", "tick-down"), 500);
    }
    if (t.price != null) S.lastPx[code()] = t.price;
    setNum($("ch-chg"), t.chg == null ? "--" : (perp() ? "24시간 " : "전일 ") + pct(t.chg) + "  " + (!perp() && t.price >= 100 ? signed(t.chg_abs) : (t.chg_abs > 0 ? "+" : "") + (perp() ? px(t.chg_abs) : (t.chg_abs || 0).toFixed(t.price >= 1 ? 2 : 4))), t.chg);
    $("ch-stats").textContent = !t.high ? "" : `고 ${px(t.high)}  저 ${px(t.low)}  대금 ` + (perp() ? `$${V.d.value_24h >= 1e9 ? (V.d.value_24h / 1e9).toFixed(2) + "B" : (V.d.value_24h / 1e6).toFixed(1) + "M"}` : `${(t.val24 / 1e8).toFixed(0)}억`);
    for (const el of document.querySelectorAll(".tab")) {
      const k = S.tickers[el.dataset.m] || {};
      el.querySelector(".p").textContent = wonPx(k.price);
      el.querySelector(".p").className = "p num " + cls(k.chg);
      el.querySelector(".c").textContent = pct(k.chg);
      el.querySelector(".c").className = "c num " + cls(k.chg);
      el.setAttribute("aria-selected", el.dataset.m === S.sel);
    }
  }

  // The tab strip scrolls when the markets do not fit. A button appears on each side that hides tabs.
  function tabsNav() {
    const t = $("tabs"), left = t.scrollLeft > 1, right = t.scrollLeft + t.clientWidth < t.scrollWidth - 1;
    t.classList.toggle("more-l", left); t.classList.toggle("more-r", right);
    $("tabs-prev").hidden = !left; $("tabs-next").hidden = !right;
  }
  // The chart and the heatmap can show a coin other than the one selected for orders. The strip then marks what is on screen.
  const SHOWN = {};
  function markShown() {
    const m = SHOWN[document.body.dataset.view];
    document.body.classList.toggle("other-coin", m !== undefined && m !== S.sel);
    for (const el of document.querySelectorAll("#tabs .tab")) el.classList.toggle("shown", el.dataset.m === m);
  }
  addEventListener("argus:shown", (e) => { SHOWN[e.detail.view] = e.detail.market; markShown(); });
  const titled = () => { document.title = `${S.view ? S.view + " - " : ""}ARGUS 터미널 (${S.status && S.status.live ? "실거래" : "모의투자"})`; };
  function tabIntoView() {
    const el = $("tabs").querySelector('[aria-selected="true"]'), t = $("tabs");
    if (el) {
      const a = el.getBoundingClientRect(), b = t.getBoundingClientRect();
      if (a.left < b.left) t.scrollLeft -= b.left - a.left + 24;
      else if (a.right > b.right) t.scrollLeft += a.right - b.right + 24;
    }
    tabsNav();
  }
  $("tabs-prev").onclick = () => { $("tabs").scrollLeft -= $("tabs").clientWidth * 0.8; tabsNav(); };
  $("tabs-next").onclick = () => { $("tabs").scrollLeft += $("tabs").clientWidth * 0.8; tabsNav(); };
  $("tabs").addEventListener("scroll", tabsNav, { passive: true });
  $("tabs").addEventListener("wheel", (e) => { if (!e.deltaX && e.deltaY) { $("tabs").scrollLeft += e.deltaY; e.preventDefault(); } }, { passive: false });
  addEventListener("resize", tabsNav);

  function select(m, auto = false) {      // auto: the server's first message chose it, not the user
    if (!S.markets.includes(m)) return;
    if (m !== S.sel) V.pos = V.est = null;
    S.sel = m;
    delete S.lastPx[m];
    venueKey = ""; venue(); readPerp();
    drawFlow(); drawStatus(); drawTicket(); drawContext();
    $("tk-lift").textContent = "--"; $("tk-lift").className = "num"; drawLift();
    chart.timeScale().scrollToRealTime();
    tabIntoView();
    dispatchEvent(Object.assign(new CustomEvent("argus:selected", { detail: m }), { auto }));
    markShown();
  }

  // ---------- socket ----------
  let ws, retry = 500;
  // Every command goes through here. A command the socket did not take is said out loud, the emergency stop above all: nothing is kept for later.
  const send = (o) => {
    if (ws && ws.readyState === 1) { ws.send(JSON.stringify(o)); return true; }
    say(`${o.cmd === "kill" ? "비상 정지" : "명령"} 전송 실패: 엔진 연결 끊김. 연결된 뒤 다시 실행하세요.`, "err");
    return false;
  };
  // A view outside this file sends its command through here and reads back whether the socket took it.
  addEventListener("argus:send", (e) => { if (ws && ws.readyState === 1) { ws.send(JSON.stringify(e.detail.msg)); e.detail.sent = true; } });
  function connect() {
    ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws");
    ws.onopen = () => { retry = 500; };
    ws.onclose = () => {
      document.body.classList.add("stale");
      drawStatus();
      setTimeout(connect, retry); retry = Math.min(retry * 2, 8000);
    };
    ws.onmessage = (ev) => {
      const m = JSON.parse(ev.data);
      S.lastMsg = Date.now();
      if (m.t === "init") return init(m);
      tick(m);
    };
  }

  function init(m) {
    Object.assign(S, { markets: m.markets, fee: m.fee, strategy: m.strategy, books: m.books, tickers: m.tickers,
      candles: m.candles, trades: m.trades, logs: m.logs, blotter: m.blotter, account: m.account, status: m.status });
    for (const c of Object.keys(m.books || {})) S.bookAt[c] = Date.now();
    $("tabs").classList.toggle("many", m.markets.length > 4);   // with many markets only the selected tab shows its price
    $("tabs").replaceChildren(...m.markets.map((code, i) => {
      const b = document.createElement("button");
      b.className = "tab"; b.dataset.m = code; b.setAttribute("role", "tab");
      b.title = code;
      b.innerHTML = `<span class="code">${code.replace(/^KRW-/, "")}</span><span class="p num">--</span><span class="c num">--</span><kbd>${i + 1}</kbd>`;
      b.onclick = () => select(code);
      return b;
    }));
    markShown();
    requestAnimationFrame(tabIntoView);
    const p = m.strategy.params;
    $("s-name").textContent = m.strategy.name;
    $("s-status").textContent = m.strategy.status;
    if (m.strategy.trend) {
      $("l-imb").textContent = m.strategy.combo ? "결합 점수" : `${p.ma_days}일선 대비`;
      $("l-flow").textContent = "신호";
      $("l-cost").textContent = "왕복 비용";
      $("l-tp").textContent = "기준일";
      $("imb-th").hidden = true;
    } else if (m.strategy.passive) {
      $("l-imb").textContent = "스프레드 (매수 호가 대비)";
      $("l-flow").textContent = "대기 주문";
      $("l-cost").textContent = "왕복 수수료";
      $("l-tp").textContent = "주문 유지 시간";
      $("f-tp").textContent = `매수 ${p.entry_wait_s}초 / 매도 ${p.exit_wait_s}초`;
      $("imb-th").hidden = true;
    } else {
      $("f-tp").textContent = `+${(p.tp * 100).toFixed(2)}% / -${(p.sl * 100).toFixed(2)}%`;
    }
    $("acct-fee").textContent = `수수료 편도 ${(m.fee * 100).toFixed(2)}%`;
    $("ft-fee").textContent = `편도 ${(m.fee * 100).toFixed(2)}%`;
    if (!m.strategy.passive && !m.strategy.trend) $("imb-th").style.left = ((1 + p.imb_enter) / 2 * 100) + "%";
    addLogs(m.logs, true);
    addTrades(m.blotter, true);
    eqBase = m.account.seed;
    eqLine.setData(m.equity.map(([t, v]) => ({ time: t + KST, value: v })));
    eqChart.timeScale().fitContent();
    drawAccount();
    S.added = m.added || [];
    for (const code of watchStore()) if (!m.markets.includes(code) && !asked.has(code)) { asked.add(code); send({ cmd: "watch", market: code }); }
    const want = pendingSel && m.markets.includes(pendingSel) ? pendingSel : S.sel;
    const chosen = !!want && want === pendingSel;
    if (chosen) pendingSel = null;
    select(want && m.markets.includes(want) ? want : m.markets[0], !chosen);
    dispatchEvent(new CustomEvent("argus:markets", { detail: { markets: m.markets, added: S.added } }));
  }

  // ---------- watch list: markets added from the pair search ----------
  // The server forgets added markets when it restarts, so the page keeps the list and asks again once per load.
  // Until 2027-01-02 this list shared its key with the favourites and alerts; a list still found there is taken over.
  const WATCH_KEY = "argus.markets.v1", asked = new Set();
  let pendingSel = null;
  function watchStore(next) {
    if (next) { try { localStorage.setItem(WATCH_KEY, JSON.stringify(next)); } catch { /* private mode */ } return next; }
    try { const v = JSON.parse(localStorage.getItem(WATCH_KEY) || localStorage.getItem("argus.watch.v1")); return Array.isArray(v) ? v.filter((c) => /^KRW-[A-Z0-9]{1,12}$/.test(c)) : []; } catch { return []; }
  }
  addEventListener("argus:open", (e) => {
    const code = String(e.detail || "");
    if (S.markets.includes(code)) return select(code);
    pendingSel = code;
    watchStore([...new Set([...watchStore(), code])]);
    asked.add(code);
    send({ cmd: "watch", market: code });
  });
  addEventListener("argus:unwatch", (e) => {
    const code = String(e.detail || "");
    watchStore(watchStore().filter((c) => c !== code));
    send({ cmd: "unwatch", market: code });
  });

  function tick(m) {
    S.status = m.status; S.account = m.account;
    if (m.tickers) Object.assign(S.tickers, m.tickers);
    if (m.books) { Object.assign(S.books, m.books); for (const c of Object.keys(m.books)) S.bookAt[c] = Date.now(); }
    if (m.trades) for (const [c, ts] of Object.entries(m.trades)) {
      (S.trades[c] = S.trades[c] || []).push(...ts);
      if (S.trades[c].length > 400) S.trades[c].splice(0, S.trades[c].length - 400);
      if (c === S.sel && !perp()) drawTape(ts);
    }
    if (m.candles) for (const [c, k] of Object.entries(m.candles)) {
      const cs = (S.candles[c] = S.candles[c] || []);
      if (cs.length && cs[cs.length - 1].time === k.time) cs[cs.length - 1] = k; else cs.push(k);
      if (c === S.sel && !perp()) { if (U.unit === "1") { candle.update(bar(k)); volume.update(vbar(k)); } else followLive(k); }
    }
    if (m.logs) {
      S.logs.push(...m.logs);
      addLogs(m.logs);
      const done = m.logs.filter((l) => l.kind === "EXIT" && l.trade).map((l) => l.trade);
      if (done.length) addTrades(done);
      if (m.logs.some((l) => l.kind === "ENTRY" || l.kind === "EXIT")) drawMarkers();
    }
    if (m.eq) { eqLine.update({ time: m.eq[0] + KST, value: m.eq[1] }); eqChart.timeScale().fitContent(); }
    if (m.books && m.books[S.sel]) {
      const b = S.books[S.sel];
      if (!perp()) drawBook(); else if (b.a.length && b.b.length) {
        const d = (S.strategy && S.strategy.params.depth) || 5, sum = (x) => x.slice(0, d).reduce((s, l) => s + l[1], 0), sa = sum(b.a), sb = sum(b.b);
        drawSignal(b.a[0][0], b.b[0][0], sa + sb > 0 ? (sb - sa) / (sb + sa) : 0);
      }
      drawTicket();
    }
    if (m.tickers) drawHeader();
    drawAccount(); drawStatus();
  }

  // ---------- controls ----------
  const autoCmd = () => ({ cmd: "auto", on: !(S.status && S.status.auto) }), killed = () => !!(S.account && S.account.risk.kill);
  // The first press says what the second will do and keeps that command for three seconds. Only the stop itself goes out at once.
  function pressTwice(b, text, cmd, restore) {
    const held = ARMED.get(b);
    const end = () => { ARMED.delete(b); b.classList.remove("confirm"); restore(); };
    if (held) { end(); send(held); return; }
    ARMED.set(b, cmd); b.classList.add("confirm"); b.textContent = text;
    setTimeout(() => { if (ARMED.get(b) === cmd) end(); }, 3000);
  }
  $("btn-auto").onclick = (e) => pressTwice(e.currentTarget, `한 번 더 눌러 ${autoCmd().on ? "켜기" : "끄기"}`, autoCmd(), drawStatus);
  $("btn-kill").onclick = (e) => {
    const b = e.currentTarget;
    if (killed()) return pressTwice(b, "한 번 더 눌러 해제", { cmd: "kill", on: false }, drawAccount);
    ARMED.delete(b); b.classList.remove("confirm"); send({ cmd: "kill", on: true });
  };
  $("btn-flat").onclick = (e) => { const b = e.currentTarget; pressTwice(b, "한 번 더 눌러 매도", { cmd: "flatten" }, () => { b.textContent = "현물 전량 매도"; }); };
  // Folded lists in the strategy panel open where they were left.
  for (const id of ["votes-h", "ctx-h"]) {
    const d = $(id);
    try { d.open = localStorage.getItem("argus.fold." + id) === "1"; } catch { /* private mode: closed */ }
    d.addEventListener("toggle", () => { try { localStorage.setItem("argus.fold." + id, d.open ? "1" : "0"); } catch { /* the choice lasts for this page only */ } });
  }
  // ---------- command line ----------
  // Every control is also a typed command, so the keyboard alone runs the terminal.
  const LOWER = { tiers: "tiers", "배율": "tiers", account: "account", "계좌": "account", decisions: "log", "기록": "log", trades: "blotter", "거래": "blotter", perp: "perp", "선물": "perp" };
  const VIEW_WORDS = { trade: "trade", "주문": "trade", multi: "multi", "멀티": "multi", depth: "depth", "히트맵": "depth", analysis: "analysis", "분석": "analysis", "차트": "analysis", "패턴": "watch", "시스템": "system", "호가 히트맵": "depth",
    watch: "watch", "감시": "watch", market: "market", "시세": "market", derivs: "derivs", "파생": "derivs", review: "review", research: "review", "검증": "review", system: "system", "점검": "system", ready: "system", "준비": "system" };
  const WORDS = ["auto on", "auto off", "kill", "kill off", "flat", "order", "tiers", "trades", "research", "ready", "perp", "long", "short", "close", "stop", "target", "log", "help",
    "trade", "multi", "depth", "analysis", "watch", "market", "derivs", "review", "system"];
  const toggleConsole = (on) => { const c = $("console"); c.hidden = on === undefined ? !c.hidden : !on; return !c.hidden; };
  // A message goes away by itself, so an old answer is never read as the current state. A lost connection keeps its own red banner.
  let sayOff = 0;
  const say = (text, kind, ms = 10000) => {
    const o = $("cmd-out"); o.textContent = text; o.className = "out " + (kind || "");
    clearTimeout(sayOff); if (text) sayOff = setTimeout(() => say(""), ms);
  };
  const toggleHelp = (on) => {
    const h = $("help"), was = !h.hidden; h.hidden = on === undefined ? was : !on;
    $("help-open").setAttribute("aria-expanded", String(!h.hidden));
    if (was && h.hidden) { say(""); if (h.contains(document.activeElement)) $("help-open").focus(); }
  };
  $("help-open").onclick = () => toggleHelp();
  $("help-close").onclick = () => toggleHelp(false);
  addEventListener("argus:view", (e) => { S.view = e.detail; titled(); say(""); again = { text: "", until: 0 }; markShown(); });
  const findMarket = (w) => {
    if (/^[1-9]$/.test(w)) return S.markets[+w - 1];
    const u = w.toUpperCase();
    return S.markets.find((m) => m === u || m === "KRW-" + u) || S.markets.find((m) => m.replace("KRW-", "").startsWith(u));
  };
  const candidates = (text) => {
    const t = text.trim().toLowerCase();
    if (!t || WORDS.includes(t)) return [];      // a whole command is never completed into another one: kill is not kill off
    const codes = S.markets.map((m) => m.replace("KRW-", "").toLowerCase());
    return [...WORDS, ...codes].filter((w) => w.startsWith(t) && w !== t).slice(0, 6);
  };
  let again = { text: "", until: 0 };      // a command waiting to be typed a second time
  function run(text) {
    const t = text.trim().toLowerCase().replace(/\s+/g, " ");
    if (!t) return;
    if (t !== again.text) again = { text: "", until: 0 };
    const sure = (what) => {
      const ok = again.text === t && Date.now() < again.until;
      again = ok ? { text: "", until: 0 } : { text: t, until: Date.now() + 5000 };
      if (!ok) say(`${what} 실행하려면 5초 안에 한 번 더 입력하세요: ${t}`, "err", 5000);
      return ok;
    };
    if (t === "help" || t === "?") { toggleHelp(true); return say("도움말을 열었습니다. Esc로 닫습니다."); }
    if (t === "auto on" || t === "auto off") { if (!sure(`현물 자동 진입을 ${t === "auto on" ? "켭" : "끕"}니다.`) || !send({ cmd: "auto", on: t === "auto on" })) return; return say("현물 자동 진입 " + (t === "auto on" ? "켜기" : "끄기") + " 요청을 보냈습니다.", "done"); }
    if (t === "kill" || t === "kill on" || t === "kill off") {
      if (t === "kill off" && !sure("비상 정지를 해제합니다.")) return;
      if (!send({ cmd: "kill", on: t !== "kill off" })) return;
      return say(t === "kill off" ? "비상 정지 해제 요청을 보냈습니다." : "비상 정지 요청을 보냈습니다. 현물과 수동 선물의 신규 진입이 막힙니다.", "done");
    }
    if (t === "flat") {
      if (!sure("현물 보유분을 모두 팝니다.")) return;
      if (!send({ cmd: "flatten" })) return;
      return say("현물 전량 매도 요청을 보냈습니다.", "done");
    }
    if (t === "log" || t === "로그") return say(toggleConsole() ? "로그를 열었습니다. log를 다시 입력하거나 L로 닫습니다." : "로그를 닫았습니다.", "done");
    if (VIEW_WORDS[t]) { dispatchEvent(new CustomEvent("argus:go", { detail: VIEW_WORDS[t] })); return say("화면 이동: " + t, "done"); }
    if (t === "order" || t === "주문창") { $($("view-order").hidden ? "pp-margin" : "tk-krw").focus(); return say("주문 창으로 이동했습니다.", "done"); }
    // Paper orders for perpetuals: "long 500 5" posts 500 USDT of margin at 5x on the contract of the market shown; "close btc" closes one.
    const po = t.match(/^(long|short|롱|숏) ([0-9]+(?:\.[0-9]+)?) ([0-9]+)x?$/), pc = t.match(/^close ([a-z0-9]+)(?: ([1-9][0-9]?|100)%?)?$/);
    if (po || pc) {
      if (!ws || ws.readyState !== 1) return say("터미널과 연결이 끊겨 주문을 보내지 못했습니다.", "err");
      if (po && !S.sel) return say("종목을 먼저 고르세요.", "err");
      const symbol = po ? perpOf(S.sel) : contractOf(pc[1].toUpperCase().replace(/USDT$/, ""));
      if (pc && !sure(`${symbol} 선물 모의 포지션을 ${pc[2] ? pc[2] + "%" : "모두"} 종료합니다.`)) return;
      if (po && !sure(`${symbol} ${po[1] === "long" || po[1] === "롱" ? "롱" : "숏"}, 증거금 ${Number(po[2])} USDT, ${Number(po[3])}배 선물 모의 주문입니다.`)) return;
      send(po ? { cmd: "perp_order", symbol, side: po[1] === "long" || po[1] === "롱" ? "long" : "short", margin: Number(po[2]), leverage: Number(po[3]) } : { cmd: "perp_close", symbol, share: pc[2] ? Number(pc[2]) / 100 : 1 });
      showLower("perp");
      return say(`${symbol} 선물 모의 ${po ? "주문을" : "종료 요청을"} 보냈습니다. 결과는 수동 선물 탭에 나옵니다.`, "done");
    }
    const pl = t.match(/^(stop|target|손절|목표) ([a-z0-9]+) ([0-9]+(?:\.[0-9]+)?|off)$/);
    if (pl) {
      if (!ws || ws.readyState !== 1) return say("터미널과 연결이 끊겨 보내지 못했습니다.", "err");
      const symbol = contractOf(pl[2].toUpperCase().replace(/USDT$/, "")), key = pl[1] === "stop" || pl[1] === "손절" ? "stop" : "target";
      send({ cmd: "perp_levels", symbol, [key]: pl[3] === "off" ? null : Number(pl[3]) });
      showLower("perp");
      return say(`${symbol} ${key === "stop" ? "손절가" : "목표가"} ${pl[3] === "off" ? "해제" : pl[3]} 요청을 보냈습니다. 결과는 수동 선물 탭에 나옵니다.`, "done");
    }
    const half = t.match(/^(stop|target|손절|목표)( .*)?$/);
    if (half) return say(`예: ${half[1]} btc ${half[1] === "stop" || half[1] === "손절" ? "46000" : "50000"}, 해제는 ${half[1]} btc off`, "err");
    if (t === "long" || t === "short" || t === "close") return say(t === "close" ? "예: close btc" : `예: ${t} 500 5 (증거금 500 USDT, 5배)`, "err");
    if (LOWER[t]) { showLower(LOWER[t]); return say("아래 표: " + $("tab-" + LOWER[t]).textContent.trim(), "done"); }
    const m = findMarket(t);
    if (m) { select(m); return say(m, "done"); }
    const near = candidates(t.slice(0, 2));
    say("'" + text.trim() + "'은(는) 없는 명령입니다." + (near.length ? " 비슷한 명령: " + near.join(", ") + "." : "") + " help로 전체 목록을 봅니다.", "err");
  }
  const cmd = $("cmd"), hist = [];
  let histAt = 0;
  const suggest = () => {
    const c = candidates(cmd.value), host = $("cmd-sug");
    host.textContent = "";
    if (!c.length) return;
    host.append("Tab: ");
    c.forEach((w, i) => { const b = document.createElement(i ? "span" : "b"); b.textContent = w + (i < c.length - 1 ? "  " : ""); host.append(b); });
  };
  cmd.addEventListener("input", suggest);
  cmd.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      if (cmd.value.trim()) { hist.push(cmd.value.trim()); if (hist.length > 50) hist.shift(); }
      histAt = hist.length;
      run(cmd.value); cmd.value = ""; suggest();
    } else if (e.key === "Tab") {
      const c = candidates(cmd.value);
      if (c.length) { e.preventDefault(); cmd.value = c[0]; suggest(); }
    } else if (e.key === "ArrowUp" && hist.length) {
      e.preventDefault(); histAt = Math.max(0, histAt - 1); cmd.value = hist[histAt]; suggest();
    } else if (e.key === "ArrowDown" && hist.length) {
      e.preventDefault(); histAt = Math.min(hist.length, histAt + 1); cmd.value = hist[histAt] || ""; suggest();
    } else if (e.key === "Escape") {
      if (!$("help").hidden) toggleHelp(false); else { cmd.value = ""; suggest(); cmd.blur(); }
    }
  });
  let armed = { key: "", until: 0 };
  function sureKey(key, text) {
    if (armed.key === key && Date.now() < armed.until) { armed = { key: "", until: 0 }; say(""); return true; }
    armed = { key, until: Date.now() + 3000 };
    say(text, "err"); setTimeout(() => { if (armed.key === key && Date.now() >= armed.until) { armed.key = ""; say(""); } }, 3100);
    return false;
  }
  addEventListener("keydown", (e) => {
    if (e.repeat) return;      // a key held down is one press
    // Typing in a field or a dropdown is not a command: type-ahead in a market list must not reach the halt or auto-entry keys.
    if (e.ctrlKey || e.metaKey || e.altKey || /INPUT|TEXTAREA|SELECT/.test(e.target.tagName) || e.target.isContentEditable) return;
    const k = e.key.toLowerCase();
    if (k >= "1" && k <= "9") select(S.markets[+k - 1]);
    // One press of K stops. Undoing the stop, and either change of auto entry, takes a second press of the key: a stray key must not do it.
    else if (k === "k") { if (!killed() || sureKey("k", "비상 정지를 해제하려면 K를 한 번 더 누르세요.")) send({ cmd: "kill", on: !killed() }); }
    else if (k === "a") { if (sureKey("a", `자동 진입을 ${S.status && S.status.auto ? "끄려면" : "켜려면"} A를 한 번 더 누르세요.`)) send(autoCmd()); }
    else if (k === "l") toggleConsole();
    else if (k === "/" || k === ":") { e.preventDefault(); cmd.focus(); }
    else if (k === "?") toggleHelp();
    else if (k === "escape") toggleHelp(false);
  });
  $("console-close").onclick = () => toggleConsole(false);
  addEventListener("pointerdown", (e) => { if (!$("help").hidden && !$("help").contains(e.target) && !$("help-open").contains(e.target)) toggleHelp(false); });

  setInterval(() => {
    const now = Date.now();
    $("st-kst").textContent = clock(now, "Asia/Seoul");
    $("st-utc").textContent = clock(now, "UTC");
    drawFlow(); drawStatus(); drawAge();
  }, 500);

  connect();
  pollPerp();
})();
