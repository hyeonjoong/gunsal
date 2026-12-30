"""The report as data and as text."""

from __future__ import annotations

from statistics import median

from . import __version__
from .account import LINE, UNKNOWN_ERROR, Account, Entry, by_category, habits
from .prices import READ_ON, SOURCE
from .tokens import KINDS

NOTE = (
    "No visible use is not proof that a block was useless. It means that no line, name, number or path the block brought in "
    "turned up in later replies, commands or edits. A log that was read and found to be fine looks the same as one that was ignored."
)


def short(n: float) -> str:
    sign, n = "-" if n < 0 else "", abs(n)
    if n >= 999_500:
        return f"{sign}{n / 1e6:.1f}M"
    if n >= 9_950:
        return f"{sign}{n / 1e3:.0f}k"
    return f"{sign}{n / 1e3:.1f}k" if n >= 1000 else f"{sign}{n:.0f}"


def money(x: float) -> str:
    x = 0.0 if abs(x) < 0.0005 else x
    return f"${x:.2f}" if abs(x) >= 0.995 else f"${x:.3f}"


def count(n: int, what: str) -> str:
    return f"{n} {what}" + ("" if n == 1 else "s")


def names(a: Account, hide: bool) -> dict[int, str]:
    number: dict[str, int] = {}
    out = {}
    for e in a.entries:
        number[e.block.category] = number.get(e.block.category, 0) + 1
        out[id(e)] = f"{e.block.category} no. {number[e.block.category]}" if hide else e.block.label
    return out


def _row(e: Entry, label: str) -> dict:
    return {
        "block": label,
        "category": e.block.category,
        "tokens": round(e.block.tokens),
        "first_request": e.block.enter + 1,
        "requests": e.requests,
        "carried": round(e.carried),
        "dollars": round(e.dollars, 6),
    }


def _habit_rows(accounts: list[Account], hide: bool) -> list[dict]:
    rows = habits(accounts)
    for r in rows:
        for k in ("carried", "low", "high"):
            r[k] = round(r[k])
        r["dollars"] = round(r["dollars"], 6)
        if hide and r["habit"] == "server":
            r["advice"] = "Turn off MCP servers that were never called"
    return rows


def _totals(accounts: list[Account]) -> dict:
    reported = sum(a.reported for a in accounts)
    unpriced: dict[str, int] = {}
    for a in accounts:
        for m, n in a.unpriced.items():
            unpriced[m] = unpriced.get(m, 0) + n
    explained = sum(e.carried for a in accounts for e in a.entries)
    return {
        "requests": sum(a.counted for a in accounts),
        "carried_reported": reported,
        "carried_estimated": round(explained),
        "unexplained_from_start": round(sum(a.start_gap for a in accounts)),
        "unexplained_growth": round(sum(a.growth_gap for a in accounts)),
        "unexplained_growth_without_signs": round(sum(a.growth_gap_absolute for a in accounts)),
        "unexplained_from_start_dollars": round(sum(a.start_gap_dollars for a in accounts), 6),
        "unexplained_growth_dollars": round(sum(a.growth_gap_dollars for a in accounts), 6),
        "from_cache": sum(a.read_tokens for a in accounts),
        "input_dollars": round(sum(a.dollars for a in accounts), 6),
        "requests_without_price": unpriced,
        "prices": {"source": SOURCE, "read_on": READ_ON},
    }


def _categories(accounts: list[Account]) -> list[dict]:
    return [{k: (round(v, 6) if k == "dollars" else round(v) if isinstance(v, float) else v) for k, v in r.items()} for r in by_category(accounts)]


def _errors(accounts: list[Account]) -> dict[str, dict]:
    out = {}
    for kind in KINDS:
        rows = [a.step_error[kind] for a in accounts if kind in a.step_error]
        if rows:
            out[kind] = {
                "sessions": len(rows),
                "steps": sum(r[0] for r in rows),
                "median_error": round(median(r[1] for r in rows), 4),
                "overall_error": round(median(r[2] for r in rows), 4),
                "factor": round(median(a.factors[kind] for a in accounts if kind in a.step_error), 4),
            }
    return out


def session_data(a: Account, subagents: list[Account] | None = None, hide: bool = False, top: int = 10) -> dict:
    label = names(a, hide)
    unused = sorted((e for e in a.entries if e.use.level == "none" and e.requests and e.repeat_of is None), key=lambda e: -e.carried)
    repeats = sorted((e for e in a.entries if e.repeat_of is not None and e.requests), key=lambda e: -e.carried)
    turning = None
    if a.turning:
        turning = {k: round(v) for k, v in a.turning.items()}
    subs = subagents or []
    return {
        "gunsal": __version__,
        "session": "hidden" if hide else a.session.file.as_posix(),
        "models": sorted({r.model for r in a.session.requests}),
        "compactions": len(a.session.compactions),
        "rewinds": a.session.rewinds,
        "unrecorded_shrinks": a.shrinks,
        "lines_not_read": a.session.bad_lines,
        "totals": _totals([a]),
        "categories": _categories([a]),
        "no_visible_use": [_row(e, label[id(e)]) for e in unused[:top]],
        "no_visible_use_blocks": len(unused),
        "repeats": [_row(e, label[id(e)]) | {"same_as_request": a.entries[e.repeat_of].block.enter + 1} for e in repeats[:top]],
        "turning_point": turning,
        "habits": _habit_rows([a], hide),
        "estimate_error": _errors([a]),
        "subagents": {"files": len(subs), "requests": sum(x.counted for x in subs), "carried_reported": sum(x.reported for x in subs), "input_dollars": round(sum(x.dollars for x in subs), 6)},
        "note": NOTE,
    }


def all_data(mains: list[Account], subs: list[Account], failed: int, days: float, hide: bool = False, top: int = 10) -> dict:
    every = mains + subs
    ranked = sorted(every, key=lambda a: -sum(e.carried for e in a.entries if e.use.level == "none"))
    sessions = []
    for i, a in enumerate(ranked[:top], 1):
        sessions.append(
            {
                "session": f"session {i}" if hide else a.session.file.stem,
                "requests": a.counted,
                "carried_reported": a.reported,
                "no_visible_use": round(sum(e.carried for e in a.entries if e.use.level == "none")),
                "input_dollars": round(a.dollars, 6),
                "turning_point": a.turning["request"] if a.turning else None,
            }
        )
    return {
        "gunsal": __version__,
        "days": days,
        "sessions": len(mains),
        "subagent_files": len(subs),
        "files_without_replies": failed,
        "totals": _totals(every),
        "subagent_totals": _totals(subs),
        "categories": _categories(every),
        "top_sessions": sessions,
        "habits": _habit_rows(every, hide),
        "estimate_error": _errors(every),
        "note": NOTE,
    }


def table(head: list[str], rows: list[list[str]]) -> list[str]:
    """First column left, the others right."""
    if not rows:
        return []
    wide = [max(len(r[i]) for r in [head, *rows]) for i in range(len(head))]
    return ["  ".join(x.ljust(w) if i == 0 else x.rjust(w) for i, (x, w) in enumerate(zip(r, wide, strict=True))).rstrip() for r in [head, *rows]]


def _head(t: dict) -> list[str]:
    n = t["carried_reported"]
    out = [f"Carried in total: {short(n)} input tokens over {count(t['requests'], 'request')}, {t['from_cache'] / n:.0%} of them read from the cache." if n else "No input tokens reported."]
    out.append(f"Input cost at list prices: {money(t['input_dollars'])} (prices read on {t['prices']['read_on']}, not a bill).")
    if t["requests_without_price"]:
        out.append("No price for " + ", ".join(f"{m} ({k} requests)" for m, k in sorted(t["requests_without_price"].items())) + ". Their dollars are missing. Add them with --prices.")
    return out


def _where(d: dict) -> list[str]:
    t, n = d["totals"], d["totals"]["carried_reported"] or 1
    rows = []
    for r in d["categories"]:
        unused = f"{r['no_visible_use'] / r['carried']:.0%}" if r["judged"] and r["carried"] else "-"
        rows.append([r["category"], str(r["blocks"]), short(r["size"]), short(r["carried"]), f"{r['carried'] / n:.1%}", money(r["dollars"]), unused])
    rows.append(["not explained, since the start", "", "", short(t["unexplained_from_start"]), f"{t['unexplained_from_start'] / n:.1%}", money(t["unexplained_from_start_dollars"]), "-"])
    rows.append(["not explained, added later", "", "", short(t["unexplained_growth"]), f"{t['unexplained_growth'] / n:.1%}", money(t["unexplained_growth_dollars"]), "-"])
    rows.append(["reported by the API", "", "", short(t["carried_reported"]), "100.0%", money(t["input_dollars"]), ""])
    out = ["Where the tokens went", *table(["", "blocks", "size", "carried", "share", "cost", "no visible use"], rows)]
    out.append(f"Too high and too low can cancel out. Without signs, the remainder added later is {t['unexplained_growth_without_signs'] / n:.1%}.")
    return [*out, "Carried is the size times the number of requests that included it. A negative remainder means the estimates came out too high."]


def _habits(d: dict) -> list[str]:
    if not d["habits"]:
        return ["What would have carried less", "Nothing large enough to suggest."]
    out = ["What would have carried less"]
    for h in d["habits"]:
        size = f"{short(h['low'])} to {short(h['high'])}" if h["low"] else f"at most {short(h['high'])}"
        out.append(f"- {h['advice']}. {count(h['blocks'], 'block')}, {size} carried tokens, about {money(h['dollars'])}" + (" at most." if not h["low"] else "."))
    out.append("Each block counts once, so these add up. A range covers the error of the size estimate. At most means: if the part left out did not matter.")
    return out


def _error_lines(d: dict) -> list[str]:
    out = ["How good the estimates are"]
    for kind in KINDS:
        e = d["estimate_error"].get(kind)
        if e:
            out.append(
                f"- {kind}: typical error {e['median_error']:.0%} per step, {e['overall_error']:+.0%} overall, on {e['steps']} steps not used for fitting them (sizes multiplied by {e['factor']:.2f})."
            )
        else:
            out.append(f"- {kind}: not enough steps to measure the error here. {UNKNOWN_ERROR:.0%} is assumed.")
    return out


def _blocks(rows: list[dict]) -> list[str]:
    head = ["block", "size", "since request", "carried by", "carried", "cost"]
    return table(head, [[r["block"], short(r["tokens"]), str(r["first_request"]), str(r["requests"]), short(r["carried"]), money(r["dollars"])] for r in rows])


def session_text(d: dict) -> str:
    t = d["totals"]
    out = [f"Session {d['session']}", *_head(t)]
    bits = [count(d["compactions"], "compaction")]
    if d["rewinds"]:
        bits.append(f"{d['rewinds']} rewound")
    s = d["subagents"]
    if s["files"]:
        bits.append(f"{count(s['files'], 'subagent')} with {count(s['requests'], 'request')}, {short(s['carried_reported'])} tokens and {money(s['input_dollars'])} of their own, not included below")
    out.append("; ".join(bits) + ".")
    if d["unrecorded_shrinks"]:
        out.append(f"The prompt shrank {count(d['unrecorded_shrinks'], 'time')} without a record of what was removed. Blocks may be counted for longer than they stayed.")
    if d["lines_not_read"]:
        out.append(f"{d['lines_not_read']} lines of the file could not be read.")
    out += ["", *_where(d), "", f"Largest blocks with no visible use ({len(d['no_visible_use'])} of {d['no_visible_use_blocks']})"]
    out += _blocks(d["no_visible_use"]) or ["None."]
    out += ["", "Read or run again while the same content was still there"]
    out += _blocks(d["repeats"]) or ["None."]
    out += ["", "Where most results were no longer visibly used"]
    p = d["turning_point"]
    if p:
        out.append(
            f"From request {p['request']} to the end, at least half of the results, files and pastes in the context were never visibly used again. "
            f"At that point it was {short(p['idle_tokens'])} of {short(p['judged_tokens'])} tokens. The {p['requests_after']} requests from there carried them for {short(p['carried_after'])} tokens. "
            "Compacting or starting fresh there saves at most that much, minus the summary. This overlaps with the list below."
        )
    else:
        out.append("No such point: less than 5k idle tokens, or fewer than 10 requests after it.")
    out += ["", *_habits(d), "", *_error_lines(d), "", d["note"], f"A copied line needs {LINE} characters to count."]
    return "\n".join(out) + "\n"


def all_text(d: dict) -> str:
    when = f"last {d['days']:g} days" if d["days"] else "all time"
    out = [f"{count(d['sessions'], 'session')} and {count(d['subagent_files'], 'subagent file')}, {when}", *_head(d["totals"])]
    s = d["subagent_totals"]
    if d["subagent_files"]:
        out.append(f"Subagents carried {short(s['carried_reported'])} of these tokens in {s['requests']} requests ({money(s['input_dollars'])}).")
    if d["files_without_replies"]:
        out.append(f"{d['files_without_replies']} files had no model replies and were left out.")
    out += ["Requests copied into a second file by resuming or forking are counted once.", "", *_where(d), "", "Sessions that carried the most without visible use"]
    rows = [[r["session"], str(r["requests"]), short(r["carried_reported"]), short(r["no_visible_use"]), money(r["input_dollars"]), str(r["turning_point"] or "-")] for r in d["top_sessions"]]
    out += table(["session", "requests", "carried", "no visible use", "cost", "turning point"], rows)
    out += ["", *_habits(d), "", *_error_lines(d), "", d["note"]]
    return "\n".join(out) + "\n"
