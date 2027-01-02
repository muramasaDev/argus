// Bybit USDT perpetuals, for the screens that show any of them, and how a contract maps to an Upbit won market.
import { getJson } from "./http.js";

let at = -1e9, asked = null, rows = [], got = null, error = null;

/** Every contract, the largest by turnover first. Kept for ten seconds; the last list stays in use when a refresh fails. */
export async function contracts() {
  if (rows.length && performance.now() - at < 10000) return rows;
  asked ??= getJson("/derivs/contracts").then((d) => { rows = d.contracts; at = performance.now(); got = Date.now(); error = null; }).finally(() => { asked = null; });
  try { await asked; } catch (e) { error = e.message; if (!rows.length) throw e; }
  return rows;
}
/** The list as it stands, when it came, and why the last refresh failed (null when it did not). */
export const contractsNow = () => ({ rows, ts: got, error });

// Small coins are listed by the thousand: 1000PEPEUSDT, SHIB1000USDT.
export const coinOf = (symbol) => symbol.replace(/USDT$/, "").replace(/^10{3,}(?=[A-Z])|(?<=[A-Z])10{3,}$/, "");

/** The contract for a won market, or null when Bybit has none. The plain name wins over the by-the-thousand one. */
export function contractFor(market, list) {
  const coin = market.replace(/^KRW-/, ""), plain = coin + "USDT";
  return (list.find((c) => c.symbol === plain) || list.find((c) => coinOf(c.symbol) === coin))?.symbol ?? null;
}

/** The won market for a contract, or null when Upbit has none. */
export function marketFor(symbol, markets) {
  const has = (m) => markets.some((x) => x.market === m), plain = "KRW-" + symbol.replace(/USDT$/, ""), coin = "KRW-" + coinOf(symbol);
  return has(plain) ? plain : has(coin) ? coin : null;
}

/** Five significant digits and at least one decimal: 46,935.1, 1,539.7, 57.680, 0.71690, 0.000021500. */
export const usdtDigits = (px) => (px > 0 ? Math.min(10, Math.max(1, 4 - Math.floor(Math.log10(px)))) : 2);
/** An amount of dollars: $3.80B, $12.4M, $7.1K. */
export const fmtUsd = (x) => (x == null ? "--" : x >= 1e9 ? "$" + (x / 1e9).toFixed(2) + "B" : x >= 1e6 ? "$" + (x / 1e6).toFixed(1) + "M" : x >= 1e3 ? "$" + (x / 1e3).toFixed(1) + "K" : "$" + x.toFixed(0));
export function fmtUsdt(px) {
  if (px == null) return "--";
  const d = usdtDigits(Math.abs(px));
  return px.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
}
