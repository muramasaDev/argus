// Connections and readiness: what the terminal is connected to, how fresh each feed is, and what blocks real orders.
import { getJson } from "./http.js";
import { marketsMeta } from "../shell.js";

let root, timer = null;
const ago = (ts) => (ts == null ? "조회 전" : `${Math.max(0, Math.round((Date.now() - ts) / 1000))}초 전`);

function row(name, kind, state, ok, detail) {
  return `<tr><td class="l"><b>${name}</b></td><td class="l muted">${kind}</td>
    <td class="l"><span class="dot ${ok == null ? "" : ok ? "ok" : "bad"}"></span> ${state}</td><td class="l muted">${detail}</td></tr>`;
}

async function draw() {
  const feedText = document.getElementById("st-conn-t")?.textContent || "--";
  const lag = document.getElementById("st-lag")?.textContent || "--";
  const meta = marketsMeta();
  let acct = { linked: false };
  try { acct = await getJson("/accounts/upbit"); } catch { /* shown as not linked */ }
  let bybit = { linked: false };
  try { bybit = await getJson("/accounts/bybit"); } catch { /* shown as not linked */ }
  let fut = null;
  try { fut = await getJson("/paper/futures"); } catch { /* shown as failed */ }
  const at = fut && fut.marked_at, began = fut && fut.started;
  root.querySelector(".sys-conn tbody").innerHTML =
    row("업비트 실시간 시세", "WebSocket, 공개", feedText, feedText === "정상", `수신 지연 ${lag}`) +
    row("업비트 전 종목 시세", "REST, 공개, 5초 주기", meta.error ? "실패" : ago(meta.ts), !meta.error && meta.ts != null, meta.error || "키 없이 조회") +
    row("업비트 봉", "REST, 공개, 요청 시", "요청 시 조회", null, "초당 요청 한도를 넘으면 물러났다가 다시 시도") +
    row("Bybit 선물 시세", "REST, 공개, 10분 주기", !fut ? "실패" : !began ? "시작 전" : at == null ? "평가 전" : `${Math.round((Date.now() - at) / 60000)}분 전`, fut && (!began || at == null) ? null : !!at && Date.now() - at < 20 * 60000, "배율별 선물 장부의 평가 시각") +
    (acct.linked
      ? row("업비트 계좌", "REST, 인증, 15초 주기", acct.error ? "실패" : ago(acct.ts), !acct.error && acct.ts != null, acct.error || "잔고 조회만 가능. 주문 기능은 연결되지 않음")
      : row("업비트 계좌", "REST, 인증", "연결 안 됨", false, "키 파일이 없으면 실계좌 잔고를 표시하지 않음")) +
    (bybit.linked
      ? row("Bybit 계좌", "REST, 인증, 15초 주기", bybit.error ? "실패" : ago(bybit.ts), !bybit.error && bybit.ts != null, bybit.error || "잔고 조회만 가능. 주문 기능 없음")
      : row("Bybit 계좌", "REST, 인증", "연결 안 됨", false, "scripts\\set-bybit-keys.ps1로 조회 전용 키를 넣으면 표시"));
  let items = [];
  try { items = await getJson("/system/readiness"); } catch { /* empty list below */ }
  const tb = root.querySelector(".sys-ready tbody");
  tb.replaceChildren(...items.map((it) => {
    const tr = document.createElement("tr");
    // Three states: met, blocking real orders, or a caution that does not block them.
    const state = it.ok ? ["ok", "충족"] : it.blocking ? ["bad", "미충족"] : ["warn", "주의"];
    tr.innerHTML = `<td class="l muted"></td><td class="l"><span class="dot ${state[0]}"></span> ${state[1]}</td><td class="l"></td><td class="l muted"></td><td class="l"></td>`;
    tr.children[0].textContent = it.group || "";
    tr.children[2].textContent = it.name || "";
    tr.children[3].textContent = it.detail || "";
    tr.children[4].textContent = it.next || "";
    return tr;
  }));
  const open = items.filter((it) => !it.ok);
  const blocking = open.filter((it) => it.blocking).length;
  root.querySelector(".sys-ready-n").textContent = items.length
    ? `차단 ${blocking}, 주의 ${open.length - blocking}, 전체 ${items.length}` : "";
  root.querySelector(".sys-ready-n").title = "차단: 실주문을 막는 미충족 항목";
}

export function mount(el) {
  root = el;
  el.innerHTML = `
    <header class="view-bar"><h1>시스템</h1><span class="view-note" title="외부 연결의 상태와 실주문을 막고 있는 조건입니다. 이 화면에서는 아무것도 바꾸지 않습니다.">조회 전용</span></header>
    <div class="sys-body">
      <section class="panel" aria-label="외부 연결">
        <div class="ph"><h2 class="ttl">외부 연결</h2></div>
        <table class="tbl sys-conn"><thead><tr><th class="l">대상</th><th class="l">방식</th><th class="l">상태</th><th class="l">비고</th></tr></thead><tbody></tbody></table>
      </section>
      <section class="panel" aria-label="실주문 전 점검">
        <div class="ph"><h2 class="ttl">실주문 전 점검</h2><span class="sub sys-ready-n"></span></div>
        <div class="sys-scroll"><table class="tbl sys-ready"><thead><tr><th class="l">구분</th><th class="l">판정</th><th class="l">항목</th><th class="l">근거</th><th class="l" title="충족하려면 해야 할 일">조치</th></tr></thead><tbody></tbody></table></div>
      </section>
    </div>`;
}
export function show() { draw(); timer = setInterval(draw, 5000); }
export function hide() { clearInterval(timer); }
