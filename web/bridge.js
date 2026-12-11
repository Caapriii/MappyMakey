// The APK's glue: the island asks for a trigger, this turns it into a request.
//
// The island speaks exactly one protocol (`setTriggerValue`) and one input (the
// payload). In Streamlit the trigger becomes a rerun; here it becomes an HTTP call
// and the answer is mounted again — which is the same redraw, from a different
// transport (ADR 0033). Nothing in ui/ changes for this.

import mount from "./bundle.mjs";

const params = new URLSearchParams(location.search);
// A hint for the next launch and nothing more: the address a trycloudflare tunnel
// hands out changes every time cloudflared restarts, so a stored one is as likely to
// be wrong as right. The app asks on every launch and only pre-fills the old value.
const LAST_KEY = "mm-api";

const TRAFFIC_POLL_MS = 5 * 60 * 1000; // the incident TTL is 2 min (ADR 0033)
let API = "";
let payload = null;
let token = null;
let polling = null;
let panel = null;

// "Nothing answered" is a different failure from "the server said no": the first is a
// dead tunnel the driver can fix with a new link, the second is ours to report.
function unreachable(message) {
  const error = new Error(message);
  error.unreachable = true;
  return error;
}

// Ask the address whether it is the API before trusting it with a plan. Eight seconds
// is a paste-and-press budget, not a patience test.
async function reachable(address) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);
  try {
    const response = await fetch(`${address}/healthz`, { signal: controller.signal });
    return response.ok;
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}

// A tunnel address changes every time cloudflared restarts, so the app asks on every
// launch rather than pretending to know. One text box, no settings screen.
function askForTunnel(reason) {
  if (panel) {
    // Already asking: a second failure while the box is up only changes the reason.
    if (reason) setBoxError(reason);
    return;
  }

  const box = document.createElement("form");
  box.style.cssText = [
    "position:fixed", "inset:0", "z-index:99", "display:flex",
    "overflow-y:auto", "-webkit-overflow-scrolling:touch",
    "background:#0e1116", "color:#e8eef7",
    "font:16px/1.4 system-ui, sans-serif",
  ].join(";");
  const inner = document.createElement("div");
  // Centred when there is room, scrollable when the keyboard takes the room away.
  inner.style.cssText =
    "margin:auto;display:flex;flex-direction:column;gap:0.6rem;width:100%;" +
    "max-width:32rem;padding:1.4rem;padding-bottom:max(1.4rem,env(safe-area-inset-bottom))";
  const title = document.createElement("h1");
  title.textContent = "MappyMakey";
  title.style.cssText = "margin:0 0 0.2rem;font-size:1.15rem";
  const hint = document.createElement("p");
  hint.textContent =
    "Paste today's cloudflared tunnel address. It changes whenever the tunnel restarts, "
    + "so the app asks every time it starts.";
  hint.style.cssText = "margin:0 0 0.4rem;color:#c8d3e0;font-size:0.9rem";
  const input = document.createElement("input");
  input.name = "api";
  input.placeholder = "https://random-words.trycloudflare.com";
  input.value = localStorage.getItem(LAST_KEY) || "";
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
  button.textContent = "Connect";
  button.style.cssText =
    "min-height:48px;border:0;border-radius:999px;background:#4ea1ff;" +
    "color:#04121f;font-size:1rem;font-weight:700";
  const error = document.createElement("p");
  error.id = "mm-tunnel-error";
  error.setAttribute("role", "alert");
  error.style.cssText = "margin:0;color:#ff9d9d;font-size:0.9rem";
  error.hidden = true;
  const later = document.createElement("p");
  later.textContent =
    "The map's tiles come down the same tunnel, so this is the only address to set.";
  later.style.cssText = "margin:0;color:#c8d3e0;font-size:0.8rem";
  const paste = document.createElement("button");
  paste.type = "button";
  paste.id = "mm-tunnel-paste";
  paste.textContent = "Paste the copied link";
  // Asking on every launch is only reasonable if pasting is one tap: the driver just
  // copied the address out of the cloudflared output.
  paste.style.cssText =
    "min-height:44px;border-radius:999px;border:1px solid #2b3a4a;background:none;" +
    "color:#c8d3e0;font-size:0.9rem;font-weight:600";

  inner.append(title, hint, input, error, button, paste, later);
  box.append(inner);

  async function connect() {
    const value = input.value.trim().replace(/\/$/, "");
    if (!value) return;
    button.disabled = true;
    paste.disabled = true;
    button.textContent = "Checking\u2026";
    error.hidden = true;
    const ok = await reachable(value);
    button.disabled = false;
    paste.disabled = false;
    button.textContent = "Connect";
    if (!ok) {
      // The most common paste is yesterday's address, so say what that looks like.
      setBoxError(
        "Nothing answered at that address. If cloudflared was restarted, the link is " +
        "a new one \u2014 paste that.",
      );
      return;
    }
    API = value;
    localStorage.setItem(LAST_KEY, value);
    box.remove();
    panel = null;
    boot();
  }

  box.addEventListener("submit", (event) => {
    event.preventDefault();
    connect();
  });
  paste.addEventListener("click", async () => {
    try {
      const text = (await navigator.clipboard.readText()).trim();
      if (!text) {
        setBoxError("The clipboard is empty.");
        return;
      }
      input.value = text;
      await connect();
    } catch {
      setBoxError("Could not read the clipboard \u2014 long-press the box and paste.");
    }
  });
  document.body.append(box);
  panel = box;
  if (reason) setBoxError(reason);
  input.focus();
}

function setBoxError(message) {
  const error = panel && panel.querySelector("#mm-tunnel-error");
  if (!error) return;
  error.textContent = message;
  error.hidden = false;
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
  let response;
  try {
    response = await fetch(API + path, {
      method: body === undefined ? "GET" : "POST",
      headers: { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    // No HTTP status at all: the tunnel is gone, not the server saying no.
    throw unreachable(`${API} did not answer`);
  }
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
    if (name === "place_query") {
      // Autocomplete. The island has already waited for the driver to stop typing;
      // this is one request, and a miss is a miss — the sheet keeps working.
      const text = String((value && value.text) || "");
      const answer = await call(`/places?q=${encodeURIComponent(text)}`);
      draw({
        ...payload,
        plan: {
          ...(payload || {}).plan,
          suggestions: {
            seq: value && value.seq,
            field: (value && value.field) || "to",
            items: (answer && answer.items) || [],
          },
        },
      });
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
    if (error.unreachable) {
      // The tunnel died mid-request — which, with trycloudflare, is a restart away.
      askForTunnel("Lost the server. Paste the tunnel's new address.");
      return;
    }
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
    // An API that cannot be reached is the one failure the driver must be able to act
    // on, and an empty payload is not a screen: the sheet hides itself when there is
    // nothing in it, so the app looked like a map with no UI and no way back.
    console.error("mappyMakey bridge: bootstrap", error);
    askForTunnel(
      error.unreachable
        ? "That address did not answer. Start the tunnel, then paste the new link."
        : `The server answered with an error: ${error.message}`,
    );
    return;
  }
  pollTraffic();
}

// An explicit `?api=` is how the checks and the nav harness point the bundle somewhere;
// everything else is a real launch, and a real launch asks.
const fromQuery = (params.get("api") || "").replace(/\/$/, "");
if (fromQuery && params.get("setup") !== "1") {
  API = fromQuery;
  boot();
} else {
  askForTunnel();
}
