// One way to ask the terminal's HTTP interface. Paths are given below /api/v1, as GET /api/v1 lists them.
export const API = "/api/v1";

// The logo of a market such as KRW-BTC. A symbol without an image keeps its place and shows nothing,
// and is asked for once: a table redrawn every few seconds would otherwise repeat the failed request.
const missing = new Set();
export function logo(market) {
  const img = document.createElement("img"), symbol = market.slice(4);
  img.className = "coin"; img.alt = ""; img.width = 20; img.height = 20; img.decoding = "async";
  if (missing.has(symbol)) { img.classList.add("none"); return img; }
  img.onerror = () => { missing.add(symbol); img.classList.add("none"); };
  img.src = `${API}/market/logo?symbol=${encodeURIComponent(symbol)}`;
  return img;
}

// Returns the parsed answer. A refusal throws an Error whose message is the server's own sentence.
export async function getJson(path, params) {
  const query = params ? "?" + new URLSearchParams(params) : "";
  let r;
  try { r = await fetch(API + path + query); } catch { throw new Error("터미널 응답 없음"); }
  if (r.ok) return r.json();
  let message = `HTTP ${r.status}`;
  try { message = (await r.json()).error.message || message; } catch { /* a refusal without the usual body keeps the status */ }
  throw Object.assign(new Error(message), { status: r.status });
}
