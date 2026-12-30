"""Command line."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from . import __version__
from .account import Account, account
from .page import page
from .prices import PRICES, READ_ON, SOURCE, PriceError, load
from .report import all_data, all_text, session_data, session_text
from .transcript import Session, TranscriptError, read


def root() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"


def is_subagent(f: Path) -> bool:
    return "subagents" in f.parts


def find(name: str | None) -> tuple[Path, Session]:
    """A file, a session id or its beginning, or without a name the latest session that has replies."""
    if name and Path(name).is_file():
        return Path(name), read(Path(name))
    files = sorted((f for f in root().glob("**/*.jsonl" if name else "*/*.jsonl") if not name or f.stem.startswith(name)), key=lambda f: -f.stat().st_mtime)
    if name and len({f.stem for f in files}) > 1:
        raise TranscriptError(f"{len(files)} sessions start with {name}. Give more of the id.")
    for f in files:
        try:
            return f, read(f)
        except TranscriptError:
            if name:
                raise
    raise TranscriptError(f"no file and no session called {name} under {root()}" if name else f"no sessions with model replies under {root()}")


def slim(a: Account) -> Account:
    """Forget the texts once the numbers are known, so that hundreds of sessions fit in memory."""
    for b in a.session.blocks:
        b.text, b.lines = "", {}
    a.session.said, a.session.calls, a.session.order = [], [], []
    a.stacks, a.use_stacks = {}, {}
    return a


def many(files: list[Path], table: dict, progress: bool = False) -> tuple[list[Account], int]:
    out, failed, seen = [], 0, set()
    for i, f in enumerate(files, 1):
        if progress and sys.stderr.isatty():
            print(f"\r{i} of {len(files)} files", end="", file=sys.stderr, flush=True)
        try:
            s = read(f)
        except TranscriptError:
            failed += 1
            continue
        a = slim(account(s, table, seen))
        seen |= {r.id for r in s.requests}
        if a.counted:
            out.append(a)
    if progress and sys.stderr.isatty():
        print("\r" + " " * 40 + "\r", end="", file=sys.stderr)
    return out, failed


def one(args: argparse.Namespace, table: dict) -> str:
    f, s = find(args.session)
    a = account(s, table)
    subs, _ = many(sorted((f.with_suffix("") / "subagents").glob("**/*.jsonl")), table)
    d = session_data(a, subs, args.hide_names, args.top)
    if args.html:
        if Path(args.html).suffix.lower() not in (".html", ".htm"):
            raise TranscriptError(f"--html needs a file name that ends in .html, not {args.html}")
        try:
            text = page(a, d)
            with Path(args.html).open("x", encoding="utf-8", errors="replace") as out:
                out.write(text)
        except FileExistsError:
            raise TranscriptError(f"{args.html} exists already. Choose another name or remove it.") from None
        return f"Wrote {args.html}\n"
    return json.dumps(d, ensure_ascii=False, indent=2) + "\n" if args.json else session_text(d)


def every(args: argparse.Namespace, table: dict) -> str:
    since = time.time() - args.days * 86400 if args.days else 0
    # Oldest first, so that a copied request counts where it was made.
    dated = sorted((f.stat().st_mtime, f) for f in root().glob("**/*.jsonl"))
    accounts, failed = many([f for t, f in dated if t >= since], table, progress=True)
    if not accounts:
        raise TranscriptError(f"no sessions with model replies under {root()}" + (f" in the last {args.days:g} days" if args.days else ""))
    mains, subs = [a for a in accounts if not is_subagent(a.session.file)], [a for a in accounts if is_subagent(a.session.file)]
    d = all_data(mains, subs, failed, args.days, args.hide_names, args.top)
    return json.dumps(d, ensure_ascii=False, indent=2) + "\n" if args.json else all_text(d)


def _positive(x: str) -> int:
    if not x.isdigit() or int(x) < 1:
        raise argparse.ArgumentTypeError("needs a whole number from 1")
    return int(x)


def _days(x: str) -> float:
    try:
        v = float(x)
    except ValueError:
        v = -1
    if not 0 <= v < 1e5:
        raise argparse.ArgumentTypeError("needs a number of days, or 0 for all")
    return v


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="gunsal", description="What a Claude Code session carried in its context, and what of it left a visible trace.")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("session", help="one session, by default the latest")
    s.add_argument("session", nargs="?", help="transcript file, session id or the beginning of one")
    out = s.add_mutually_exclusive_group()
    out.add_argument("--html", metavar="FILE", help="write a page with charts to a new file")
    out.add_argument("--json", action="store_true")
    a = sub.add_parser("all", help="all sessions that changed in the last days together")
    a.add_argument("--days", type=_days, default=7, help="files changed in the last DAYS days, each counted whole, 0 for everything (default 7)")
    a.add_argument("--json", action="store_true")
    for x in (s, a):
        x.add_argument("--prices", metavar="FILE", help="JSON file with prices that replace or extend the built-in ones")
        x.add_argument("--hide-names", action="store_true", help="leave out file names, commands and server names, for sharing")
        x.add_argument("--top", type=_positive, default=10, help="rows in the lists (default 10)")
    sub.add_parser("prices", help="print the built-in prices as JSON")
    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = parser().parse_args(argv)
    try:
        if args.command == "prices":
            text = json.dumps(PRICES, indent=2) + "\n"
            print(f"Dollars per million tokens: input, 5-minute cache write, 1-hour cache write, cache read. From {SOURCE}, read on {READ_ON}.", file=sys.stderr)
        else:
            table = load(args.prices)
            text = one(args, table) if args.command == "session" else every(args, table)
    except (TranscriptError, PriceError, OSError) as e:
        print(f"gunsal: {e}", file=sys.stderr)
        return 1
    sys.stdout.write(text)
    return 0
