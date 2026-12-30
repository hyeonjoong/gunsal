"""Writes examples/session.jsonl: an invented session in the format of a Claude Code transcript.

Everything in it is made up. The "reported" usage is the sum of invented block sizes: a fixed start of 18,000 tokens,
and for each new text 1.05 times gunsal's own estimate, give or take 4%. So it shows the report, not the accuracy.
"""

import json
import sys
from pathlib import Path

from gunsal.tokens import estimate

START = 18_000
MODEL = "claude-opus-5-5"


class Writer:
    def __init__(self):
        self.rows, self.n, self.context, self.pending, self.cached = [], 0, START, 0.0, 0

    def row(self, kind, **more):
        self.n += 1
        self.rows.append({"type": kind, "uuid": f"u{self.n}", "parentUuid": f"u{self.n - 1}", "isSidechain": False, "timestamp": f"2031-03-04T10:{self.n // 60:02d}:{self.n % 60:02d}Z", **more})

    def sent(self, text):
        self.pending += estimate(text)[0] * (1.05 + 0.04 * (-1) ** (self.n // 2))

    def user(self, text):
        self.sent(text)
        self.row("user", message={"role": "user", "content": text})

    def listing(self, kind, text, **more):
        self.sent(text)
        self.row("attachment", attachment={"type": kind, **more}, rendered=[{"content": text}])

    def reply(self, *blocks, thinking=0):
        """One request. Every block is a line of its own that repeats the usage."""
        prompt = self.context + round(self.pending)
        said = round(sum(estimate(b.get("text") or json.dumps(b["input"]))[0] for b in blocks)) + 20
        usage = {
            "input_tokens": 2,
            "cache_read_input_tokens": self.cached,
            "cache_creation_input_tokens": prompt - self.cached - 2,
            "output_tokens": said + thinking,
            "output_tokens_details": {"thinking_tokens": thinking},
        }
        content = ([{"type": "thinking", "thinking": "", "signature": "x"}] if thinking else []) + list(blocks)
        for i, b in enumerate(content):
            shown = usage if i == len(content) - 1 else usage | {"output_tokens": 1, "output_tokens_details": {"thinking_tokens": 0}}
            self.row("assistant", message={"id": f"m{prompt}", "model": MODEL, "role": "assistant", "content": [b], "usage": shown})
        self.context, self.pending, self.cached = prompt + said + thinking, 0.0, prompt - 2

    def call(self, name, given, result, thinking=0):
        self.reply({"type": "tool_use", "id": f"t{self.n}", "name": name, "input": given}, thinking=thinking)
        ref = self.rows[-1]["message"]["content"][0]["id"]
        self.sent(result)
        self.row("user", message={"role": "user", "content": [{"type": "tool_result", "tool_use_id": ref, "content": result}]})


def source(lines):
    out = []
    for i in range(1, lines + 1):
        code = f"    shelf_{i} = place(crate={i * 37 % 991}, row={i % 13}, note='bay {i * 7 % 101}')"
        out.append(f"{i}\t{code if i % 12 else f'def fill_bay_{i}(stock, limit={i}):'}")
    return "\n".join(out)


def log(name, lines):
    return "\n".join(f"{name}/test_{i * 31 % 977}.py::test_case_{i} PASSED in {i * 17 % 83} ms [{i * 100 // lines}%]" for i in range(1, lines + 1))


def build():
    w = Writer()
    w.listing("skill_listing", "\n".join(f"- skill-{i}: does an invented thing number {i} when it is asked for" for i in range(1, 90)))
    w.listing(
        "mcp_instructions_delta",
        "The garden server knows the weather in the garden. Call it before watering anything. " * 12,
        addedNames=["garden"],
        addedBlocks=["The garden server knows the weather in the garden. Call it before watering anything. " * 12],
    )
    w.user("The function fill_bay_240 puts crates in the wrong row. Find out why and fix it. Keep the tests green.")
    w.call("Read", {"file_path": "/work/stock/shelves.py"}, source(700), thinking=180)
    w.call("Bash", {"command": "pytest -v"}, log("suite", 420))
    w.call("Grep", {"pattern": "place(", "path": "/work/stock"}, "\n".join(f"/work/stock/old/part_{i}.py:{i * 3}: place(crate={i})" for i in range(1, 160)))
    w.call("Read", {"file_path": "/work/stock/shelves.py"}, source(700))
    w.call(
        "Edit", {"file_path": "/work/stock/shelves.py", "old_string": "def fill_bay_240(stock, limit=240):", "new_string": "def fill_bay_240(stock, limit=24):"}, "The file was updated.", thinking=90
    )
    w.call("Bash", {"command": "pytest -q tests/test_shelves.py"}, "12 passed in 0.31s")
    w.user("Good. Now write the change into the notes, one entry per bay.")
    for i in range(1, 25):
        w.call("Bash", {"command": f"./notes add 'bay {i} checked' && ./notes show"}, log(f"bay{i}", 14), thinking=30)
    w.reply({"type": "text", "text": "Done. The limit in fill_bay_240 was ten times too high, and each bay has a note."})
    return "\n".join(json.dumps(r, ensure_ascii=False) for r in w.rows) + "\n"


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("session.jsonl")
    target.write_text(build(), encoding="utf-8", newline="\n")
