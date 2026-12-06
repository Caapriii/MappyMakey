# ADR 0021 — Suggestions are user feedback, and they arrive as files

**Status:** Accepted, implemented, driven end to end in a browser.

## Context

ADR 0020 read the word "Suggestions" as *suggestions for the driver* and built a
list of recently planned trips. That was the wrong reading: a Suggestions button in
a product is the user telling the developer how the product should improve. The trip
list was a feature nobody asked for; the channel was the point.

Which leaves the question the design turns on: **how does a suggestion reach me?**
The options, and why each one lost:

| Delivery | Why not |
|---|---|
| A form post to a third-party service | A dependency, an account, and the user's words in someone else's database to answer a question about our code. |
| A prefilled GitHub issue link | Correct destination, wrong audience: a driver in a lay-by does not have a GitHub login, and asking for one is a polite way of not hearing from them. |
| The island posts to the GitHub API with a token | The island runs unsandboxed in the app's own DOM. Anything it holds, the page can read — a token that opens the issue tracker would be a hole, not a feature. |
| Email (`mailto:`) | Hands the text to a mail client, loses it when there is none, and a phone without a mail account is common. |

## Decision

**One JSON file per suggestion, in `var/suggestions/` on the machine serving the
app.** `suggestions.py` writes them; `tools/suggestions.py` reads them.

The reasoning is the deployment: the person who reads a suggestion is the person
running the server. A file on that disk reaches them by definition — no routing, no
credentials to rotate, no second copy of a user's words anywhere. The submission
rides the request the map is already making, so a bad signal delays it rather than
losing it, and nothing about a trip travels with it.

What is stored is the text, a timestamp, and one boolean: whether a route was on
screen when it was written ("the map is blank" means two different things before and
after planning). Not the position, not the trip, not the device.

*"Suggestions"* keeps its name on the button, because that is what the user is being
asked for. The inbox is the implementation.

Refusals stay on the island's side of the wire where they can: an empty box, or one
under three characters, never leaves the browser. The server still enforces the same
floor and a 2 000-character cap, because the browser's copy is advice.

## Consequences

- **Reading them is a command, not a service.** `tools/suggestions.py` lists the
  inbox, `--show <id>` prints one, and `--export` produces markdown blocks ready to
  paste into an issue. An inbox you cannot read without the app running is an inbox
  you will not read.
- **The filename is never derived from what was written.** It is the timestamp plus a
  digest, so a suggestion cannot name a path, escape the directory, or collide with
  another. `tests/test_suggestions.py` pins that with `"../../etc/passwd"`.
- **A hosted deployment must point the inbox somewhere it can write**, via
  `MAPPYMAKEY_SUGGESTIONS_DIR`. If it cannot, the driver is told the submission did
  not save and their words stay in the box — a failure that loses the text silently
  is worse than a failure that says so.
- **`var/suggestions/` is not disposable.** Everything else under `var/` is a cache;
  this is the only directory there that cannot be regenerated, and `.gitignore` says
  so.
- Only the words and one boolean are kept, so there is nothing to redact later.
