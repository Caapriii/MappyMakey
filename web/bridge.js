// The APK's glue: the island asks for a trigger, this turns it into a request.
//
// The island speaks exactly one protocol (`setTriggerValue`) and one input (the
// payload). In Streamlit the trigger becomes a rerun; here it becomes an HTTP call
// and the answer is mounted again — which is the same redraw, from a different
// transport (ADR 0033). Nothing in ui/ changes for this.

import mount from "./bundle.mjs";

const API = (
  new URLSearchParams(location.search).get("api")
  || (document.querySelector('meta[name="mm-api"]') || {}).content
  || ""
).replace(/\/$/, "");

const TRAFFIC_POLL_MS = 5 * 60 * 1000; // the incident TTL is 2 min (ADR 0033)
let payload = null;
let token = null;
let polling = null;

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
    // stop_click selects a stop on the client; there is nothing for the server to
    // do yet, so the payload stands and the selection stays where the island put it.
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

boot();
