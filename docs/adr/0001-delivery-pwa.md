# ADR 0001 — Ship a PWA, keep Streamlit as an ops console

**Status:** Accepted (Phase 0)

## Context
The current app is Streamlit: a single-user, server-rendered analyst tool. It
has no mobile/offline story, which a long-distance driving companion needs.

## Decision
- The **product client** will be an installable PWA (React + MapLibre GL +
  PMTiles), served by a FastAPI backend.
- Streamlit **stays** as an internal ops/debug console for spot-checking routes;
  it is not on the product path.
- The engine moves behind the framework-free `core/` package so both front ends
  share one implementation.

## Consequences
- Phase 0 establishes `core/` with no Streamlit import (enforced by a test).
- App logic must not leak into `app.py`; put reusable logic in `core/`.
- The PWA rewrite is client-only; the intelligence is reused.
