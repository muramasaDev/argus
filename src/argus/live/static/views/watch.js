// Pattern watch: the chart-analysis detection run over the most traded markets at one timeframe.
// A row is a pattern that still stands and whose confirmation or breakout is recent. It is a list to look at, not a signal.
import { getJson } from "./http.js";
import { markets, fmtPrice, fmtPct, pnlClass, go } from "../shell.js";
import { open as openAnalysis } from "./analysis.js";

const KEY = "argus.patterns.v1";
const KST = 9 * 3600;
const UNITS = [["15", "15분"], ["60", "1시간"], ["240", "4시간"], ["D", "일"]];
const SENS = [[0.01, "1%"], [0.02, "2%"], [0.03, "3%"]];
const TOPS = [10, 20, 30];
const DIR = { bullish: ["상승형", "up"], bearish: ["하락형", "down"], neutral: ["중립", "muted"] };
// A close through the line: above it is 돌파, below it is 이탈. Channels and triangles say which side; the rest follow their direction.
const broke = (r) => ((r.breakout_direction || (r.direction === "bearish" ? "down" : "up")) === "up" ? "상향 돌파" : "하향 이탈");
// It broke the other way: the direction in its name no longer holds, so it is neither coloured nor filtered as one.
const against = (r) => r.status === "breakout" && !!r.breakout_direction && r.direction !== "neutral" && (r.breakout_direction === "up") !== (r.direction === "bullish");
// A pattern whose target or stop has been touched since is over: by the closed bars first, then by the price now.
function overBy(r, now) {
  if (r.reached || r.direction === "neutral") return r.reached;
  const s = r.direction === "bearish" ? -1 : 1;
  if (r.stop != null && s * (now - r.stop) <= 0) return "stop";
  return r.target != null && s * (now - r.target) >= 0 ? "target" : null;
}
const OVER = { target: "목표 도달", stop: "손절 이탈" };
const statusOf = (r, now) => OVER[overBy(r, now)] || (against(r) ? (r.breakout_direction === "up" ? "반대 돌파" : "반대 이탈") : r.status === "breakout" ? broke(r) : "확정");

let root, state, timer = null, seq = 0, data = null;

function load() {
  try { state = JSON.parse(localStorage.getItem(KEY)); } catch { state = null; }
  state = { unit: "60", threshold: 0.02, top: 20, direction: "all", over: false, ...(state || {}) };
}
const save = () => localStorage.setItem(KEY, JSON.stringify(state));
const kst = (t) => new Date((t + KST) * 1000).toISOString().slice(5, 16).replace("T", " ");
const gap = (level, close) => (level == null || !close ? "" : fmtPct(level / close - 1));

function controls() {
  const press = (group, test) => root.querySelectorAll(`${group} button`).forEach((b) => b.setAttribute("aria-pressed", test(b)));
  press(".wt-units", (b) => b.dataset.u === state.unit);
  press(".wt-sens", (b) => Number(b.dataset.t) === state.threshold);
  press(".wt-tops", (b) => Number(b.dataset.n) === state.top);
  press(".wt-dirs", (b) => b.dataset.d === state.direction);
  root.querySelector(".wt-over").setAttribute("aria-pressed", String(state.over));
}

function draw() {
  const tb = root.querySelector(".wt-table tbody");
  const live = new Map(markets().map((m) => [m.market, m]));
  const facing = (data?.rows || []).filter((r) => state.direction === "all" || (r.direction === state.direction && !against(r)));
  const rows = state.over ? facing : facing.filter((r) => !overBy(r, live.get(r.market)?.price ?? r.last_close));      // a pattern past its target or stop is history
  tb.replaceChildren(...rows.map((r) => {
    const tr = document.createElement("tr");
    tr.tabIndex = 0;
    const [dir, dc] = DIR[r.direction] || DIR.neutral;
    const now = live.get(r.market)?.price ?? r.last_close;
    const cells = [
      [r.market.slice(4), "l wt-sym"], ["", "l wt-name"], [r.name_ko, "l wt-pat"], [dir, "l " + (against(r) ? "muted" : dc)], [statusOf(r, now), against(r) ? "l warn" : "l"],
      [kst(r.event_time), "num l"], [r.bars_ago === 0 ? "직전 봉" : `${r.bars_ago}봉 전`, "num"],
      [fmtPrice(now), "num"], [r.target == null ? "--" : fmtPrice(r.target), "num"], [gap(r.target, now), "num wt-gap"],
      [r.stop == null ? "--" : fmtPrice(r.stop), "num"], [gap(r.stop, now), "num wt-gap"],
      [r.past ? (r.past.target_share * 100).toFixed(1) + "%" : "--", "num wt-past"],
      [r.past ? fmtPct(r.past.net) : "--", "num wt-past " + (r.past ? pnlClass(r.past.net) : "")],
    ];
    for (const [text, cls] of cells) { const td = tr.insertCell(); td.textContent = text; td.className = cls; }
    const nm = document.createElement("span"); nm.className = "wt-nm"; nm.textContent = r.name_market;      // hidden on a narrow screen, the symbol stays
    tr.cells[1].append(nm); tr.cells[0].title = r.name_market;
    tr.cells[5].title = tr.cells[6].textContent;      // the columns a narrow screen leaves out: elapsed bars and the two distances
    if (r.target != null) tr.cells[8].title = `현재가에서 ${gap(r.target, now)}`;
    if (r.stop != null) tr.cells[10].title = `현재가에서 ${gap(r.stop, now)}`;
    if (r.past) {      // EXP-015: what followed the same pattern in the later segment
      const span = `${r.past.from.slice(0, 4)}~${Number(r.past.before.slice(0, 4)) - 1}년 거래 ${r.past.trades.toLocaleString("ko-KR")}건`;
      tr.cells[12].title = `${span}. 손절 먼저 ${(r.past.stop_share * 100).toFixed(1)}%, 기한 종료 ${(r.past.time_share * 100).toFixed(1)}%`;
      tr.cells[13].title = `${span}. 수수료와 미끄러짐을 뺀 거래당 평균. 수익 거래 ${(r.past.win_share * 100).toFixed(1)}%`;
    }
    if (r.young_days != null) {      // EXP-018: a listing this recent lagged the older markets
      const tag = document.createElement("span"); tag.className = "tag warn wt-young"; tag.textContent = `상장 ${r.young_days}일`;
      tag.title = "상장 180일 이내 종목은 과거에 기존 종목보다 약했습니다 (EXP-018, EXP-020)";
      tr.cells[1].append(tag);
    }
    tr.classList.toggle("muted", !!overBy(r, now));
    tr.title = "차트에서 열기";
    tr.onclick = () => { openAnalysis(r.market, state.unit, state.threshold, { kind: r.kind, name: r.name, direction: r.direction, at: r.event_time }); go("analysis"); };
    tr.onkeydown = (e) => { if (e.key === "Enter") tr.onclick(); };
    return tr;
  }));
  const empty = root.querySelector(".wt-empty");
  empty.hidden = rows.length > 0 || !data;
  if (data) {
    const failed = data.failed.length ? `, 조회 실패 ${data.failed.length}종목` : "";
    root.querySelector(".wt-count").textContent = `${rows.length}건 / ${data.scanned}종목${facing.length > rows.length ? `, 종료 ${facing.length - rows.length}건 제외` : ""}${failed}`;
    const age = root.querySelector(".wt-age");
    age.textContent = `${new Date(data.ts + KST * 1000).toISOString().slice(11, 16)} 기준`;
    age.title = `종목마다 최근 확정 봉 ${data.bars}개를 조회했습니다. 최근 ${data.recent}봉 안에 확정되었거나 선을 넘은 패턴만 보입니다`;
    const note = root.querySelector(".wt-note"); note.textContent = "과거 손실 (EXP-015)"; note.title = data.note_ko;
  }
}

async function refresh() {
  const my = ++seq;
  const msg = root.querySelector(".wt-msg");
  if (!data) { msg.hidden = false; msg.classList.add("wt-busy"); msg.textContent = "조회 중 (종목마다 봉을 한 번씩 받습니다)"; }
  try {
    const body = await getJson("/analysis/scan", { unit: state.unit, top: state.top, threshold: state.threshold });
    if (my !== seq) return;
    data = body; msg.hidden = true;
  } catch (e) {
    if (my !== seq) return;
    msg.hidden = false; msg.classList.remove("wt-busy"); msg.textContent = "조회 실패: " + e.message;
  }
  draw();
}

export function mount(el) {
  root = el;
  load();
  const group = (cls, label, items, attr) => `<div class="sgroup ${cls}" role="group" aria-label="${label}">${items.map(([v, l]) => `<button data-${attr}="${v}">${l}</button>`).join("")}</div>`;
  el.innerHTML = `
    <header class="view-bar">
      <h1>패턴</h1><span class="wt-lbl wt-venue">업비트 현물, 원화</span>
      ${group("wt-units", "봉 주기", UNITS, "u")}
      <span class="wt-lbl">전환 폭</span>${group("wt-sens", "전환 폭", SENS, "t")}
      <span class="wt-lbl" title="거래대금 상위 몇 종목을 조회할지">상위</span>${group("wt-tops", "조회 종목 수", TOPS.map((n) => [n, n]), "n")}
      ${group("wt-dirs", "방향", [["all", "전체"], ["bullish", "상승형"], ["bearish", "하락형"]], "d")}
      <button type="button" class="chip wt-over" aria-pressed="false" title="목표가나 손절가에 이미 닿은 패턴도 보입니다">종료 포함</button>
      <span class="view-note wt-age"></span>
    </header>
    <section class="panel wt-panel" aria-label="탐지된 패턴">
      <div class="ph"><h2 class="ttl">최근 패턴</h2><span class="sub wt-count"></span></div>
      <p class="an-note wt-note"></p>
      <p class="ra-err wt-msg" hidden></p>
      <div class="mk-scroll"><table class="tbl wt-table">
        <thead><tr><th class="l">종목</th><th class="l"></th><th class="l">패턴</th><th class="l">방향</th><th class="l">상태</th><th class="l" title="패턴이 확정된 시각, KST">발생</th><th>경과</th>
          <th>현재가</th><th title="패턴 교과서의 관례적 목표가. 검증된 값이 아닙니다">목표가</th><th title="현재가에서 목표가까지">거리</th><th title="패턴 교과서의 관례적 손절가. 검증된 값이 아닙니다">손절가</th><th title="현재가에서 손절가까지">거리</th>
          <th title="같은 패턴이 과거에 손절가보다 목표가에 먼저 닿은 비율 (EXP-015). 15분 봉·전환 폭 1%, 60분 봉·전환 폭 2%의 상승형만 잰 값입니다">과거 도달</th><th title="같은 패턴의 과거 거래당 평균 손익, 수수료와 미끄러짐을 뺀 값 (EXP-015)">과거 손익</th></tr></thead>
        <tbody></tbody></table>
        <p class="empty wt-empty" hidden>조건에 맞는 패턴이 없습니다. 전환 폭을 낮추거나 봉 주기를 바꾸면 더 많이 잡힙니다.</p>
      </div>
    </section>`;
  const bind = (cls, key, read) => el.querySelectorAll(`${cls} button`).forEach((b) => (b.onclick = () => {
    state[key] = read(b); save(); controls();
    if (key === "direction") draw(); else { data = null; draw(); refresh(); }
  }));
  el.querySelector(".wt-over").onclick = () => { state.over = !state.over; save(); controls(); draw(); };
  bind(".wt-units", "unit", (b) => b.dataset.u);
  bind(".wt-sens", "threshold", (b) => Number(b.dataset.t));
  bind(".wt-tops", "top", (b) => Number(b.dataset.n));
  bind(".wt-dirs", "direction", (b) => b.dataset.d);
}

export function show() { controls(); refresh(); timer = setInterval(refresh, 60000); }
export function hide() { clearInterval(timer); }
