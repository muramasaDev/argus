// Watchlist and price alerts. Both live in this browser (localStorage): they survive a reload,
// and an alert is only checked while a terminal page is open.
const KEY = "argus.watch.v1";
const read = () => {
  try { const v = JSON.parse(localStorage.getItem(KEY)); return { fav: v.fav || [], alerts: v.alerts || [] }; }
  catch { return { fav: [], alerts: [] }; }
};
let state = read();
const save = () => { localStorage.setItem(KEY, JSON.stringify(state)); dispatchEvent(new Event("argus:watch")); };

export const isFav = (market) => state.fav.includes(market);
export const favs = () => state.fav.slice();
export function toggleFav(market) {
  state.fav = isFav(market) ? state.fav.filter((m) => m !== market) : [...state.fav, market];
  save();
}

export const alerts = () => state.alerts.slice();
/** An alert fires when the price crosses `price` from the side it was on when the alert was set. */
export function addAlert(market, price, now) {
  if (!(price > 0) || !(now > 0) || price === now) return false;
  state.alerts.push({ id: Date.now() + "-" + state.alerts.length, market, price, up: price > now, hit: null });
  save();
  return true;
}
export function removeAlert(id) { state.alerts = state.alerts.filter((a) => a.id !== id); save(); }

/** Check every waiting alert against the latest prices. Returns the alerts that fired just now. */
export function check(list, ts = Date.now()) {
  const px = new Map(list.map((m) => [m.market, m.price]));
  const fired = [];
  for (const a of state.alerts) {
    const p = px.get(a.market);
    if (a.hit || p == null) continue;
    if (a.up ? p >= a.price : p <= a.price) { a.hit = ts; a.at = p; fired.push(a); }
  }
  if (fired.length) save();
  return fired;
}
