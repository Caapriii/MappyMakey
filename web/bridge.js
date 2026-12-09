// The APK's glue: the island asks for a trigger, this turns it into a request.
//
// The island speaks exactly one protocol (`setTriggerValue`) and one input (the
// payload). In Streamlit the trigger becomes a rerun; here it becomes an HTTP call
// and the answer is mounted again — which is the same redraw, from a different
// transport (ADR 0033). Nothing in ui/ changes for this.

import mount from "./bundle.mjs";

const params = new URLSearchParams(location.search);
const SAVED_KEY = "mm-api";
const forceSetup = params.get("setup") === "1";
const saved = localStorage.getItem(SAVED_KEY) || "";
const metaApi = (document.querySelector('meta[name="mm-api"]') || {}).content || "";

// Precedence: an explicit ?api=, then the saved tunnel, then whatever the build baked
// in. `?setup=1` reopens the box, which is the only way back once a tunnel is saved.
const API = (
  forceSetup ? "" : params.get("api") || saved || metaApi
).replace(/\/$/, "");

const TRAFFIC_POLL_MS = 5 * 60 * 1000; // the incident TTL is 2 min (ADR 0033)
let payload = null;
let token = null;
let polling = null;

// A tunnel address changes every time cloudflared restarts, so the app asks rather
// than pretending to know. One text box on launch, no settings screen.
function askForTunnel() {
  const panel = document.createElement("form");
  panel.style.cssText = [
    "position:fixed", "inset:0", "z-index:99", "display:flex",
    "flex-direction:column", "gap:0.6rem", "justify-content:center",
    "padding:1.4rem", "background:#0e1116", "color:#e8eef7",
    "font:16px/1.4 system-ui, sans-serif",
  ].join(";");
  const title = document.createElement("h1");
  title.textContent = "MappyMakey";
  title.style.cssText = "margin:0 0 0.2rem;font-size:1.15rem";
  const hint = document.createElement("p");
  hint.textContent =
    "Paste the cloudflared tunnel address this build should talk to.";
  hint.style.cssText = "margin:0 0 0.4rem;color:#c8d3e0;font-size:0.9rem";
  const input = document.createElement("input");
  input.name = "api";
  input.placeholder = "https://random-words.trycloudflare.com";
  input.value = saved;
  input.autocapitalize = "off";
  input.autocorrect = "off";
  input.spellcheck = false;
  input.inputMode = "url";
  input.style.cssText =
    "min-height:48px;padding:0 0.8rem;border-radius:10px;border:1px solid #2b3a4a;" +
    "background:#10161f;color:#fff;font-size:16px";
  const button = document.createElement("button");
  button.type = "submit";
  button.id = "mm-tunnel-save";
  button.textContent = "Use this tunnel";
  button.style.cssText =
    "min-height:48px;border:0;border-radius:999px;background:#4ea1ff;" +
    "color:#04121f;font-size:1rem;font-weight:700";
  const later = document.createElement("p");
  later.textContent = "Add ?setup=1 to the address to change it later.";
  later.style.cssText = "margin:0;color:#c8d3e0;font-size:0.8rem";
  panel.append(title, hint, input, button, later);
  panel.addEventListener("submit", (event) => {
    event.preventDefault();
    const value = input.value.trim().replace(/\/$/, "");
    if (!value) return;
    localStorage.setItem(SAVED_KEY, value);
    // Reload without ?setup=1, or the box asks again on the page we land on.
    const clean = new URL(location.href);
    clean.searchParams.delete("setup");
    clean.searchParams.delete("api");
    location.replace(clean.toString());
  });
  document.body.append(panel);
  input.focus();
}

// Tiles come from the same tunnel as the plans, so the root-relative URL the API
// answers with (`pmtiles:///tiles/za.pmtiles`) is resolved against the address the
// driver just typed.
function tilesFor(url) {
  if (!url || !url.startsWith("pmtiles:///")) return url;
  const origin = API ? new URL(API, location.href).origin : location.origin;
  return `pmtiles://${origin}${url.slice("pmtiles://".length)}`;
}

async function call(path, body) {
  const response = await fetch(API + path, {
    method: body === undefined ? "GET" : "POST",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    throw new Error(`${path}: HTTP ${response.status}`);
  }
  return response.json();
}

function draw(data) {
  payload = data;
  // The tiles the island will actually fetch, resolved against the tunnel once and
  // once only — a re-mounted payload keeps the absolute form.
  if (payload && payload.tiles) {
    payload.tiles = { ...payload.tiles, url: tilesFor(payload.tiles.url) };
  }
  if (data && data.token) token = data.token;
  mount({ data: payload, parentElement: document, setTriggerValue: trigger });
}

// Everything the island can ask for, in one place. A missing case is a no-op rather
// than a crash: the map keeps working with what it has.
async function trigger(name, value) {
  try {
    if (name === "plan") {
      const first = await call("/plan", value);
      draw(first);
      if (first && first.token && !first.error) {
        // The second half of ADR 0019: the road is on screen, ask for fuel + traffic.
        const second = await call(`/plan/${first.token}`);
        draw({ ...second, suggestion: payload && payload.suggestion });
      }
      return;
    }
    if (name === "recalc") {
      draw(await call("/recalc", { ...value, token }));
      return;
    }
    if (name === "suggest") {
      const answer = await call("/suggest", value);
      draw({ ...payload, suggestion: answer });
      return;
    }
    if (name === "stop_click") {
      // A tap on a fuel stop. The open stop lives on the server, because that is also
      // where its alternatives come from (a provider call) — so opening one is a
      // request, and tapping it again closes it there too.
      if (!token) return;
      draw(await call("/stop", { token, station_id: value }));
      return;
    }
  } catch (error) {
    console.error("mappyMakey bridge:", name, error);
    draw({ ...payload, plan: { ...(payload || {}).plan, error: String(error.message || error) } });
  }
}

function pollTraffic() {
  if (polling || !token) return;
  polling = window.setInterval(async () => {
    const instance = document.querySelector(".mm-map")?.__mmInstance;
    if (!instance || !instance.navigating || instance.paused) return;
    try {
      const fresh = await call(`/traffic?token=${encodeURIComponent(token)}`);
      if (fresh && fresh.incidents) draw({ ...payload, incidents: fresh.incidents });
    } catch (error) {
      console.error("mappyMakey bridge: traffic", error);
    }
  }, TRAFFIC_POLL_MS);
}

async function boot() {
  try {
    draw(await call("/bootstrap"));
  } catch (error) {
    // No API is the one failure the driver must see: an empty map with the form.
    console.error("mappyMakey bridge: bootstrap", error);
    draw({ mode: "plan", schema_version: 3, empty: true, frame_px: Math.round(window.innerHeight) });
  }
  pollTraffic();
}

if (API) {
  boot();
} else {
  askForTunnel();
}
