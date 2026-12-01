"""Every configured API key must be redactable from anything user-facing.

Provider errors reach `st.error()` and the on-screen warning rows, so a key that
`redact_secrets()` does not know about is one stack trace away from being shown
to whoever is looking at the phone.
"""

import pytest

import routing


KEYS = {
    "ORS_API_KEY": "ors-key-0123456789abcdef",
    "GEOAPI_API_KEY": "geoapify-key-0123456789abcdef",
    "TOMTOM_API_KEY": "tomtom-key-0123456789abcdef",
}


@pytest.fixture(autouse=True)
def _configured_keys(monkeypatch):
    for name, value in KEYS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(routing, "API_KEY", KEYS["ORS_API_KEY"])
    yield


@pytest.mark.parametrize("name", sorted(KEYS))
def test_every_configured_key_is_redacted(name):
    value = KEYS[name]

    cleaned = routing.redact_secrets(f"failed with key {value} in the URL")

    assert value not in cleaned
    assert "[redacted]" in cleaned


@pytest.mark.parametrize("name", sorted(KEYS))
def test_url_encoded_keys_are_redacted(name):
    from urllib.parse import quote

    encoded = quote(KEYS[name], safe="")

    assert KEYS[name] not in routing.redact_secrets(encoded)
    assert encoded not in routing.redact_secrets(encoded)


def test_the_variable_names_are_all_covered():
    assert set(KEYS) <= set(routing.SECRET_ENV_VARS)


def test_redaction_is_safe_when_a_key_is_missing(monkeypatch):
    monkeypatch.delenv("TOMTOM_API_KEY", raising=False)

    assert routing.redact_secrets("nothing secret here") == "nothing secret here"
