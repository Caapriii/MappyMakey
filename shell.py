"""Page shell: the phone-width CSS, and the session bookkeeping around it.

Nothing here knows about trips. It exists so ``app.py`` can say what the page
looks like and what state it assumes without carrying 90 lines of CSS.
"""

import streamlit as st

# This is a phone app now. Constrain the page to a phone-width column so a
# desktop browser shows exactly the layout the driver gets, and reclaim the
# vertical space Streamlit spends on chrome.
MOBILE_SHELL_CSS = """
.stMainBlockContainer { max-width: 430px; padding: 0.5rem 0.75rem 4rem; }
[data-testid="stHeader"] { display: none; }
[data-testid="stToolbar"] { display: none; }
footer { display: none; }
"""

# Google-branded styling for the single link button in the stop panel. Scoped
# to its widget key so no other element is affected.
GOOGLE_MAPS_BUTTON_CSS = """
<style>
div[class*="-maps-link"] a[data-testid="stLinkButton"],
div[class*="_maps_link"] a[data-testid="stLinkButton"] {
    background:
        linear-gradient(#4285F4, #4285F4) padding-box,
        linear-gradient(
            90deg,
            #4285F4 0 25%,
            #EA4335 25% 50%,
            #FBBC05 50% 75%,
            #34A853 75% 100%
        ) border-box !important;
    border: 2px solid transparent !important;
    font-weight: 600;
}
div[class*="-maps-link"] a[data-testid="stLinkButton"],
div[class*="-maps-link"] a[data-testid="stLinkButton"] *,
div[class*="_maps_link"] a[data-testid="stLinkButton"],
div[class*="_maps_link"] a[data-testid="stLinkButton"] * {
    color: #FFFFFF !important;
}
div[class*="-maps-link"] a[data-testid="stLinkButton"]:hover,
div[class*="_maps_link"] a[data-testid="stLinkButton"]:hover {
    background:
        linear-gradient(#3367D6, #3367D6) padding-box,
        linear-gradient(
            90deg,
            #4285F4 0 25%,
            #EA4335 25% 50%,
            #FBBC05 50% 75%,
            #34A853 75% 100%
        ) border-box !important;
}
</style>
"""


def inject_shell_css():
    """Apply the phone shell. Must run after ``st.set_page_config``."""
    st.markdown(f"<style>{MOBILE_SHELL_CSS}</style>", unsafe_allow_html=True)
    st.markdown(GOOGLE_MAPS_BUTTON_CSS, unsafe_allow_html=True)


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
