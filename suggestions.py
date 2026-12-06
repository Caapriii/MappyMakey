"""User suggestions about the app, and where they arrive.

The island's Suggestions button is not a feature of the trip — it is a channel
*out* of it, and a channel needs somewhere to land. The decision (ADR 0021):

    one JSON file per suggestion, in an inbox on the machine serving the app.

Why this way, rather than a form post to somebody's service or a prefilled GitHub
issue:

* **The reader is the person running the app.** That is who a suggestion is for,
  and the inbox is on their disk. No routing to configure, no account to connect.
* **No account for the person with the idea.** A driver does not have a GitHub
  login on their phone in a lay-by, and asking for one is a way of not hearing
  from them.
* **No credential in the browser.** Anything the island holds, the page can read:
  a token that opens an issue tracker would be a hole, not a feature. The island
  sends text over the trigger it already has; the *server* writes the file.
* **The phone's connection is not the app's.** Delivery rides the request the map
  is already making, so a bad signal delays a suggestion rather than losing it.

`tools/suggestions.py` reads the inbox: list, show, export as a paste-ready issue.
``MAPPYMAKEY_SUGGESTIONS_DIR`` points it elsewhere if the app is ever hosted for
other people.
"""

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

# A suggestion is a thought, not a document. The cap is what stops one request
# from filling a disk; the floor is what stops an empty box being a submission.
MAX_CHARS = 2000
MIN_CHARS = 3

SCHEMA_VERSION = 1
ENV_DIR = "MAPPYMAKEY_SUGGESTIONS_DIR"
DEFAULT_DIR = Path(__file__).resolve().parent / "var" / "suggestions"

# Session keys, named so the trigger and the payload cannot drift apart.
REQUEST_KEY = "suggestion-request"
RESULT_KEY = "suggestion-result"
LAST_REQUEST_KEY = "last_suggestion_request"


class SuggestionRejected(Exception):
    """The text cannot be accepted. The message is written for the driver."""


def inbox_dir(directory=None):
    """The folder suggestions are written to (and read from)."""
    if directory is not None:
        return Path(directory)
    configured = (os.getenv(ENV_DIR) or "").strip()
    return Path(configured) if configured else DEFAULT_DIR


def clean(text):
    """The suggestion as it will be stored: the driver's words, nothing else.

    Control characters are dropped rather than escaped — an invisible byte in a
    terminal, or a NUL in a JSON reader, turns a suggestion into noise. Newlines
    and tabs are prose and stay.
    """
    if text is None:
        raise SuggestionRejected("Write a suggestion first.")
    if not isinstance(text, str):
        text = str(text)
    kept = "".join(
        character for character in text if character >= " " or character in "\n\t"
    )
    kept = "\n".join(line.rstrip() for line in kept.strip().splitlines()).strip()
    if len(kept) < MIN_CHARS:
        raise SuggestionRejected("Write a suggestion first.")
    if len(kept) > MAX_CHARS:
        raise SuggestionRejected(f"Keep it under {MAX_CHARS} characters.")
    return kept


def _context(context):
    """What travels with the words: almost nothing, and nothing personal.

    Whether a route was on screen is the one fact that helps triage ("the map is
    blank" means two different things before and after planning) and it says
    nothing about where the driver is or where they were going.
    """
    context = context or {}
    return {"has_route": bool(context.get("has_route"))}


def record(text, *, seq=None, context=None, directory=None, now=None):
    """Store one suggestion and return the record that was written.

    Raises :class:`SuggestionRejected` for text the driver can fix, and ``OSError``
    when the inbox cannot be written (a read-only deployment, a full disk).
    """
    cleaned = clean(text)
    written_at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    stamp = written_at.strftime("%Y%m%dT%H%M%SZ")
    # The filename is the time and a digest of the text: never a slug of what the
    # driver wrote, so a suggestion cannot name a path or collide with one.
    digest = hashlib.sha256(f"{stamp}\0{cleaned}".encode()).hexdigest()[:8]
    entry_id = f"{stamp}-{digest}"
    entry = {
        "schema_version": SCHEMA_VERSION,
        "id": entry_id,
        "at": written_at.isoformat(timespec="seconds"),
        "text": cleaned,
        "seq": seq,
        "context": _context(context),
    }

    folder = inbox_dir(directory)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{entry_id}.json"
    # Written beside the target and renamed: a reader never sees half a file.
    staging = target.with_suffix(".json.part")
    staging.write_text(
        json.dumps(entry, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    os.replace(staging, target)
    return entry


def entries(directory=None):
    """Every suggestion in the inbox, newest first.

    A file that cannot be read is skipped rather than raised: one corrupt entry
    must not hide the rest of the inbox from the person reading it.
    """
    folder = inbox_dir(directory)
    if not folder.is_dir():
        return []
    found = []
    for path in folder.glob("*.json"):
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(entry, dict) and entry.get("text"):
            found.append(entry)
    found.sort(key=lambda entry: str(entry.get("at", "")), reverse=True)
    return found
