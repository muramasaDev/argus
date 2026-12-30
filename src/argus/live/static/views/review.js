// Strategy review: verdicts of every registered experiment, and the realised result of this terminal's paper trades.
import { getJson } from "./http.js";
import { fmtPrice, fmtPct, pnlClass } from "../shell.js";

let root, timer = null, exps = [], picked = null;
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
  root.querySelector(".rv-stats").innerHTML =
    stat("실현 손익", won(s.total_pnl), pnlClass(s.total_pnl), s.total_ret == null ? "" : `시드 대비 ${fmtPct(s.total_ret)}`) +
    stat("최대 낙폭", won(-s.max_drawdown), s.max_drawdown > 0 ? "loss" : "", fmtPct(-s.max_drawdown_pct)) +
    stat("승률", s.win_rate == null ? "--" : (s.win_rate * 100).toFixed(1) + "%", "", `${s.wins}승 ${s.losses}패 / ${s.trades}건`) +
    stat("손익비", s.profit_factor == null ? "--" : s.profit_factor.toFixed(2), "", "총이익 ÷ 총손실") +
    stat("건당 수익률", s.avg_ret == null ? "--" : fmtPct(s.avg_ret), pnlClass(s.avg_ret), "수수료 차감 후 평균") +
    stat("수수료", won(s.fees), "", `평균 보유 ${hold(s.avg_hold_s)}`);
  root.querySelector(".rv-period").textContent = s.trades ? `${kst(s.first_ts)} ~ ${kst(s.last_ts)} KST, 시드 ${won(d.seed)}` : "청산된 거래 없음";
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
        <div class="ph"><h2 class="ttl">모의 거래 성과</h2><span class="sub rv-period"></span></div>
        <dl class="rv-stats"></dl>
        <div class="mk-scroll"><table class="tbl rv-trades"><thead><tr><th class="l">청산 시각</th><th class="l">종목</th><th>진입가</th><th>청산가</th><th>손익</th><th>수익률</th><th>보유</th><th class="l">청산 사유</th></tr></thead><tbody></tbody></table></div>
      </section>
    </div>`;
}
export function show() { load(); timer = setInterval(drawPaper, 5000); }
export function hide() { clearInterval(timer); }
