#!/usr/bin/env python
"""Read the suggestions users left in the app (ADR 0021).

The Suggestions button in the island writes one JSON file per idea into
``var/suggestions/`` on this machine. This is how they get out of there:

    python tools/suggestions.py                     # newest first, one line each
    python tools/suggestions.py --show 20261206T191500Z-ab12cd34
    python tools/suggestions.py --export            # markdown, ready for an issue
    python tools/suggestions.py --dir /path/inbox   # a deployment's inbox elsewhere

Plain text and plain files on purpose: a suggestion you cannot read without the
app running is a suggestion you will not read.
"""

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import suggestions  # noqa: E402


def _summary(entry, width=76):
    """One line of a suggestion: whitespace collapsed, so a multi-line note fits."""
    text = " ".join(str(entry.get("text", "")).split())
    if len(text) > width:
        text = text[: width - 1] + "…"
    return text


def _when(entry):
    return str(entry.get("at", ""))[:16].replace("T", " ")


def _full(entry):
    lines = [
        f"id      {entry.get('id', '?')}",
        f"at      {_when(entry)}",
        f"context {'after a plan' if (entry.get('context') or {}).get('has_route') else 'no route on screen'}",
        "",
        str(entry.get("text", "")),
    ]
    return "\n".join(lines)


def _markdown(entry, number):
    """A block that can be pasted into an issue without reformatting it."""
    quoted = "\n".join(f"> {line}" if line else ">" for line in str(entry.get("text", "")).splitlines())
    return (
        f"### {number}. {_summary(entry, 70)}\n\n"
        f"{quoted}\n\n"
        f"- filed: {_when(entry)} UTC\n"
        f"- context: {'after a plan' if (entry.get('context') or {}).get('has_route') else 'no route on screen'}\n"
        f"- id: `{entry.get('id', '?')}`"
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dir", default=None, help="an inbox other than the default")
    parser.add_argument("--show", metavar="ID", help="print one suggestion in full")
    parser.add_argument(
        "--export",
        action="store_true",
        help="markdown blocks, ready to paste into an issue",
    )
    args = parser.parse_args(argv)

    found = suggestions.entries(args.dir)

    if args.show:
        chosen = [entry for entry in found if entry.get("id") == args.show]
        if not chosen:
            print(f"no suggestion with id {args.show}")
            return 1
        print(_full(chosen[0]))
        return 0

    if not found:
        print(f"no suggestions in {suggestions.inbox_dir(args.dir)}")
        return 0

    if args.export:
        print("\n\n".join(_markdown(entry, number) for number, entry in enumerate(found, 1)))
        return 0

    for entry in found:
        print(f"{_when(entry)}  {entry.get('id', '?')}  {_summary(entry)}")
    print(f"\n{len(found)} suggestion(s) in {suggestions.inbox_dir(args.dir)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
