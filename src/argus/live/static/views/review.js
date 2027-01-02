// Strategy review: verdicts of every registered experiment, and the realised result of this terminal's paper trades.
import { getJson } from "./http.js";
import { fmtPrice, fmtPct, pnlClass } from "../shell.js";

let root, timer = null, exps = [], picked = null, tab = "futures", period = "";
const won = (x) => (x == null ? "--" : Math.round(x).toLocaleString("ko-KR") + "원");
const VERDICT_CLASS = { "기각": "muted", "근거 부족": "muted", "데이터 부족": "muted", "판정 없음": "muted", "지속성 지지": "muted" };
const kst = (ms) => new Date(ms + 9 * 3600e3).toISOString().slice(5, 16).replace("T", " ");
const hold = (s) => (s == null ? "--" : s < 90 ? Math.round(s) + "초" : s < 5400 ? Math.round(s / 60) + "분" : (s / 3600).toFixed(1) + "시간");

function stat(label, value, cls = "", note = "") {
  return `<div class="rv-stat"><dt>${label}</dt><dd class="num ${cls}">${value}</dd>${note ? `<span>${note}</span>` : ""}</div>`;
}

function drawExps() {
  const tb = root.querySelector(".rv-exps tbody");
  tb.replaceChildren(...exps.map((e) => {
    const tr = document.createElement("tr");
    tr.tabIndex = 0;
    tr.setAttribute("aria-selected", e.id === picked);
    const counts = Object.entries(e.counts).map(([k, v]) => `${k} ${v}`).join(", ") || "보고서 본문 참조";
    tr.innerHTML = `<td class="l"><b>${e.id}</b></td><td class="l"></td><td class="l muted"></td>`;
    tr.children[1].textContent = e.title || ""; tr.children[1].title = e.title || "";
    tr.children[2].textContent = counts;
    tr.children[0].title = `판정 분포: ${counts}`;      // the column a narrow screen leaves out
    tr.onclick = () => { picked = e.id; drawExps(); drawRows(); };
    tr.onkeydown = (ev) => { if (ev.key === "Enter") tr.onclick(); };
    return tr;
  }));
  const rows = exps.filter((e) => e.covered_share === undefined).flatMap((e) => e.rows);      // a record still being collected (EXP-035) has no verdict to count yet
  const pass = rows.filter((r) => r.verdict === "모의투자 후보").length;      // a supported pattern is not a tradable strategy
  const support = rows.filter((r) => r.verdict === "패턴 지지").length;
  const now = document.getElementById("s-status").textContent.trim();      // the verdict the running strategy carries
  root.querySelector(".rv-sum").innerHTML =
    (now ? `<div title="자동 진입이 쓰는 전략의 과거 시험 판정: ${now}"><dt>현물 전략</dt><dd class="${now === "통과" ? "" : "warn"}">과거 시험 ${now === "통과" ? "통과" : "미통과"}</dd></div>` : "") +
    `<div title="등록한 실험 수"><dt>실험</dt><dd class="num">${exps.length}</dd></div><div><dt>판정</dt><dd class="num">${rows.length}건</dd></div>
     <div><dt>기각</dt><dd class="num">${rows.filter((r) => r.verdict === "기각").length}</dd></div>
     <div title="패턴 지지: 예측 연구에서 지지된 판정. 매매 규칙으로 통과한 것은 아닙니다"><dt>패턴 지지</dt><dd class="num">${support}</dd></div>
     <div title="모의투자 후보로 통과한 판정"><dt>후보</dt><dd class="num">${pass}</dd></div>`;
}

function drawRows() {
  const e = exps.find((x) => x.id === picked);
  root.querySelector(".rv-rows-ttl").textContent = e ? `${e.id} 판정` : "판정";
  const tb = root.querySelector(".rv-rows tbody");
  const empty = root.querySelector(".rv-rows-empty");
  empty.hidden = !!(e && e.rows.length);
  empty.textContent = e ? `표로 읽을 수 있는 판정이 없습니다. docs/experiments/${e.id}/report.md 를 보십시오` : "";
  tb.replaceChildren(...(e ? e.rows : []).map((r) => {
    const tr = document.createElement("tr");
    for (const [text, cls] of [[r.market, "l"], [r.rule, "l"], [r.kind, "l muted"],
      [r.val == null ? "--" : (r.val >= 0 ? "+" : "") + (r.val * 100).toFixed(Math.abs(r.val) < 0.05 ? 3 : 1) + "%", "num " + pnlClass(r.val)],
      [r.trades == null ? "--" : Number(r.trades).toLocaleString("ko-KR"), "num"], [r.verdict, "l " + (VERDICT_CLASS[r.verdict] ?? "ok")]]) {
      const td = tr.insertCell(); td.textContent = text ?? ""; td.className = cls;
    }
    return tr;
  }));
}

async function drawPaper() {
  let d;
  try { d = await getJson("/paper/trades"); } catch { return; }
  const s = d.stats;
  root.querySelector(".rv-main-stats").innerHTML =
    stat("실현손익", won(s.total_pnl), pnlClass(s.total_pnl), s.total_ret == null ? "" : `투자원금 대비 ${fmtPct(s.total_ret)}`) +
    stat("최대 낙폭", won(-s.max_drawdown), s.max_drawdown > 0 ? "loss" : "", fmtPct(-s.max_drawdown_pct)) +
    stat("승률", s.win_rate == null ? "--" : (s.win_rate * 100).toFixed(1) + "%", "", `${s.wins}승 ${s.losses}패 / ${s.trades}건`) +
    stat("손익비", s.profit_factor == null ? "--" : s.profit_factor.toFixed(2), "", "총이익 ÷ 총손실") +
    stat("건당 수익률", s.avg_ret == null ? "--" : fmtPct(s.avg_ret), pnlClass(s.avg_ret), "수수료 차감 후 평균") +
    stat("수수료", won(s.fees), "", `평균 보유 ${hold(s.avg_hold_s)}`);
  period = s.trades ? `${kst(s.first_ts)} ~ ${kst(s.last_ts)} KST, 투자원금 ${won(d.seed)}` : "청산된 거래 없음";
  if (tab === "main") root.querySelector(".rv-period").textContent = period;
  const tb = root.querySelector(".rv-trades tbody");
  tb.replaceChildren(...d.trades.slice().reverse().map((t) => {
    const tr = document.createElement("tr");
    for (const [text, cls] of [[kst(t.exit_ts), "num l"], [t.market.slice(4), "l"], [fmtPrice(t.entry_px), "num"], [fmtPrice(t.exit_px), "num"],
      [won(t.pnl), "num " + pnlClass(t.pnl)], [fmtPct(t.ret), "num " + pnlClass(t.ret)], [hold((t.exit_ts - t.entry_ts) / 1000), "num"], [t.exit_reason || "", "l muted"]]) {
      const td = tr.insertCell(); td.textContent = text; td.className = cls;
    }
    tr.lastChild.title = t.exit_reason || "";
    return tr;
  }));
}

// The altcoin observation ledger (EXP-036): the combined score on ten altcoins, in a ledger apart from the paper account.
async function drawShadow() {
  let d;
  try { d = await getJson("/paper/shadow"); } catch { d = null; }
  const note = root.querySelector(".rv-sh-note"), stats = root.querySelector(".rv-sh-stats"), tb = root.querySelector(".rv-sh tbody");
  root.querySelector(".rv-period").textContent = d ? `${d.id}, 과거 시험: ${d.rule_status}, 판정 ${d.decide_on}` : "";
  tb.closest("table").hidden = !d || !d.started;      // a header over no rows says nothing; the note below carries the state
  if (!d || !d.started) {
    stats.innerHTML = ""; tb.replaceChildren();
    note.hidden = false;
    note.textContent = d ? `2027-01-01 09:00 KST부터 기록합니다. 같은 규칙은 과거 시험(EXP-029)에서 알트코인 16종목에 맞지 않았습니다. ${d.note && !d.note.includes("시작 대기") ? d.note : ""}` : "모의 계좌 실행에서만 켜집니다";
    return;
  }
  note.hidden = !d.note; note.textContent = d.note || "";
  const v = d.verdict;
  stats.innerHTML =
    stat("평가자산", won(d.equity), pnlClass(d.ret), `투자원금 대비 ${fmtPct(d.ret)}`) +
    stat("그대로 보유", d.benchmark == null ? "--" : won(d.benchmark), pnlClass(d.benchmark_ret), d.benchmark_ret == null ? "" : `같은 10종목 ${fmtPct(d.benchmark_ret)}`) +
    stat("예수금", won(d.cash), "", `보유 ${d.markets.filter((m) => m.qty > 0).length}종목`) +
    stat("청산", `${d.closed}건`, "", d.closed ? `${d.wins}승 ${d.closed - d.wins}패` : "") +
    stat("수수료", won(d.fees)) +
    stat("판정", v ? v.verdict : "대기", "", `판단 ${d.days_decided}일`);
  tb.replaceChildren(...d.markets.map((m) => {
    const tr = document.createElement("tr");
    const signal = !m.quoted ? "호가 없음" : m.on == null ? "신호 없음" : m.on ? (m.qty > 0 ? "보유" : "매수 대기") : (m.qty > 0 ? "매도 대기" : "관망");
    for (const [text, cls] of [[m.market.slice(4), "l"], [m.score == null ? "--" : (m.score > 0 ? "+" : "") + m.score.toFixed(2), "num " + pnlClass(m.score)],
      [signal, "l muted"], [m.qty > 0 ? won(m.value) : "--", "num"], [m.pnl ? won(m.pnl) : "--", "num " + pnlClass(m.pnl)], [m.trades ? m.trades + "건" : "--", "num"]]) {
      const td = tr.insertCell(); td.textContent = text; td.className = cls;
    }
    return tr;
  }));
}

// The futures paper books on Bybit USDT perpetuals. No order is sent.
// EXP-037: one signal, five contracts, four leverage tiers. EXP-055: the same signal with volume, funding and listing-age conditions, thirty contracts, 1x and 10x. EXP-058: that rule at 1, 3, 5, 10 and 20x. EXP-061: EXP-058 entered in three parts and weighted by volatility.
let futuresBook = "futures";
const FU_START = { "futures": "같은 신호를 레버리지 1, 3, 5, 10배 장부에 따로 적습니다.",
  "futures/tenfold": "30종목, 포지션 최대 10개, 하나당 증거금은 자산의 2%. 1배와 10배 장부에 따로 적습니다. 과거 시험(2021~2025)에서 1배는 근거 부족이었고 10배는 두 구간에서 자산의 98~99%를 잃었습니다 (EXP-057).",
  "futures/tiers": "30종목, 포지션 최대 10개, 하나당 증거금은 자산의 2%. 1, 3, 5, 10, 20배 장부에 따로 적습니다. 판정은 없습니다.",
  "futures/split": "30종목과 같은 규칙. 3일에 나누어 진입하고, 비중은 변동성에 따라 0.5~1.5배입니다. 1, 3, 5, 10, 20배 장부에 따로 적습니다. 판정은 없습니다." };
const cents = (x) => Math.round(x * 100) / 100 || 0;      // what the screen shows: no "-0", and zero takes no colour
function usd(x, sign = false) {
  if (x == null) return "--";
  const v = cents(x), digits = Math.abs(v) < 100 ? 2 : 0;
  return (sign && v > 0 ? "+" : "") + v.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits }) + " USDT";
}
async function drawFutures() {
  let d;
  const asked = futuresBook, wide = asked !== "futures";
  try { d = await getJson("/paper/" + asked); } catch { d = null; }
  if (asked !== futuresBook) return;
  const note = root.querySelector(".rv-fu-note"), stats = root.querySelector(".rv-fu-stats"), table = root.querySelector(".rv-fu");
  const period = root.querySelector(".rv-period"), status = document.createElement("span");
  period.textContent = d && d.rule_status ? `${d.id}, ${d.judged === false ? "마감" : "판정"} ${d.decide_on} ` : "";
  if (d && d.rule_status) { status.className = d.rule_status === "통과" ? "" : "warn"; status.textContent = d.rule_status; period.append(status); }
  table.hidden = !d || !d.started;
  if (!d || !d.started) {
    stats.innerHTML = ""; table.tHead.replaceChildren(); table.tBodies[0].replaceChildren();
    note.hidden = false;
    note.textContent = d && d.start ? `${d.start} 09:00 KST부터 기록합니다. 주문은 나가지 않습니다. ${FU_START[asked]} ${d.note && !d.note.includes("시작 대기") ? d.note : ""}` : (d && d.note) || "모의 계좌 실행에서만 기록합니다";
    return;
  }
  const wait = (b) => d.marked_at == null && b.positions.length > 0;      // no mark price read since the restart: the server's figure is at the entry prices
  note.hidden = !d.note; note.textContent = d.note || "";
  const v = d.verdict;
  stats.innerHTML = d.books.map((b) => wait(b) ? stat(`${b.leverage}배 자산`, "평가 전", "", "마크 가격 대기") : stat(`${b.leverage}배 자산`, usd(b.equity), pnlClass(b.return),
    [fmtPct(b.return), `강제 청산 ${b.liquidations}회`, `낙폭 ${(b.max_drawdown * 100).toFixed(1)}%`].map((x) => `<span class="rv-part">${x}</span>`).join(" "))).join("") +
    (d.judged === false ? "" : stat("판정", v ? v.verdict : "대기", "", "1배 장부 기준")) + stat("기록", `${d.days}일`, "", `수수료 ${(d.fee * 100).toFixed(3)}%`);
  table.tHead.innerHTML = `<tr><th class="l">종목</th><th>결합 점수</th><th class="l">방향</th>${wide ? '<th class="l" title="전일 업비트 거래량이 평소보다 크게 늘었으면 매수하지 않습니다 (EXP-051)">거래량</th><th title="음수면 매도 쪽이 냅니다. 그때는 매도하지 않습니다 (EXP-054)">펀딩비</th>' : ""}<th>마크 가격</th>${d.books.map((b) =>
    `<th title="평가손익(USDT)과, 마크 가격에서 강제 청산가까지의 거리">${b.leverage}배 손익 (청산 거리)</th>`).join("")}</tr>`;
  const held = (g) => d.books.some((b) => b.positions.some((p) => p.symbol === g.symbol));      // positions first, the rest in the server's order
  table.tBodies[0].replaceChildren(...[...d.signals].sort((a, b) => held(b) - held(a)).map((g) => {
    const tr = document.createElement("tr");
    const side = g.side == null ? "신호 없음" : g.side > 0 ? "롱" : g.side < 0 ? "숏" : "없음";
    const cells = [[g.symbol.replace("USDT", ""), "l"], [g.score == null ? "--" : (g.score > 0 ? "+" : "") + g.score.toFixed(2), "num " + pnlClass(g.score)],
      [side, "l " + (g.side > 0 ? "gain" : g.side < 0 ? "loss" : "muted")],
      ...(wide ? [[g.surge ? "급증" : "--", "l " + (g.surge ? "" : "muted")], [g.funding == null ? "--" : (g.funding > 0 ? "+" : "") + (g.funding * 100).toFixed(4) + "%", "num " + pnlClass(g.funding)]] : []),
      [g.mark == null ? "--" : g.mark.toLocaleString("en-US", { maximumSignificantDigits: 6 }), "num"]];
    for (const b of d.books) {
      const p = b.positions.find((x) => x.symbol === g.symbol);
      const gap = p && p.mark ? Math.abs(p.liq / p.mark - 1) * 100 : null;
      cells.push([p && !p.mark ? "평가 전" : p ? (cents(p.pnl) > 0 ? "+" : "") + cents(p.pnl).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : "--", "num " + (p ? pnlClass(cents(p.pnl)) : ""), gap == null ? "" : ` (${gap.toFixed(1)}%)`]);
    }
    for (const [text, cls, dist] of cells) {
      const td = tr.insertCell(); td.textContent = text; td.className = cls;
      if (dist) { const s = document.createElement("span"); s.className = "muted"; s.textContent = dist; td.append(s); }      // a distance is neither a gain nor a loss
    }
    return tr;
  }));
}

// The carry paper books: lowest funding long, highest short, once a week on Bybit USDT perpetuals. No order is sent.
// EXP-040 leaves a position that stays as it is; EXP-043 trades it back to equal weight each week; EXP-047 is EXP-043 without Innovation Zone contracts.
let carryBook = "carry";
const px = (x) => (x == null ? "--" : x.toLocaleString("en-US", { maximumSignificantDigits: 6 }));
async function drawCarry() {
  let d;
  const asked = carryBook;
  try { d = await getJson("/paper/" + asked); } catch { d = null; }
  if (asked !== carryBook) return;
  const note = root.querySelector(".rv-ca-note"), stats = root.querySelector(".rv-ca-stats"), body = root.querySelector(".rv-ca tbody");
  root.querySelector(".rv-period").textContent = d && d.decide_on ? `${d.id}, 비용 가정 점검, 판정 ${d.decide_on}` : "";
  body.closest("table").hidden = !d || !d.started;
  if (!d || !d.started) {
    stats.innerHTML = ""; body.replaceChildren();
    note.hidden = false;
    note.textContent = d && d.start ? `2027-01-04 09:00 KST부터 기록합니다. 주문은 나가지 않습니다. 매주 월요일 7일 펀딩비 하위 10분의 1 롱, 상위 10분의 1 숏${d.innovation === false ? ", 혁신 구역 종목 제외" : ""}${d.equal_weight ? ", 남는 종목도 같은 크기로 맞춤" : ""}. ${d.note && !d.note.includes("시작 대기") ? d.note : ""}` : (d && d.note) || "모의 계좌 실행에서만 기록합니다";
    return;
  }
  const f = d.last_form, v = d.verdict, bp = d.cost == null ? null : d.cost * 1e4, assumed = d.assumed_cost * 1e4;
  note.hidden = !d.note && d.positions.length > 0;
  note.textContent = d.note || (d.positions.length ? "" : f ? `보유 종목 없음 (편입 ${f.eligible}종목)` : "첫 형성 대기 (월요일 09:05 KST 이후)");
  stats.innerHTML = stat("평가자산", usd(d.equity), pnlClass(d.return), `투자원금 대비 ${fmtPct(d.return)}`) +
    stat("펀딩비 수입", usd(d.funding_income, true), pnlClass(d.funding_income), `보유 ${d.held}종목`) +
    stat("수수료", usd(d.fees), "", d.innovation === false ? `체결 금액의 ${(d.fee * 100).toFixed(3)}%` : `일반 ${(d.fee * 100).toFixed(3)}%, 혁신 구역 ${(d.fee_innovation * 100).toFixed(2)}%`) +
    stat("체결 건수", `${d.fills}건`, "", d.equal_weight ? `크기 맞춤 ${d.resized}건, 건너뜀 ${d.skips}건` : `건너뜀 ${d.skips}건`) +
    stat("편도 비용", bp == null ? "--" : `${bp.toFixed(1)}bp`, bp == null ? "" : bp > assumed ? "loss" : "gain", `가정 ${assumed.toFixed(0)}bp`) +
    stat("판정", v ? v.verdict : "대기", "", f ? `${f.week} 편입 ${f.eligible}종목, 한쪽 ${f.k}종목` : `기록 ${d.days}일`);
  body.replaceChildren(...d.positions.map((p) => {
    const tr = document.createElement("tr");
    for (const [text, cls] of [[p.symbol.replace("USDT", ""), "l"], [p.side > 0 ? "롱" : "숏", "l " + (p.side > 0 ? "gain" : "loss")],
      [p.signal == null ? "--" : (p.signal > 0 ? "+" : "") + (p.signal * 100).toFixed(3) + "%", "num"], [px(p.entry), "num"], [px(p.mark), "num"],
      [usd(p.pnl, true), "num " + pnlClass(cents(p.pnl))], [usd(-p.funding, true), "num " + pnlClass(cents(-p.funding))]]) {
      const td = tr.insertCell(); td.textContent = text; td.className = cls;
    }
    return tr;
  }));
}

// The hedge paper books (EXP-049): a coin bought and its perpetual sold, held while the funding stays positive.
// Four books differ only in the leverage of the short leg. No order is sent.
let hedgeLev = 1;
async function drawHedge() {
  let d;
  try { d = await getJson("/paper/hedge"); } catch { d = null; }
  const note = root.querySelector(".rv-he-note"), stats = root.querySelector(".rv-he-stats"), body = root.querySelector(".rv-he tbody"), levs = root.querySelector(".rv-he-lev");
  root.querySelector(".rv-period").textContent = d && d.decide_on ? `${d.id}, 비용 가정 점검, 판정 ${d.decide_on}` : "";
  body.closest("table").hidden = levs.hidden = !d || !d.started;
  if (!d || !d.started) {
    stats.innerHTML = ""; body.replaceChildren();
    note.hidden = false;
    note.textContent = d && d.start ? `2027-01-04 09:00 KST부터 기록합니다. 주문은 나가지 않습니다. 매주 월요일 7일 펀딩비 상위 10분의 1을 현물 매수 + 무기한 매도로 들고, 펀딩비가 양수인 동안 둡니다. 레버리지 ${d.leverages.join(", ")}배 장부를 따로 적습니다. ${d.note && !d.note.includes("시작 대기") ? d.note : ""}` : (d && d.note) || "모의 계좌 실행에서만 기록합니다";
    return;
  }
  if (!d.books.some((b) => b.leverage === hedgeLev)) hedgeLev = d.books[0].leverage;
  levs.replaceChildren(...d.books.map((b) => {
    const el = document.createElement("button");
    el.type = "button"; el.textContent = `${b.leverage}배`; el.setAttribute("aria-pressed", b.leverage === hedgeLev);
    el.onclick = () => { hedgeLev = b.leverage; drawHedge(); };
    return el;
  }));
  const b = d.books.find((x) => x.leverage === hedgeLev), f = b.last_form, v = d.verdict, bp = b.cost == null ? null : b.cost * 1e4, assumed = d.assumed_cost * 1e4;
  const short = f && !f.k;      // too few pairs met the conditions: the week opens nothing new, which is the rule and not a fault
  note.hidden = !d.note && !short && b.positions.length > 0;
  note.textContent = d.note || (short ? `이번 주 신규 진입 없음: 편입 ${f.eligible}쌍, 최소 기준 미달` : b.positions.length ? "" : f ? `보유 쌍 없음 (편입 ${f.eligible}쌍)` : "첫 형성 대기 (월요일 09:05 KST 이후)");
  stats.innerHTML = stat("평가자산", usd(b.equity), pnlClass(b.return), `투자원금 대비 ${fmtPct(b.return)}`) +
    stat("펀딩비 수입", usd(b.funding_income, true), pnlClass(b.funding_income), `보유 ${b.held}쌍`) +
    stat("강제 청산", `${b.liquidations}회`, b.liquidations ? "loss" : "", `잃은 증거금 ${usd(b.lost)}`) +
    stat("최대 낙폭", `${(b.max_drawdown * 100).toFixed(1)}%`, "", `수수료 ${usd(b.fees)}`) +
    stat("편도 비용", bp == null ? "--" : `${bp.toFixed(1)}bp`, bp == null ? "" : bp > assumed ? "loss" : "gain", `가정 ${assumed.toFixed(0)}bp, 체결 ${b.fills}건`) +
    stat("판정", v ? v.verdict : "대기", "", f ? `${f.week} 편입 ${f.eligible}쌍, 보유 ${f.pairs}쌍` : `기록 ${d.days}일`);
  body.replaceChildren(...b.positions.map((p) => {
    const tr = document.createElement("tr");
    const gap = p.hedged && p.mark ? (p.liq / p.mark - 1) * 100 : null;
    for (const [text, cls] of [[p.symbol.replace("USDT", ""), "l"], [p.hedged ? `격리 ${b.leverage}배` : "현물만", "l " + (p.hedged ? "muted" : "loss")],
      [p.signal == null ? "--" : (p.signal > 0 ? "+" : "") + (p.signal * 100).toFixed(3) + "%", "num"], [usd(p.value), "num"],
      [p.hedged ? px(p.perp_entry) : "--", "num"], [px(p.mark), "num"], [p.hedged ? px(p.liq) : "--", "num"],
      [gap == null ? "--" : `+${gap.toFixed(1)}%`, "num " + (gap != null && gap < 5 ? "loss" : "")], [p.hedged ? usd(p.margin) : "--", "num"],
      [usd(-p.funding, true), "num " + pnlClass(cents(-p.funding))], [usd(p.pnl, true), "num " + pnlClass(cents(p.pnl))]]) {
      const td = tr.insertCell(); td.textContent = text; td.className = cls;
    }
    return tr;
  }));
}

function drawTab() {
  for (const b of root.querySelectorAll(".rv-tab")) b.setAttribute("aria-selected", b.dataset.tab === tab);
  for (const p of root.querySelectorAll(".rv-pane")) p.hidden = p.dataset.pane !== tab;
  if (tab === "shadow") drawShadow(); else if (tab === "futures") drawFutures(); else if (tab === "carry") drawCarry(); else if (tab === "hedge") drawHedge(); else root.querySelector(".rv-period").textContent = period;
}

async function load() {
  try { exps = (await getJson("/research/experiments")).sort((a, b) => b.id.localeCompare(a.id)); } catch { exps = []; }      // newest first
  if (!picked && exps.length) picked = exps[0].id;
  drawExps(); drawRows(); drawPaper();
}

export function mount(el) {
  root = el;
  el.innerHTML = `
    <header class="view-bar"><h1>검증</h1><dl class="mk-sum rv-sum"></dl>
      <span class="view-note" title="판정 기준은 결과를 보기 전에 등록한 값입니다. 2026년 최종 구간은 실행하지 않았습니다">사전 등록, 2026 미실행</span></header>
    <div class="rv-body">
      <section class="panel rv-paper" aria-label="모의 거래 성과">
        <div class="ph seg" role="tablist">
          <button class="segb rv-tab" role="tab" aria-controls="rv-pane-futures" data-tab="futures" aria-selected="true" title="선물 모의 장부">선물</button>
          <button class="segb rv-tab" role="tab" aria-controls="rv-pane-main" data-tab="main" aria-selected="false" title="현물 모의 거래 성과">현물</button>
          <button class="segb rv-tab" role="tab" aria-controls="rv-pane-shadow" data-tab="shadow" aria-selected="false" title="알트 관찰 장부">알트</button>
          <button class="segb rv-tab" role="tab" aria-controls="rv-pane-carry" data-tab="carry" aria-selected="false" title="캐리 관찰 장부">캐리</button>
          <button class="segb rv-tab" role="tab" aria-controls="rv-pane-hedge" data-tab="hedge" aria-selected="false" title="헤지 장부">헤지</button>
          <span class="sub rv-period"></span></div>
        <div class="rv-pane" role="tabpanel" id="rv-pane-shadow" data-pane="shadow" hidden>
          <dl class="rv-stats rv-sh-stats"></dl>
          <div class="mk-scroll"><table class="tbl rv-sh"><thead><tr><th class="l">종목</th><th>결합 점수</th><th class="l">신호</th><th>평가금액</th><th>손익</th><th>청산</th></tr></thead><tbody></tbody></table>
            <p class="rv-rows-empty rv-sh-note" hidden></p></div>
        </div>
        <div class="rv-pane" role="tabpanel" id="rv-pane-futures" data-pane="futures">
          <div class="sgroup rv-fu-book" role="group" aria-label="장부 구성">
            <button type="button" data-book="futures" aria-pressed="true" title="5종목, 조건 없음, 1·3·5·10배 (EXP-037)">5종목</button><button type="button" data-book="futures/tiers" aria-pressed="false" title="30종목, 거래량·펀딩비·상장 조건, 1·3·5·10·20배. 주문 화면 배율별 탭의 30종목과 같은 장부 (EXP-058)">30종목</button><button type="button" data-book="futures/split" aria-pressed="false" title="30종목과 같은 규칙, 3일 분할 진입과 변동성 비중, 1·3·5·10·20배 (EXP-061)">30종목 분할</button><button type="button" data-book="futures/tenfold" aria-pressed="false" title="30종목, 같은 조건, 1·10배. 하루 먼저 시작했고 1배로 판정 (EXP-055)">30종목 판정용</button></div>
          <dl class="rv-stats rv-fu-stats"></dl>
          <div class="mk-scroll"><table class="tbl rv-fu"><thead></thead><tbody></tbody></table>
            <p class="rv-rows-empty rv-fu-note" hidden></p></div>
        </div>
        <div class="rv-pane" role="tabpanel" id="rv-pane-carry" data-pane="carry" hidden>
          <div class="sgroup rv-ca-book" role="group" aria-label="장부 구성">
            <button type="button" data-book="carry" aria-pressed="true">종목 유지</button><button type="button" data-book="carry/equal" aria-pressed="false">동일가중</button><button type="button" data-book="carry/core" aria-pressed="false">혁신 구역 제외</button></div>
          <dl class="rv-stats rv-ca-stats"></dl>
          <div class="mk-scroll"><table class="tbl rv-ca"><thead><tr><th class="l">종목</th><th class="l">방향</th><th title="형성 시점 직전 7일 동안 정산된 펀딩비율의 합">7일 펀딩비</th><th>평균단가</th><th>마크 가격</th><th>평가손익</th><th title="보유 중 받은 펀딩비. 낸 금액은 음수">펀딩비</th></tr></thead><tbody></tbody></table>
            <p class="rv-rows-empty rv-ca-note" hidden></p></div>
        </div>
        <div class="rv-pane" role="tabpanel" id="rv-pane-hedge" data-pane="hedge" hidden>
          <div class="sgroup rv-ca-book rv-he-lev" role="group" aria-label="레버리지" hidden></div>
          <dl class="rv-stats rv-he-stats"></dl>
          <div class="mk-scroll"><table class="tbl rv-he"><thead><tr><th class="l">종목</th><th class="l" title="무기한 매도 쪽의 증거금 방식과 레버리지">증거금</th><th title="들어갈 때 직전 7일 동안 정산된 펀딩비율의 합">7일 펀딩비</th><th title="현물 평가액">현물</th><th title="무기한 매도 평균단가">매도가</th><th>마크 가격</th><th title="마크 가격이 여기에 닿으면 매도 다리의 증거금을 모두 잃습니다">청산가</th><th title="마크 가격에서 청산가까지">청산 거리</th><th>증거금</th><th title="받은 펀딩비">펀딩비</th><th title="현물과 무기한을 합친 평가손익. 받은 펀딩비는 따로 적습니다">평가손익</th></tr></thead><tbody></tbody></table>
            <p class="rv-rows-empty rv-he-note" hidden></p></div>
        </div>
        <div class="rv-pane" role="tabpanel" id="rv-pane-main" data-pane="main" hidden>
        <dl class="rv-stats rv-main-stats"></dl>
        <div class="mk-scroll"><table class="tbl rv-trades"><thead><tr><th class="l">청산 시각</th><th class="l">종목</th><th>진입가</th><th>청산가</th><th>손익</th><th>수익률</th><th>보유</th><th class="l" title="청산 사유">사유</th></tr></thead><tbody></tbody></table></div>
        </div>
      </section>
      <section class="panel" aria-label="실험 목록">
        <div class="ph"><h2 class="ttl">실험</h2></div>
        <div class="mk-scroll"><table class="tbl rv-exps"><thead><tr><th class="l">번호</th><th class="l">가설</th><th class="l">판정 분포</th></tr></thead><tbody></tbody></table></div>
      </section>
      <section class="panel" aria-label="실험 판정">
        <div class="ph"><h2 class="ttl rv-rows-ttl">판정</h2><span class="sub" title="효과의 뜻은 '종류' 열에 있습니다. 연 단위는 로그수익률, 나머지는 한 건 또는 하루의 평균입니다">연율: 로그수익률</span></div>
        <div class="mk-scroll"><table class="tbl rv-rows"><thead><tr><th class="l">종목</th><th class="l">규칙</th><th class="l">종류</th><th title="검증 구간 효과">효과</th><th title="표본 수">표본</th><th class="l">판정</th></tr></thead><tbody></tbody></table>
          <p class="rv-rows-empty" hidden></p></div>
      </section>
    </div>`;
  for (const b of el.querySelectorAll(".rv-tab")) b.onclick = () => { tab = b.dataset.tab; drawTab(); };
  for (const b of el.querySelectorAll(".rv-ca-book button")) b.onclick = () => {
    carryBook = b.dataset.book;
    for (const x of el.querySelectorAll(".rv-ca-book button")) x.setAttribute("aria-pressed", x === b);
    drawCarry();
  };
  for (const b of el.querySelectorAll(".rv-fu-book button")) b.onclick = () => {
    futuresBook = b.dataset.book;
    for (const x of el.querySelectorAll(".rv-fu-book button")) x.setAttribute("aria-pressed", x === b);
    drawFutures();
  };
}
export function show() { load(); drawTab(); timer = setInterval(() => { drawPaper(); if (tab === "shadow") drawShadow(); if (tab === "futures") drawFutures(); if (tab === "carry") drawCarry(); if (tab === "hedge") drawHedge(); }, 5000); }
export function hide() { clearInterval(timer); }
