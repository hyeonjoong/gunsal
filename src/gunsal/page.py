"""One self-contained HTML page for a session."""

from __future__ import annotations

import json
from html import escape

from .account import Account
from .report import money, short

GROUPS = {
    "files read": ["files read"],
    "command output": ["command output"],
    "other results": ["search and web results", "subagent reports", "other tool results"],
    "thinking": ["thinking"],
    "replies and tool calls": ["replies and tool calls"],
    "system, tools and instructions": ["system prompt", "tool definitions", "instructions and lists"],
    "messages, images and the rest": ["typed messages", "pasted text", "images", "reminders and hooks", "compaction summary"],
    "not explained": ["not explained"],
}
COLORS = ["s1", "s2", "s3", "s4", "s5", "s6", "s7", "s0"]
WIDE, HIGH, COLUMNS = 720, 240, 300

CSS = """
:root{color-scheme:light dark;--bg:#fff;--ink:#191919;--soft:#666;--line:#ddd;--s0:#b5b5b5;--s1:#257de0;--s2:#f47230;--s3:#00b894;--s4:#f2a600;--s5:#ee7fac;--s6:#008a17;--s7:#6a4ce2}
@media (prefers-color-scheme:dark){:root{--bg:#191919;--ink:#efefef;--soft:#9c9c9c;--line:#3a3a3a;
--s0:#6b6b6b;--s1:#338ced;--s2:#e76624;--s3:#00a888;--s4:#d28e05;--s5:#e24d8b;--s6:#0aac23;--s7:#9887ef}}
*{box-sizing:border-box}
body{margin:0 auto;max-width:900px;padding:20px 16px 48px;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,sans-serif}
h1{font-size:1.5rem;margin:0 0 4px}h2{font-size:1.1rem;margin:32px 0 8px}
p{margin:6px 0}.soft{color:var(--soft);font-size:.88rem}.path{overflow-wrap:anywhere}
.chart{position:relative;touch-action:pan-y}
svg{display:block;width:100%;height:240px;border-bottom:1px solid var(--soft)}
.ends{display:flex;justify-content:space-between;color:var(--soft);font-size:.85rem}
.legend{display:flex;flex-wrap:wrap;gap:4px 16px;font-size:.88rem;margin:8px 0;padding:0;list-style:none}
.legend i,.tip i{display:inline-block;width:11px;height:11px;border-radius:2px;margin-right:6px}
.tip{position:absolute;top:0;pointer-events:none;background:var(--bg);color:var(--ink);border:1px solid var(--soft);border-radius:6px;padding:6px 10px;font-size:.82rem;white-space:nowrap;display:none}
.cross{position:absolute;top:0;height:240px;width:1px;background:var(--ink);pointer-events:none;display:none}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:.88rem;font-variant-numeric:tabular-nums}
th,td{padding:5px 8px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
th:first-child,td:first-child{text-align:left;white-space:normal;overflow-wrap:anywhere;min-width:150px}th{color:var(--soft);font-weight:500}
"""

JS = """
document.querySelectorAll('.chart').forEach(function(box){
 var d=JSON.parse(box.querySelector('script').textContent),tip=box.querySelector('.tip'),cross=box.querySelector('.cross'),svg=box.querySelector('svg');
 function short(n){var a=Math.abs(n);return a>=999500?(n/1e6).toFixed(1)+'M':a>=1000?(n/1e3).toFixed(a<9950?1:0)+'k':String(Math.round(n))}
 function show(e){
  var r=svg.getBoundingClientRect(),n=d.at.length,k=Math.max(0,Math.min(n-1,Math.floor((e.clientX-r.left)/r.width*n)));
  tip.textContent='';
  function row(text,color){var p=document.createElement('div');
   if(color){var i=document.createElement('i');i.style.background='var(--'+color+')';p.appendChild(i)}p.appendChild(document.createTextNode(text));tip.appendChild(p)}
  row('Request '+d.at[k]+': '+short(d.total[k])+' reported');
  d.series.forEach(function(s){if(Math.round(s.values[k]))row(s.name+' '+short(s.values[k]),s.color)});
  var x=(k+.5)/n*r.width;cross.style.left=x+'px';cross.style.display=tip.style.display='block';
  tip.style.left=Math.max(0,Math.min(r.width-tip.offsetWidth,x<r.width/2?x+12:x-tip.offsetWidth-12))+'px'}
 function hide(){cross.style.display=tip.style.display='none'}
 svg.addEventListener('pointermove',show);svg.addEventListener('pointerdown',show);box.addEventListener('pointerleave',hide)});
"""


def _pick(n: int) -> list[int]:
    """Which requests to draw: all, or evenly spaced ones with the first and the last."""
    if n <= COLUMNS:
        return list(range(n))
    return sorted({round(i * (n - 1) / (COLUMNS - 1)) for i in range(COLUMNS)})


def chart(title: str, series: list[tuple[str, str, list[float]]], prompts: list[int], mark: int | None = None) -> str:
    """Stacked areas in steps, one column per request, with the reported size as a line on top."""
    at = _pick(len(prompts))
    n = len(at)
    stack = [0.0] * n
    layers = []
    for name, color, values in series:
        low = stack[:]
        stack = [s + max(0.0, values[q]) for s, q in zip(stack, at, strict=True)]
        layers.append((name, color, low, stack[:]))
    top = max([*stack, *(prompts[q] for q in at), 1.0]) * 1.03

    def xy(k: int, v: float) -> str:
        return f"{k * WIDE / n:.1f},{HIGH - v / top * HIGH:.1f}"

    out = [f'<svg viewBox="0 0 {WIDE} {HIGH}" preserveAspectRatio="none" role="img" aria-label="{escape(title)}">']
    for _, color, low, high in layers:
        if any(h > w for h, w in zip(high, low, strict=True)):
            up = [p for k in range(n) for p in (xy(k, high[k]), xy(k + 1, high[k]))]
            down = [p for k in reversed(range(n)) for p in (xy(k + 1, low[k]), xy(k, low[k]))]
            out.append(f'<polygon points="{" ".join(up + down)}" fill="var(--{color})" stroke="var(--bg)" stroke-width="1" vector-effect="non-scaling-stroke"/>')
    line = " ".join(p for k in range(n) for p in (xy(k, prompts[at[k]]), xy(k + 1, prompts[at[k]])))
    out.append(f'<polyline points="{line}" fill="none" stroke="var(--ink)" stroke-width="2" vector-effect="non-scaling-stroke"/>')
    if mark is not None:
        k = next(i for i, q in enumerate(at) if q >= mark)
        out.append(f'<line x1="{k * WIDE / n:.1f}" x2="{k * WIDE / n:.1f}" y1="0" y2="{HIGH}" stroke="var(--ink)" stroke-dasharray="5 4" stroke-width="2" vector-effect="non-scaling-stroke"/>')
    out.append("</svg>")
    data = {"at": [q + 1 for q in at], "total": [prompts[q] for q in at], "series": [{"name": s, "color": c, "values": [round(v[q]) for q in at]} for s, c, v in reversed(series)]}
    legend = "".join(f'<li><i style="background:var(--{c})"></i>{escape(s)}</li>' for s, c, _ in series)
    legend += '<li><i style="background:var(--ink);height:2px;vertical-align:middle"></i>reported by the API</li>'
    sampled = f" ({n} of {len(prompts)} requests drawn)" if n < len(prompts) else ""
    return (
        f'<h2>{escape(title)}</h2><p class="soft">Highest point {short(max(prompts))} tokens{sampled}</p><div class="chart">{"".join(out)}<div class="cross"></div><div class="tip"></div>'
        f'<script type="application/json">{json.dumps(data).replace("<", chr(92) + "u003c")}</script></div>'
        f'<div class="ends"><span>request 1</span><span>request {len(prompts)}</span></div><ul class="legend">{legend}</ul>'
    )


def _table(head: list[str], rows: list[list[str]]) -> str:
    if not rows:
        return "<p>None.</p>"
    cells = "".join("<tr>" + "".join(f"<td>{escape(c)}</td>" for c in r) + "</tr>" for r in rows)
    return f'<div class="scroll"><table><thead><tr>{"".join(f"<th>{escape(h)}</th>" for h in head)}</tr></thead><tbody>{cells}</tbody></table></div>'


def _split(lines: list[str]) -> str:
    items = "".join(f"<li>{escape(x[2:])}</li>" for x in lines if x.startswith("- "))
    rest = "".join(f'<p class="soft">{escape(x)}</p>' for x in lines if not x.startswith("- "))
    return (f"<ul>{items}</ul>" if items else "") + rest


def page(a: Account, d: dict) -> str:
    from .report import _error_lines, _habits, _head

    t, n = d["totals"], d["totals"]["carried_reported"] or 1
    size = len(a.prompts)
    grouped = [(g, c, [sum(a.stacks[x][q] for x in parts) for q in range(size)]) for (g, parts), c in zip(GROUPS.items(), COLORS, strict=True)]
    used = [(name, c, a.use_stacks[name]) for name, c in zip(a.use_stacks, ("s1", "s2", "s0"), strict=True)]
    p = d["turning_point"]
    rows = []
    for r in d["categories"]:
        unused = f"{r['no_visible_use'] / r['carried']:.0%}" if r["judged"] and r["carried"] else "-"
        rows.append([r["category"], short(r["size"]), short(r["carried"]), f"{r['carried'] / n:.1%}", money(r["dollars"]), unused])
    rows.append(["not explained, since the start", "", short(t["unexplained_from_start"]), f"{t['unexplained_from_start'] / n:.1%}", money(t["unexplained_from_start_dollars"]), "-"])
    rows.append(["not explained, added later", "", short(t["unexplained_growth"]), f"{t['unexplained_growth'] / n:.1%}", money(t["unexplained_growth_dollars"]), "-"])
    rows.append(["reported by the API", "", short(t["carried_reported"]), "100.0%", money(t["input_dollars"]), ""])
    blocks = ["block", "size", "since request", "carried by", "carried", "cost"]

    def cells(x: list[dict]) -> list[list[str]]:
        return [[r["block"], short(r["tokens"]), str(r["first_request"]), str(r["requests"]), short(r["carried"]), money(r["dollars"])] for r in x]

    turn = (
        f"The dashed line marks request {p['request']}. From there to the end, at least half of the results, files and pastes were never visibly used again "
        f"({short(p['idle_tokens'])} of {short(p['judged_tokens'])} tokens at that point)."
        if p
        else "No point was found from which at least half of the results, files and pastes stayed without visible use for 10 or more requests."
    )
    body = [
        f'<h1>Context account</h1><p class="soft path">{escape(d["session"])}</p>',
        "".join(f"<p>{escape(x)}</p>" for x in _head(t)),
        chart("What the context held, request by request", grouped, a.prompts),
        chart("What of it was visibly used later", used, a.prompts, p["request"] - 1 if p else None),
        f"<p>{escape(turn)}</p>",
        "<h2>Where the tokens went</h2>",
        _table(["", "size", "carried", "share", "cost", "no visible use"], rows),
        '<p class="soft">Carried is the size times the number of requests that included it. A negative remainder means the estimates came out too high. '
        f"Without signs, the remainder added later is {t['unexplained_growth_without_signs'] / n:.1%}.</p>",
        "<h2>Largest blocks with no visible use</h2>",
        _table(blocks, cells(d["no_visible_use"])),
        f'<p class="soft">{escape(d["note"])}</p>',
        "<h2>Read or run again while the same content was still there</h2>",
        _table(blocks, cells(d["repeats"])),
        "<h2>What would have carried less</h2>",
        _split(_habits(d)[1:]),
        "<h2>How good the estimates are</h2>",
        _split(_error_lines(d)[1:]),
    ]
    return (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>gunsal: context account</title><style>{CSS}</style></head><body>{''.join(body)}<script>{JS}</script></body></html>\n"
    )
