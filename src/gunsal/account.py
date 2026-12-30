"""Costs, signs of use, the turning point and habits, worked out from a Session."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from itertools import accumulate, chain
from statistics import median

from .prices import rates
from .tokens import KINDS
from .transcript import CATEGORIES, READ, Block, Session

NAME = re.compile(r"[A-Za-z_$][\w$]*(?:[.-][\w$]+)*")
PATH = re.compile(r"(?:(?<![\w.@~-])[\w.@~-]+)?(?:/[\w.@+-]+)+")  # the look-behind keeps long unbroken text from taking forever
NUMBER = re.compile(r"(?<![\w.])\d+(?:[.,:]\d+)*(?![\w])")
MIXED = re.compile(r"[_$.\d-]")
CAMEL = re.compile(r"[a-z][A-Z]")
YEAR = re.compile(r"(?:19|20)\d\d")
COMMON = ("import ", "from ", "#!", "<!DOCTYPE", "<meta", "<html")  # lines that many files share
HANGUL = re.compile(r"[\uac00-\ud7a3]{4,}")
PREFIX = re.compile(r"(?m)^[^\S\n]*\d+(?:\t|\u2192)")

LINE = 30  # shortest line, without spaces at the ends, whose copy counts as use
FRONT = {"system prompt", "tool definitions"}  # stand before everything else in the prompt
FIXED = FRONT | {"instructions and lists"}  # sent at the start, where no growth can be measured
UNKNOWN_ERROR = 0.15  # used when a session is too short to measure its own error; the probe texts were within 15%
SHORT_OUTPUT = 500  # tokens a filtered command output is assumed to keep
SHORT_REPORT = 300  # tokens a subagent report is assumed to take
EDITS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
MARGIN = 20  # lines kept on both sides of the used part of a file


def signs(text: str) -> dict[str, str]:
    """Names, paths, numbers, words and lines that can be recognised when they turn up again.

    Short and round ones are left out, because they also turn up by accident.
    """
    out: dict[str, str] = {}
    for p in PATH.findall(text):
        if len(p) >= 12:
            out[p] = "path"
    for n in set(NAME.findall(text)):
        if len(n) >= 8 and (MIXED.search(n) or CAMEL.search(n)):
            out[n] = "name"
        elif len(n) >= 9:
            out[n.lower()] = "word"
    for n in set(NUMBER.findall(text)):
        digits = "".join(c for c in n if c.isdigit()).strip("0")
        if len(digits) >= 4 and not YEAR.fullmatch(n):
            out[n] = "number"
    for w in HANGUL.findall(text):
        out[w] = "word"
    for x in text.split("\n"):
        x = x.strip()
        if len(x) >= LINE and any(c.isalnum() for c in x) and not x.startswith(COMMON):
            out["\n" + x] = "line"
    return out


@dataclass
class Use:
    level: str = "none"  # none, weak, clear, not judged
    first: int | None = None
    last: int | None = None
    found: Counter = field(default_factory=Counter)
    span: tuple[int, int] | None = None  # first and last used line of a file


@dataclass
class Entry:
    block: Block
    use: Use
    carried: float = 0.0
    dollars: float = 0.0
    requests: int = 0
    habit: str = ""
    saves: float = 0.0
    repeat_of: int | None = None


@dataclass
class Account:
    session: Session
    entries: list[Entry]
    counted: int
    reported: int
    dollars: float
    unpriced: dict[str, int]
    start_gap: float
    start_gap_dollars: float
    growth_gap: float
    growth_gap_dollars: float
    step_error: dict[str, tuple[int, float, float]]
    factors: dict[str, float]
    turning: dict | None
    prompts: list[int]
    stacks: dict[str, list[float]]
    use_stacks: dict[str, list[float]]
    read_tokens: int
    shrinks: int
    growth_gap_absolute: float = 0.0


def _spread(n: int, spans: list[tuple[int, int, float]]) -> list[float]:
    """For each of n requests the sum of the sizes of (enter, leave, size) that it carried."""
    step = [0.0] * (n + 1)
    for enter, leave, size in spans:
        if enter < leave:
            step[enter] += size
            step[leave] -= size
    return [round(x, 6) for x in accumulate(step[:n])]


def _live(s: Session) -> Iterator[Callable[[], Iterator[int]]]:
    """For each request a way to go through the blocks it carried, from the end of the prompt to its front."""
    entering: dict[int, list[int]] = defaultdict(list)
    for i, b in enumerate(s.blocks):
        if b.enter < b.leave:
            entering[b.enter].append(i)
    front: list[int] = []
    rest: list[int] = []
    for q in range(len(s.requests)):
        if s.blocks_leaving.get(q):
            front = [i for i in front if s.blocks[i].leave > q]
            rest = [i for i in rest if s.blocks[i].leave > q]
        new = entering[q]
        front += [i for i in new if s.blocks[i].category in FRONT]
        # A reply is written down as a block after the results of its calls, but stands before them in the prompt.
        rest += sorted((i for i in new if s.blocks[i].category not in FRONT), key=lambda i: s.blocks[i].category not in ("thinking", "replies and tool calls"))
        yield lambda front=front, rest=rest: chain(reversed(rest), reversed(front))


def calibrate(s: Session) -> tuple[dict[str, float], dict[str, tuple[int, float, float]]]:
    """Correct the estimates with the growth of the reported prompt between requests.

    Returns a factor for each kind of text, and per kind: steps, median size of the error, overall error.
    The error is measured on steps that were left out when the factor was fitted (two halves, each tested on the other).
    """
    steps: dict[str, list[tuple[float, float]]] = defaultdict(list)
    new: dict[int, list[Block]] = defaultdict(list)
    for b in s.blocks:
        new[b.enter].append(b)
    for q in range(1, len(s.requests)):
        if s.requests[q].fresh_start or any(b.enter < q for b in s.blocks_leaving.get(q, [])):
            continue
        blocks = new[q]
        if any(b.category in ("images", "system prompt", "tool definitions") for b in blocks):
            continue
        rough = [b for b in blocks if not b.exact]
        guess = sum(b.tokens for b in rough)
        true = s.requests[q].prompt - s.requests[q - 1].prompt - sum(b.tokens for b in blocks if b.exact)
        if guess < 300 or true <= 0:
            continue
        by = Counter()
        for b in rough:
            by[b.kind] += b.tokens
        kind, most = by.most_common(1)[0]
        if most >= 0.6 * guess:
            steps[kind].append((guess, true))

    def fit(rows: list[tuple[float, float]]) -> float:
        return min(2.0, max(0.5, median(t / g for g, t in rows)))

    factors, errors = dict.fromkeys(KINDS, 1.0), {}
    every = [x for v in steps.values() for x in v]
    for kind in KINDS:
        rows = steps[kind]
        if len(rows) >= 8:
            factors[kind] = fit(rows)
            tested = [(g * fit(rows[1 - h :: 2]), t) for h in (0, 1) for g, t in rows[h::2]]
        else:
            if len(every) >= 8:
                factors[kind] = fit(every)
            tested = []
        if tested:
            errors[kind] = (len(rows), median(abs(g / t - 1) for g, t in tested), sum(g for g, _ in tested) / sum(t for _, t in tested) - 1)
    return factors, errors


def find_use(s: Session) -> list[Use]:
    """Look for things that a block brought in, and that were not in the context before, in what the model wrote later."""
    said_signs = [signs(t) for _, t in s.said]
    where: dict[str, list[int]] = defaultdict(list)
    for (q, _), found in zip(s.said, said_signs, strict=True):
        for x in found:
            where[x].append(q)
    edits: dict[str, list[int]] = defaultdict(list)
    for q, tool, given in s.calls:
        if tool in EDITS:
            edits[str(given.get("file_path") or given.get("notebook_path") or "")].append(q)
    uses: list[Use] = [Use() for _ in s.blocks]
    seen: set[str] = set()
    kept: dict[int, dict[str, str]] = {}
    for what, i in s.order:
        if what == "said":
            seen.update(said_signs[i])  # not |= with keys(), which copies the whole set
            continue
        if what == "drop":
            now, replies = s.drops[i]
            kept = {j: x for j, x in kept.items() if s.blocks[j].leave > now}
            seen = {x for v in kept.values() for x in v}
            seen |= {x for (q, _), found in zip(s.said, said_signs, strict=True) if q < replies for x in found}
            continue
        b = s.blocks[i]
        if not b.text:
            uses[i].level = "not judged"
            continue
        text = PREFIX.sub("", b.text) if b.category == "files read" else b.text
        found = signs(text)
        if CATEGORIES[b.category]:
            u = uses[i]
            hits: dict[str, list[int]] = {}
            for x in found:
                if x in seen:
                    continue
                at = [q for q in where.get(x, ()) if b.enter <= q < b.leave]
                if at:
                    hits[x] = at
            changed = [q for q in edits.get(b.path, ()) if b.enter <= q < b.leave] if b.path else []
            u.found = Counter(found[x] for x in hits)
            if changed:
                u.found["edit of the file"] = len(changed)
            solid = u.found["name"] + u.found["path"] + u.found["number"]
            if changed or u.found["line"] or solid >= 3:
                u.level = "clear"
            elif solid or u.found["word"] >= 5:
                u.level = "weak"
            at = [q for v in hits.values() for q in v] + changed
            if u.level != "none":
                u.first, u.last = min(at), max(at)
                if b.lines:
                    used = [n for n, x in b.lines.items() if ("\n" + x.strip()) in hits or any(y in hits for y in signs(x) if found.get(y) != "word")]
                    u.span = (min(used), max(used)) if used else None
        else:
            uses[i].level = "not judged"
        seen.update(found)
        kept[i] = found
    return uses


def _repeats(s: Session) -> dict[int, int]:
    """Results that brought nothing new because an earlier one with the same content was still in the context.

    A command that ran again after an edit is left out: it checked the change, even when it printed the same.
    """
    out: dict[int, int] = {}
    reads: dict[str, list[tuple[int, set[tuple[int, str]]]]] = defaultdict(list)
    same: dict[tuple[str, str, str], int] = {}
    edits = [q for q, tool, _ in s.calls if tool in EDITS]
    for i, b in enumerate(s.blocks):
        if b.tool in READ and b.lines:
            now = set(b.lines.items())
            reads[b.path] = [(j, x) for j, x in reads[b.path] if s.blocks[j].leave > b.enter]
            for j, before in reversed(reads[b.path]):
                if now <= before:
                    out[i] = j
                    break
            else:
                reads[b.path].append((i, now))
        elif b.tool and CATEGORIES[b.category] and b.tokens >= 100:
            key = (b.tool, b.asked, b.text)
            j = same.get(key)
            if j is not None and s.blocks[j].leave > b.enter and not any(s.blocks[j].enter - 1 <= q < b.enter for q in edits):
                out[i] = j
            else:
                same[key] = i
    return out


def _habit(e: Entry, entries: list[Entry], called: set[str], tools_used: set[str]) -> tuple[str, float]:
    """The one habit that would have avoided most of this block, and the share of it that would go."""
    b, t = e.block, e.block.tokens
    if e.repeat_of is not None:
        # needed again from the request on in which a compaction or rewind had removed the first copy
        return "repeat", (min(b.leave, entries[e.repeat_of].block.leave) - b.enter) / max(1, b.leave - b.enter)
    if b.server and b.category in ("tool definitions", "instructions and lists"):
        return ("server " + b.server, 1.0) if b.server not in called else ("", 0.0)
    if b.label == "skill listing" and "Skill" not in tools_used:
        return "skills", 1.0
    if b.category == "files read" and b.tool in READ and b.whole and len(b.lines) >= 100:
        if e.use.span:
            low, high = e.use.span
            part = min(len(b.lines), high - low + 1 + 2 * MARGIN) / len(b.lines)
            return ("range", 1 - part) if part <= 0.5 else ("", 0.0)
    if e.use.level != "none":
        return "", 0.0
    if b.category == "command output" and t >= 2 * SHORT_OUTPUT:
        return "filter", 1 - SHORT_OUTPUT / t
    if b.category in ("search and web results", "other tool results", "files read") and t >= 5 * SHORT_REPORT:
        return "subagent", 1 - SHORT_REPORT / t
    return "", 0.0


def _turning(s: Session, entries: list[Entry]) -> tuple[dict | None, list[float], list[float]]:
    """The earliest request from which, until the end, at least half of the judged context was never visibly used again."""
    n = len(s.requests)
    judged = [(e.block, e.block.enter if e.use.last is None else e.use.last + 1) for e in entries if e.use.level != "not judged"]
    idle = _spread(n, [(since, b.leave, b.tokens) for b, since in judged])
    later = _spread(n, [(b.enter, since, b.tokens) for b, since in judged])
    start = n
    while start and idle[start - 1] >= later[start - 1] and idle[start - 1] > 0:
        start -= 1
    if n - start < 10 or idle[start] < 5000:
        # move forward to the first request that carries enough to matter
        start = next((q for q in range(start, n) if idle[q] >= 5000), n)
        if n - start < 10:
            return None, idle, later
    carried = sum(b.tokens * (b.leave - start) for b, since in judged if since <= start < b.leave)
    return {"request": start + 1, "idle_tokens": idle[start], "judged_tokens": idle[start] + later[start], "requests_after": n - start, "carried_after": carried}, idle, later


def account(s: Session, table: dict[str, list[float]], skip: set[str] | None = None) -> Account:
    """Work everything out. Requests whose id is in skip were counted in another file and cost nothing here."""
    skip = skip or set()
    s.blocks_leaving = defaultdict(list)
    for b in s.blocks:
        s.blocks_leaving[b.leave].append(b)
    factors, errors = calibrate(s)
    for b in s.blocks:
        if not b.exact and b.category not in FIXED:
            b.tokens *= factors[b.kind]
    entries = [Entry(b, u) for b, u in zip(s.blocks, find_use(s), strict=True)]
    for i, j in _repeats(s).items():
        entries[i].repeat_of = j
    n = len(s.requests)
    total = Account(s, entries, 0, 0, 0.0, {}, 0.0, 0.0, 0.0, 0.0, errors, factors, None, [], {}, {}, 0, 0)
    spans: dict[str, list[tuple[int, int, float]]] = {c: [] for c in CATEGORIES}
    for b in s.blocks:
        spans[b.category].append((b.enter, b.leave, b.tokens))
    total.stacks = {c: _spread(n, x) for c, x in spans.items()}
    sizes = [sum(x) for x in zip(*total.stacks.values(), strict=True)]
    total.stacks["not explained"] = [r.prompt - x for r, x in zip(s.requests, sizes, strict=True)]
    gap0 = total.stacks["not explained"][0]
    counted, read_prices = [0], [0.0]  # sums over the requests before each one
    for q, (r, known, ids) in enumerate(zip(s.requests, sizes, _live(s), strict=True)):
        gap = r.prompt - known
        total.prompts.append(r.prompt)
        total.shrinks += bool(q and r.prompt < s.requests[q - 1].prompt and not r.fresh_start)
        counted.append(counted[-1] + (r.id not in skip))
        read_prices.append(read_prices[-1])
        if r.id in skip:
            continue
        total.counted += 1
        total.reported += r.prompt
        total.read_tokens += r.read
        total.start_gap += gap0
        total.growth_gap += gap - gap0
        total.growth_gap_absolute += abs(gap - gap0)
        price = rates(table, r.model, r.prompt, r.fast, r.us_only)
        if price is None:
            total.unpriced[r.model] = total.unpriced.get(r.model, 0) + 1
            price = [0.0] * 4
        # The prompt is read from the front: cached part, then newly written part, then the rest.
        # Blocks are laid out in order and stretched so that they fill the reported size.
        cost = (r.input * price[0] + r.write_5m * price[1] + r.write_1h * price[2] + r.read * price[3]) / 1e6
        total.dollars += cost
        written = r.write_5m + r.write_1h
        write_price = (r.write_5m * price[1] + r.write_1h * price[2]) / written if written else 0.0
        front = min(max(gap0, 0.0), r.prompt)
        stretch = (r.prompt - front) / known if known else 0.0

        def paid(a: float, b: float, r=r, written=written, price=price, write_price=write_price) -> float:
            in_cache = max(0.0, min(b, r.read) - a)
            in_write = max(0.0, min(b, r.read + written) - max(a, r.read))
            return in_cache * price[3] + in_write * write_price + max(0.0, b - a - in_cache - in_write) * price[0]

        explained = 0.0
        if stretch:
            # Every block gets the price of the cached part. Those at the end, behind the cached part, get the difference.
            read_prices[-1] += price[3]
            explained = known * price[3] / 1e6
            end = float(r.prompt)
            for i in ids():
                if end <= r.read:
                    break
                at = end - entries[i].block.tokens * stretch
                more = (paid(at, end) / stretch - entries[i].block.tokens * price[3]) / 1e6
                entries[i].dollars += more
                explained += more
                end = at
        start = paid(0.0, front) / 1e6
        total.start_gap_dollars += start
        total.growth_gap_dollars += cost - explained - start
    for e in entries:
        b = e.block
        if b.enter < b.leave:
            e.requests = counted[b.leave] - counted[b.enter]
            e.carried = b.tokens * e.requests
            e.dollars += b.tokens * (read_prices[b.leave] - read_prices[b.enter]) / 1e6
    called = {c.split("__")[1] for _, c, _ in s.calls if c.startswith("mcp__") and c.count("__") >= 2}
    called |= {re.sub(r"[^\w-]", "_", x) for x in called}
    tools_used = {c for _, c, _ in s.calls}
    for e in entries:
        e.block.server = re.sub(r"[^\w-]", "_", e.block.server)
        e.habit, share = _habit(e, entries, called, tools_used)
        e.saves = share
    total.turning, idle, later = _turning(s, entries)
    total.use_stacks = {
        "visibly used later": later,
        "no visible use from here on": idle,
        "not judged or not explained": [max(0.0, p - a - c) for p, a, c in zip(total.prompts, idle, later, strict=True)],
    }
    return total


HABITS = {
    "repeat": ("Do not read or run the same thing again while it is still in the context", "size"),
    "range": ("Read a range (offset and limit) instead of the whole file", "upper"),
    "filter": ("Pipe long command output through a filter or into a file (assumes 500 tokens would do)", "upper"),
    "subagent": ("Hand broad searches and large reads to a subagent that reports back (assumes a 300 token report)", "upper"),
    "server": ("Turn off MCP servers that were never called: ", "size"),
    "skills": ("Trim the skill list, the model called no skill", "size"),
}


def habits(accounts: list[Account]) -> list[dict]:
    """Savings by habit, largest first. Each block counts for one habit, so these rows can be added up."""
    rows: dict[str, dict] = {}
    for a in accounts:
        for e in a.entries:
            if not e.habit or not e.requests:
                continue
            key = e.habit.split(" ")[0]
            err = a.step_error.get(e.block.kind, (0, UNKNOWN_ERROR, 0.0))[1]
            row = rows.setdefault(key, {"habit": key, "advice": HABITS[key][0], "blocks": 0, "carried": 0.0, "low": 0.0, "high": 0.0, "dollars": 0.0, "servers": Counter()})
            saved = e.carried * e.saves
            row["blocks"] += 1
            row["carried"] += saved
            # A repeated command may have been run to see whether something had changed.
            upper = HABITS[key][1] == "upper" or (key == "repeat" and e.block.category != "files read")
            row["low"] += 0.0 if upper else saved * (1 - min(err, 1.0))
            row["high"] += saved if upper else saved * (1 + err)
            row["dollars"] += e.dollars * e.saves
            if key == "server":
                row["servers"][e.habit.split(" ", 1)[1]] += saved
    for row in rows.values():
        names = [n for n, _ in row.pop("servers").most_common()]
        if names:
            row["advice"] += ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
    return sorted(rows.values(), key=lambda r: -r["carried"])


def by_category(accounts: list[Account]) -> list[dict]:
    rows = {c: {"category": c, "blocks": 0, "size": 0.0, "carried": 0.0, "dollars": 0.0, "no_visible_use": 0.0, "judged": CATEGORIES[c]} for c in CATEGORIES}
    for a in accounts:
        for e in a.entries:
            if not e.requests:
                continue
            row = rows[e.block.category]
            row["blocks"] += 1
            row["size"] += e.block.tokens
            row["carried"] += e.carried
            row["dollars"] += e.dollars
            if e.use.level == "none":
                row["no_visible_use"] += e.carried
    return sorted((r for r in rows.values() if r["blocks"]), key=lambda r: -r["carried"])
