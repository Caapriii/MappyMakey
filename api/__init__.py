"""The HTTP API the app talks to when it is not inside Streamlit.

`api.server` is the whole surface: a plan, its second phase, a recalculation, a live
traffic poll and a suggestion. The payload it answers with is the same contract the
Streamlit island receives (`docs/payload.md`), produced by the same
`page_model.build_map_payload` — which is why the client inside the APK is the
unchanged island (ADR 0033).
"""
