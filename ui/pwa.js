// ----------------------------------------------------------------------------
// Installability: the head tags Streamlit does not give us.
//
// Streamlit generates index.html, so there is no place to put a manifest link —
// but the island runs unsandboxed in the app's own DOM, and Chrome does honour a
// manifest link added by script (measured, not assumed: Page.getAppManifest picks
// it up immediately, ADR 0023). So this file is the whole of the PWA's wiring: a
// few tags, added once, before the map starts loading.
//
// What this cannot do is register a service worker. Streamlit serves static files
// from /app/static without `Service-Worker-Allowed`, so a worker there could only
// ever control /app/static — never the app. Without a worker there is no install
// prompt and no offline shell; installing happens from the browser's menu or, on
// iOS, Share → Add to Home Screen. That trade is ADR 0023, and the proxy that
// lifts it is ADR 0024.
// ----------------------------------------------------------------------------

const PWA_ICONS = "/app/static/icons/";

// Colours, in one place, matching ui/tokens.css (the map background and the HUD).
const PWA_THEME_COLOR = "#0b1320";
const PWA_BACKGROUND = "#0e1116";

function headOnce(kind, key, attributes) {
  // Idempotent by identity, not by luck: a rerun of this module must not leave
  // two manifest links disagreeing about which icon set the app has.
  const selector = `${kind}[${key.name}="${key.value}"]`;
  if (document.head.querySelector(selector)) return;
  const element = document.createElement(kind);
  for (const [name, value] of Object.entries(attributes)) {
    element.setAttribute(name, value);
  }
  document.head.append(element);
}

function installPwaTags() {
  if (typeof document === "undefined" || !document.head) return;

  headOnce("link", { name: "rel", value: "manifest" }, {
    rel: "manifest",
    href: "/app/static/manifest.json",
  });
  // iOS reads this one for the home-screen icon, and ignores the manifest's own
  // icons on versions before 16.4.
  headOnce("link", { name: "rel", value: "apple-touch-icon" }, {
    rel: "apple-touch-icon",
    sizes: "180x180",
    href: `${PWA_ICONS}apple-touch-icon-180.png`,
  });
  headOnce("meta", { name: "name", value: "theme-color" }, {
    name: "theme-color",
    content: PWA_THEME_COLOR,
  });
  // The status bar goes under the map rather than pushing it down; the island's
  // safe-area tokens (env(safe-area-inset-*)) are what keep the controls clear.
  headOnce("meta", { name: "name", value: "apple-mobile-web-app-capable" }, {
    name: "apple-mobile-web-app-capable",
    content: "yes",
  });
  headOnce("meta", { name: "name", value: "apple-mobile-web-app-status-bar-style" }, {
    name: "apple-mobile-web-app-status-bar-style",
    content: "black-translucent",
  });
  headOnce("meta", { name: "name", value: "apple-mobile-web-app-title" }, {
    name: "apple-mobile-web-app-title",
    content: "MappyMakey",
  });

  // Streamlit's viewport tag has no `viewport-fit=cover`, without which every
  // env(safe-area-inset-*) reads 0 and the notch and home indicator overlap the
  // map. Rewritten rather than duplicated: two viewport tags is a coin toss.
  const viewport = document.head.querySelector('meta[name="viewport"]');
  if (viewport) {
    const content = viewport.getAttribute("content") || "";
    if (!content.includes("viewport-fit")) {
      viewport.setAttribute(
        "content",
        `${content}, viewport-fit=cover`.replace(/^,\s*/, ""),
      );
    }
  }
}

installPwaTags();
