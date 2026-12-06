"""Page shell: the phone-width CSS, and the session bookkeeping around it.

Nothing here knows about trips. It exists so ``app.py`` can say what the page
looks like and what state it assumes without carrying 90 lines of CSS.
"""

import streamlit as st

# This is a phone app now. Constrain the page to a phone-width column so a
# desktop browser shows exactly the layout the driver gets, and reclaim the
# vertical space Streamlit spends on chrome.
MOBILE_SHELL_CSS = """
/* The map is the app: the page is one thin bar above it, and the map takes the
   rest of the screen. Tight padding, no page background competing with the map. */
.stMainBlockContainer { max-width: 430px; padding: 0.4rem 0.6rem 0.6rem; }
/* ...except when the screen is a phone on its side, or a head unit. The cap above
   exists so a *desktop window* shows the driver's layout; a 900 px landscape phone
   then got a 430 px column with half its screen empty, which is the opposite of
   "exactly the layout the driver gets". Keyed on height, because wide-and-short is
   what a rotated phone looks like and wide-and-tall is a window. Measured: 900x430
   now draws the map edge to edge. */
@media (max-height: 520px) {
  .stMainBlockContainer { max-width: 100%; padding: 0.2rem 0.4rem 0.4rem; }
}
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
