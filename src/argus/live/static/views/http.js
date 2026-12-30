// One way to ask the terminal's HTTP interface. Paths are given below /api/v1, as GET /api/v1 lists them.
export const API = "/api/v1";

// The logo of a market such as KRW-BTC. A symbol without an image keeps its place and shows nothing.
export function logo(market) {
  const img = document.createElement("img");
  img.className = "coin"; img.alt = ""; img.width = 20; img.height = 20; img.decoding = "async";
  img.onerror = () => img.classList.add("none");
  img.src = `${API}/market/logo?symbol=${encodeURIComponent(market.slice(4))}`;
  return img;
}

// Returns the parsed answer. A refusal throws an Error whose message is the server's own sentence.
export async function getJson(path, params) {
  const query = params ? "?" + new URLSearchParams(params) : "";
  const r = await fetch(API + path + query);
  if (r.ok) return r.json();
  let message = `HTTP ${r.status}`;
  try { message = (await r.json()).error.message || message; } catch { /* a refusal without the usual body keeps the status */ }
  throw new Error(message);
}
