# Building the APK

The app is a working client today — it plans, drives and takes GPS fixes with no
Streamlit in the loop (`tools/apk_check.py`, 7/7). What is **not** built is the Android
shell: that needs a JDK and the Android SDK, which are not installed on this machine
and which require accepting Google's licences. That acceptance is the one step that is
yours, not mine.

## What already works

```bash
python tools/build_web.py            # var/web: index.html + bundle.mjs + css + vendor
python -m api --host 0.0.0.0         # the API the app talks to
python tools/apk_check.py            # 7 checks: mount, plan, token, sheet, drive, fix
```

`var/web` is the app an APK wraps: the island, its styles, the vendored MapLibre, and
`bridge.js`, which turns the island's `setTriggerValue` into HTTP calls. No island
code changes for the port (ADR 0033).

## The Android shell (needs SDK + JDK)

```bash
# 1. JDK 17 and the Android SDK command-line tools, then accept the licences:
#    https://developer.android.com/studio#command-line-tools-only
sdkmanager --licenses
sdkmanager "platform-tools" "platforms;android-34" "build-tools;34.0.0"

# 2. Capacitor, once:
npm install
npx cap add android      # scaffolds android/, one time, committed to this repo

# 3. Build:
python tools/build_web.py --api http://10.0.2.2:8912   # emulator; a LAN IP for a phone
npx cap sync android
cd android && ./gradlew assembleDebug
# → android/app/build/outputs/apk/debug/app-debug.apk
```

`10.0.2.2` is the host from an Android emulator. On a phone, use the machine's LAN
address and run the API with `--host 0.0.0.0`.

## Three things the APK needs that the PWA did not

1. **A reachable tileset.** `MAPPYMAKEY_TILES_URL` must be an absolute URL the phone
   can fetch: the public mirror, or `static/tiles/za.pmtiles` served by the API host.
   The local extract is served today by Streamlit's `/app/static/tiles/` route, which
   an APK cannot reach.
2. **The API on the network**, not `127.0.0.1`, with `MAPPYMAKEY_API_KEY` set if it is
   going to be more than a phone on a desk. Every request spends provider quota.
3. **The Play Store's data-safety review** — background location earns extra scrutiny
   and needs a written justification (ADR 0033).

## Known gaps, in the order they bite

- **Background navigation**: a foreground service keeps the process, not the WebView's
  JS. Screen-off needs a native geolocation plugin and native TTS. That is the
  time-boxed spike, and it is the reason the APK exists.
- **Stop selection** posts `stop_click` and the bridge ignores it: alternatives for an
  open stop are a server round trip that has not been wired yet.
- **No service worker / offline shell**: the map needs the network for tiles and the
  API for plans. An installed PWA has the same limitation today (ADR 0024).
