// Strategy review: verdicts of every registered experiment, and the realised result of this terminal's paper trades.
import { getJson } from "./http.js";
import { fmtPrice, fmtPct, pnlClass } from "../shell.js";

let root, timer = null, exps = [], picked = null, tab = "main", period = "";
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
    tr.children[1].textContent = e.title || "";
    tr.children[2].textContent = counts;
    tr.onclick = () => { picked = e.id; drawExps(); drawRows(); };
    tr.onkeydown = (ev) => { if (ev.key === "Enter") tr.onclick(); };
    return tr;
  }));
  const rows = exps.flatMap((e) => e.rows);
  const pass = rows.filter((r) => r.verdict === "모의투자 후보").length;      // a supported pattern is not a tradable strategy
  const support = rows.filter((r) => r.verdict === "패턴 지지").length;
  root.querySelector(".rv-sum").innerHTML =
    `<div><dt>등록 실험</dt><dd class="num">${exps.length}</dd></div><div><dt>판정</dt><dd class="num">${rows.length}건</dd></div>
     <div><dt>기각</dt><dd class="num">${rows.filter((r) => r.verdict === "기각").length}</dd></div>
     <div><dt>패턴 지지 (예측 연구)</dt><dd class="num">${support}</dd></div>
     <div><dt>모의투자 후보</dt><dd class="num">${pass}</dd></div>`;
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
    stat("실현 손익", won(s.total_pnl), pnlClass(s.total_pnl), s.total_ret == null ? "" : `시드 대비 ${fmtPct(s.total_ret)}`) +
    stat("최대 낙폭", won(-s.max_drawdown), s.max_drawdown > 0 ? "loss" : "", fmtPct(-s.max_drawdown_pct)) +
    stat("승률", s.win_rate == null ? "--" : (s.win_rate * 100).toFixed(1) + "%", "", `${s.wins}승 ${s.losses}패 / ${s.trades}건`) +
    stat("손익비", s.profit_factor == null ? "--" : s.profit_factor.toFixed(2), "", "총이익 ÷ 총손실") +
    stat("건당 수익률", s.avg_ret == null ? "--" : fmtPct(s.avg_ret), pnlClass(s.avg_ret), "수수료 차감 후 평균") +
    stat("수수료", won(s.fees), "", `평균 보유 ${hold(s.avg_hold_s)}`);
  period = s.trades ? `${kst(s.first_ts)} ~ ${kst(s.last_ts)} KST, 시드 ${won(d.seed)}` : "청산된 거래 없음";
  if (tab === "main") root.querySelector(".rv-period").textContent = period;
  const tb = root.querySelector(".rv-trades tbody");
  tb.replaceChildren(...d.trades.slice().reverse().map((t) => {
    const tr = document.createElement("tr");
    for (const [text, cls] of [[kst(t.exit_ts), "num l"], [t.market.slice(4), "l"], [fmtPrice(t.entry_px), "num"], [fmtPrice(t.exit_px), "num"],
      [won(t.pnl), "num " + pnlClass(t.pnl)], [fmtPct(t.ret), "num " + pnlClass(t.ret)], [hold((t.exit_ts - t.entry_ts) / 1000), "num"], [t.exit_reason || "", "l muted"]]) {
      const td = tr.insertCell(); td.textContent = text; td.className = cls;
    }
    return tr;
  }));
}

// The altcoin observation ledger (EXP-036): the combined score on ten altcoins, in a ledger apart from the paper account.
async function drawShadow() {
  let d;
  try { d = await getJson("/paper/shadow"); } catch { d = null; }
  const note = root.querySelector(".rv-sh-note"), stats = root.querySelector(".rv-sh-stats"), tb = root.querySelector(".rv-sh tbody");
  root.querySelector(".rv-period").textContent = d ? `${d.id}, 과거 시험: ${d.rule_status}, 판정 ${d.decide_on}` : "";
  if (!d || !d.started) {
    stats.innerHTML = ""; tb.replaceChildren();
    note.hidden = false;
    note.textContent = d ? `2027-01-01 09:00 KST부터 기록합니다. 같은 규칙은 과거 시험(EXP-029)에서 알트코인 16종목에 맞지 않았습니다. ${d.note && !d.note.includes("시작 대기") ? d.note : ""}` : "모의 계좌 실행에서만 켜집니다";
    return;
  }
  note.hidden = !d.note; note.textContent = d.note || "";
  const v = d.verdict;
  stats.innerHTML =
    stat("평가액", won(d.equity), pnlClass(d.ret), `시드 대비 ${fmtPct(d.ret)}`) +
    stat("그대로 보유", d.benchmark == null ? "--" : won(d.benchmark), pnlClass(d.benchmark_ret), d.benchmark_ret == null ? "" : `같은 10종목 ${fmtPct(d.benchmark_ret)}`) +
    stat("현금", won(d.cash), "", `보유 ${d.markets.filter((m) => m.qty > 0).length}종목`) +
    stat("청산", `${d.closed}건`, "", d.closed ? `${d.wins}승 ${d.closed - d.wins}패` : "") +
    stat("수수료", won(d.fees)) +
    stat("판정", v ? v.verdict : "대기", "", `판단 ${d.days_decided}일`);
  tb.replaceChildren(...d.markets.map((m) => {
    const tr = document.createElement("tr");
    const signal = !m.quoted ? "호가 없음" : m.on == null ? "신호 없음" : m.on ? (m.qty > 0 ? "보유" : "매수 대기") : (m.qty > 0 ? "매도 대기" : "현금");
    for (const [text, cls] of [[m.market.slice(4), "l"], [m.score == null ? "--" : (m.score > 0 ? "+" : "") + m.score.toFixed(2), "num " + pnlClass(m.score)],
      [signal, "l muted"], [m.qty > 0 ? won(m.value) : "--", "num"], [m.pnl ? won(m.pnl) : "--", "num " + pnlClass(m.pnl)], [m.trades ? m.trades + "건" : "--", "num"]]) {
      const td = tr.insertCell(); td.textContent = text; td.className = cls;
    }
    return tr;
  }));
}

function drawTab() {
  for (const b of root.querySelectorAll(".rv-tab")) b.setAttribute("aria-selected", b.dataset.tab === tab);
  for (const p of root.querySelectorAll(".rv-pane")) p.hidden = p.dataset.pane !== tab;
  if (tab === "shadow") drawShadow(); else root.querySelector(".rv-period").textContent = period;
}

async function load() {
  try { exps = await getJson("/research/experiments"); } catch { exps = []; }
  if (!picked && exps.length) picked = exps[0].id;
  drawExps(); drawRows(); drawPaper();
}

export function mount(el) {
  root = el;
  el.innerHTML = `
    <header class="view-bar"><h1>전략 검증</h1><dl class="mk-sum rv-sum"></dl>
      <span class="view-note" title="판정 기준은 결과를 보기 전에 등록한 값입니다. 2026년 최종 구간은 실행하지 않았습니다">사전 등록 기준, 2026년 미실행</span></header>
    <div class="rv-body">
      <section class="panel" aria-label="실험 목록">
        <div class="ph"><h2 class="ttl">실험</h2></div>
        <div class="mk-scroll"><table class="tbl rv-exps"><thead><tr><th class="l">번호</th><th class="l">가설</th><th class="l">판정 분포</th></tr></thead><tbody></tbody></table></div>
      </section>
      <section class="panel" aria-label="실험 판정">
        <div class="ph"><h2 class="ttl rv-rows-ttl">판정</h2><span class="sub" title="효과의 뜻은 '종류' 열에 있습니다. 연 단위는 로그수익률, 나머지는 한 건 또는 하루의 평균입니다">연율: 로그수익률</span></div>
        <div class="mk-scroll"><table class="tbl rv-rows"><thead><tr><th class="l">종목</th><th class="l">규칙</th><th class="l">종류</th><th>검증 구간 효과</th><th>표본 수</th><th class="l">판정</th></tr></thead><tbody></tbody></table>
          <p class="rv-rows-empty" hidden></p></div>
      </section>
      <section class="panel rv-paper" aria-label="모의 거래 성과">
        <div class="ph seg" role="tablist">
          <button class="segb rv-tab" role="tab" data-tab="main" aria-selected="true">모의 거래 성과</button>
          <button class="segb rv-tab" role="tab" data-tab="shadow" aria-selected="false">알트 관찰 장부</button>
          <span class="sub rv-period"></span></div>
        <div class="rv-pane" data-pane="shadow" hidden>
          <dl class="rv-stats rv-sh-stats"></dl>
          <div class="mk-scroll"><table class="tbl rv-sh"><thead><tr><th class="l">종목</th><th>결합 점수</th><th class="l">신호</th><th>평가액</th><th>손익</th><th>청산</th></tr></thead><tbody></tbody></table>
            <p class="rv-rows-empty rv-sh-note" hidden></p></div>
        </div>
        <div class="rv-pane" data-pane="main">
        <dl class="rv-stats rv-main-stats"></dl>
        <div class="mk-scroll"><table class="tbl rv-trades"><thead><tr><th class="l">청산 시각</th><th class="l">종목</th><th>진입가</th><th>청산가</th><th>손익</th><th>수익률</th><th>보유</th><th class="l">청산 사유</th></tr></thead><tbody></tbody></table></div>
        </div>
      </section>
    </div>`;
  for (const b of el.querySelectorAll(".rv-tab")) b.onclick = () => { tab = b.dataset.tab; drawTab(); };
}
export function show() { load(); drawTab(); timer = setInterval(() => { drawPaper(); if (tab === "shadow") drawShadow(); }, 5000); }
export function hide() { clearInterval(timer); }
