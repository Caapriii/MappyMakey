"""Page shell: the phone-width CSS, and the session bookkeeping around it.

Nothing here knows about trips. It exists so ``app.py`` can say what the page
looks like and what state it assumes without carrying 90 lines of CSS.
"""

import streamlit as st

# The map is the app, so the page is as wide as the screen. It used to be pinned to
# 430 px "so a desktop browser shows exactly the layout the driver gets" — which was
# true on a desktop and wrong everywhere else: measured in landscape at 900x430, the
# driver got a 410 px column with half the screen given to page background. The
# island caps its own text panels (the HUD and the sheet), so a wide map is still a
# readable one (ADR 0030).
MOBILE_SHELL_CSS = """
/* The map is the app: the page is one thin bar above it, and the map takes the
   rest of the screen. Tight padding, no page background competing with the map. */
.stMainBlockContainer { max-width: 100%; padding: 0.4rem 0.6rem 0.6rem; }
[data-testid="stHeader"] { display: none; }
[data-testid="stToolbar"] { display: none; }
footer { display: none; }
/* Vertical rhythm Streamlit adds between blocks is dead space on a phone. */
[data-testid="stVerticalBlock"] { gap: 0.4rem; }
"""


def inject_shell_css():
    """Apply the phone shell. Must run after ``st.set_page_config``."""
    st.markdown(f"<style>{MOBILE_SHELL_CSS}</style>", unsafe_allow_html=True)


def install_session_defaults():
    """Keys the page reads before anything has written them."""
    st.session_state.setdefault("route_revision", 0)
    st.session_state.setdefault("selected_route_stop_id", None)


def bump_route_revision():
    """Mark the stored route as new, so caches keyed on it start again.

    The revision is in every selection cache key, so incrementing it is how a
    replanned route invalidates alternatives fetched for the old one.
    """
    st.session_state["route_revision"] += 1


def clear_stop_selection():
    """Drop the selected stop so the map returns to the full route view.

    Also a button callback, so it takes no arguments.
    """
    st.session_state["selected_route_stop_id"] = None
    st.session_state["station_alternatives"] = []
    st.session_state["station_alternative_error"] = None
