/* What the status box over the order chart shows for one market. Pure: no DOM, so it can be checked without a browser.
   A position's avg_cost includes the buy fee; exits are measured from the entry price before the fee. */
(function (root) {
  "use strict";
  const signed = (n) => (n > 0 ? "+" : "") + Math.round(n).toLocaleString("en-US");
  const pct = (x, d = 2) => (x > 0 ? "+" : "") + (x * 100).toFixed(d) + "%";
  const qty = (x) => x.toFixed(x >= 100 ? 2 : 4);
  const tone = (x) => (x > 0 ? "gain" : x < 0 ? "loss" : "");

  function positionItems(position, market, fee, params, autoOn) {
    if (!position || !(position.qty > 0)) {
      return [["보유", "없음", ""], ["자동 진입", autoOn ? "켜짐" : "꺼짐", ""]];
    }
    const mark = position.value / position.qty;
    const entry = position.avg_cost / (1 + fee);
    const unrealised = position.value - position.qty * position.avg_cost;
    const items = [
      ["보유", qty(position.qty) + " " + market.replace("KRW-", ""), ""],
      ["평단", Math.round(position.avg_cost).toLocaleString("en-US"), ""],
      ["평가손익", `${signed(unrealised)}원 (${pct(position.ret)})`, tone(position.ret)],
    ];
    if (params && params.tp) items.push(["익절까지", pct(entry * (1 + params.tp) / mark - 1), ""]);
    if (params && params.sl) items.push(["손절까지", pct(entry * (1 - params.sl) / mark - 1), ""]);
    return items;
  }

  root.ArgusPosition = { positionItems };
  if (typeof module !== "undefined") module.exports = { positionItems };
})(typeof window !== "undefined" ? window : globalThis);
