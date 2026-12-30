"""Read a Claude Code transcript into model requests and the blocks each request carried.

What the format needs care with (seen in Claude Code 2.1 transcripts):
- One model reply is written as several lines, one per content block. All repeat the same message id and the same
  input usage; output_tokens grows, so the largest value is the final one.
- A tool can finish while the reply is still being written, so its result can stand between two lines of one reply.
  It is part of the next request, not of this one.
- input_tokens, cache_read_input_tokens and cache_creation_input_tokens add up to the prompt.
- Attachment lines keep the text that was sent in "rendered". Lines without it were not sent (older versions never write it).
- A compact_boundary line drops everything except the system part and the messages it lists as preserved.
- Subagents have their own files under SESSION/subagents.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .tokens import estimate, image_size, image_tokens, model_factor

SEARCH = {"Grep", "Glob", "WebSearch", "WebFetch", "ToolSearch", "LS"}
AGENT = {"Agent", "Task", "TaskOutput"}
SHELL = {"Bash", "BashOutput", "PowerShell", "Monitor"}
READ = {"Read", "NotebookRead"}
LISTS = {"skill_listing", "deferred_tools_delta", "mcp_instructions_delta", "agent_listing_delta", "instructions", "invoked_skills", "dynamic_skill", "nested_memory"}
TOOL_FRAME = 60  # what a definition costs beyond its words, from six built-in tools measured on 2026-12-30
SCHEMA_TERMS = {"type", "description", "properties", "required", "additionalProperties", "$schema", "items", "enum"}
PASTE = 2000  # characters from which typed text counts as pasted
NUMBERED = re.compile(r"^\s*(\d+)(?:\t|\u2192)(.*)$")

# category: may its use be judged from later output?
CATEGORIES = {
    "system prompt": False,
    "tool definitions": False,
    "instructions and lists": False,
    "files read": True,
    "command output": True,
    "search and web results": True,
    "subagent reports": True,
    "other tool results": True,
    "pasted text": True,
    "typed messages": False,
    "images": False,
    "replies and tool calls": False,
    "thinking": False,
    "reminders and hooks": False,
    "compaction summary": False,
}


class TranscriptError(ValueError):
    pass


@dataclass
class Request:
    id: str
    model: str
    input: int
    read: int
    write_5m: int
    write_1h: int
    output: int = 0
    thinking: int | None = None
    fast: bool = False
    us_only: bool = False
    time: str = ""
    fresh_start: bool = False  # first request after a compaction or a rewind

    @property
    def prompt(self) -> int:
        return self.input + self.read + self.write_5m + self.write_1h


@dataclass
class Block:
    category: str
    label: str
    text: str
    tokens: float
    kind: str
    enter: int  # index of the first request that carried it
    leave: int | None = None  # index of the first request that no longer did
    exact: bool = False  # taken from reported usage, so calibration leaves it alone
    uuid: str = ""
    row: int = 0
    tool: str = ""
    server: str = ""
    asked: str = ""  # the input of the call, to tell the same command from another one
    path: str = ""
    whole: bool = False
    lines: dict[int, str] = field(default_factory=dict)


@dataclass
class Session:
    file: Path
    requests: list[Request] = field(default_factory=list)
    blocks: list[Block] = field(default_factory=list)
    said: list[tuple[int, str]] = field(default_factory=list)  # (request, text the model wrote)
    order: list[tuple[str, int]] = field(default_factory=list)  # ("block", i), ("said", i) and ("drop", i) in file order
    drops: list[tuple[int, int]] = field(default_factory=list)  # (request, number of requests before it whose replies stayed)
    calls: list[tuple[int, str, dict]] = field(default_factory=list)  # (request, tool, input)
    compactions: list[int] = field(default_factory=list)
    rewinds: int = 0
    bad_lines: int = 0
    other_branch: int = 0
    blocks_leaving: dict[int, list[Block]] = field(default_factory=dict)


def _strings(v: Any) -> list[str]:
    if isinstance(v, str):
        return [v]
    if isinstance(v, dict):
        return [s for x in v.values() for s in _strings(x)]
    if isinstance(v, list):
        return [s for x in v for s in _strings(x)]
    return [str(v)] if isinstance(v, (int, float)) and not isinstance(v, bool) else []


def _schema_words(v: Any) -> list[str]:
    """Names and descriptions in a JSON schema. Its brackets and standard keys cost much less than they look."""
    if isinstance(v, dict):
        return [w for k, x in v.items() for w in ([] if k in SCHEMA_TERMS else [str(k)]) + _schema_words(x)]
    return [w for x in v for w in _schema_words(x)] if isinstance(v, list) else [str(v)]


def _int(v: Any) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0


def _category(tool: str) -> str:
    if tool in READ:
        return "files read"
    if tool in SHELL:
        return "command output"
    if tool in SEARCH:
        return "search and web results"
    return "subagent reports" if tool in AGENT else "other tool results"


def _server(tool: str) -> str:
    return tool.split("__")[1] if tool.startswith("mcp__") and tool.count("__") >= 2 else ""


def _target(tool: str, given: dict) -> str:
    for key in ("file_path", "notebook_path", "command", "pattern", "query", "url", "description", "path"):
        if isinstance(given.get(key), str) and given[key]:
            text = " ".join(given[key].split())
            return f"{tool} {text if len(text) <= 70 else '...' + text[-66:] if 'path' in key else text[:67] + '...'}"
    return tool or "tool result"


class _Reader:
    def __init__(self, file: Path):
        self.s = Session(file)
        self.pending: list[Block] = []
        self.reply: list[tuple[str, str, str, int]] = []  # type, text, uuid, row
        self.tools: dict[str, tuple[str, dict]] = {}
        self.rows: dict[str, int] = {}
        self.snapshot: dict[str, Block] = {}
        self.rewind_to: int | None = None
        self.fresh = False
        self.last_row_of: dict[str, int] = {}  # by message id

    # blocks

    def add(self, category: str, label: str, text: str, uuid: str, row: int, tokens: float | None = None, exact: bool = False, **more: Any) -> Block | None:
        guess, kind = estimate(text)
        if tokens is None:
            tokens = guess
        if tokens <= 0:
            return None
        b = Block(category, label, text, tokens, kind, len(self.s.requests), uuid=uuid, row=row, exact=exact, **more)
        self.s.blocks.append(b)
        self.s.order.append(("block", len(self.s.blocks) - 1))
        self.pending.append(b)
        return b

    def close_reply(self) -> None:
        """Turn the finished reply into blocks that the next request carries. Their size comes from reported output tokens."""
        if not self.reply:
            return
        r = self.s.requests[-1]
        guess = [0.0 if t == "thinking" else estimate(x)[0] * model_factor(r.model) for t, x, _, _ in self.reply]
        shown = sum(guess)
        thinking = [i for i, x in enumerate(self.reply) if x[0] == "thinking"]
        thought = (r.thinking if r.thinking is not None else max(0.0, r.output - shown)) if thinking else 0
        visible = r.output - thought
        exact = visible > 0 and r.output >= shown / 2  # a reply cut off in the stream can report a placeholder
        for i, (kind, _, uuid, row) in enumerate(self.reply):
            if kind == "thinking":
                self.add("thinking", "thinking", "", uuid, row, tokens=thought / len(thinking), exact=True)
            elif shown:
                self.add("replies and tool calls", kind, "", uuid, row, tokens=guess[i] * (visible / shown if exact else 1), exact=True)
        self.reply = []

    def drop(self, keep: Any, replies: int = 0) -> None:
        now = len(self.s.requests)
        self.s.order.append(("drop", len(self.s.drops)))
        self.s.drops.append((now, replies))
        for b in self.s.blocks:
            if b.leave is None and b.category not in ("system prompt", "tool definitions") and not keep(b):
                b.leave = now

    # rows

    def assistant(self, d: dict, row: int) -> None:
        m = d.get("message") or {}
        u = m.get("usage")
        if m.get("model") == "<synthetic>" or not isinstance(u, dict) or not isinstance(m.get("id"), str) or not m["id"]:
            return
        s = self.s
        if not s.requests or s.requests[-1].id != m["id"]:
            if m["id"] in self.last_row_of:
                return
            self.close_reply()
            parts = u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else {}
            written = _int(u.get("cache_creation_input_tokens"))
            hour = min(written, _int(parts.get("ephemeral_1h_input_tokens")))
            r = Request(m["id"], str(m.get("model")), _int(u.get("input_tokens")), _int(u.get("cache_read_input_tokens")), written - hour, hour)
            r.fast, r.us_only, r.time = u.get("speed") == "fast", u.get("inference_geo") == "us", str(d.get("timestamp") or "")
            if self.rewind_to is not None and s.requests and r.prompt < s.requests[-1].prompt:
                cut = self.rewind_to
                fresh_rows = {id(b) for b in self.pending if b.category in ("typed messages", "pasted text", "images", "reminders and hooks")}
                self.drop(lambda b: b.row <= cut or id(b) in fresh_rows, sum(self.last_row_of[x.id] <= cut for x in s.requests))
                s.rewinds += 1
                self.fresh = True
            self.rewind_to = None
            r.fresh_start, self.fresh = self.fresh, False
            s.requests.append(r)
            self.pending = []
        r = s.requests[-1]
        r.output = max(r.output, _int(u.get("output_tokens")))
        details = u.get("output_tokens_details")
        if isinstance(details, dict) and isinstance(details.get("thinking_tokens"), int):
            r.thinking = max(r.thinking or 0, details["thinking_tokens"])
        self.last_row_of[m["id"]] = row
        for c in m.get("content") if isinstance(m.get("content"), list) else []:
            if not isinstance(c, dict):
                continue
            uuid = str(d.get("uuid") or "")
            if c.get("type") == "tool_use":
                given = c.get("input") if isinstance(c.get("input"), dict) else {}
                name = str(c.get("name") or "")
                self.tools[str(c.get("id"))] = (name, given)
                text = "\n".join([name, *_strings(given)])
                s.calls.append((len(s.requests) - 1, name, given))
                self.say(text)
                self.reply.append(("tool call", text, uuid, row))
            elif c.get("type") == "text" and isinstance(c.get("text"), str) and c["text"]:
                self.say(c["text"])
                self.reply.append(("reply", c["text"], uuid, row))
            elif c.get("type") in ("thinking", "redacted_thinking"):
                if isinstance(c.get("thinking"), str) and c["thinking"]:
                    self.say(c["thinking"])
                self.reply.append(("thinking", "", uuid, row))

    def say(self, text: str) -> None:
        self.s.said.append((len(self.s.requests) - 1, text))
        self.s.order.append(("said", len(self.s.said) - 1))

    def image(self, c: dict, label: str, uuid: str, row: int) -> None:
        src = c.get("source") if isinstance(c.get("source"), dict) else {}
        model = self.s.requests[-1].model if self.s.requests else ""
        self.add("images", label, "", uuid, row, tokens=image_tokens(image_size(str(src.get("data") or "")), model), exact=True)

    def result(self, c: dict, uuid: str, row: int) -> None:
        tool, given = self.tools.get(str(c.get("tool_use_id")), ("", {}))
        label, body = _target(tool, given), c.get("content")
        parts = body if isinstance(body, list) else [{"type": "text", "text": body}] if isinstance(body, str) else []
        texts = []
        for p in parts:
            if isinstance(p, dict) and p.get("type") == "image":
                self.image(p, label, uuid, row)
            elif isinstance(p, dict) and isinstance(p.get("text"), str):
                texts.append(p["text"])
        text = "\n".join(texts)
        if not text:
            return
        asked = json.dumps({k: v for k, v in given.items() if k != "description"}, sort_keys=True)  # the description is worded anew each time
        b = self.add(_category(tool), label, text, uuid, row, tool=tool, server=_server(tool), asked=asked)
        if b and tool in READ:
            b.path = str(given.get("file_path") or given.get("notebook_path") or "")
            b.whole = not given.get("offset") and not given.get("limit") and not given.get("pages")
            found = [NUMBERED.match(x) for x in text.split("\n")]
            b.lines = {int(m[1]): m[2] for m in found if m}

    def user(self, d: dict, row: int) -> None:
        uuid = str(d.get("uuid") or "")
        c = (d.get("message") or {}).get("content")
        if d.get("isCompactSummary"):
            self.add("compaction summary", "summary", "\n".join(_strings(c)), uuid, row)
            return
        if d.get("isVisibleInTranscriptOnly"):
            return
        parts = [{"type": "text", "text": c}] if isinstance(c, str) else c if isinstance(c, list) else []
        typed = [p for p in parts if isinstance(p, dict) and p.get("type") == "text" and isinstance(p.get("text"), str)]
        if typed and not d.get("isMeta") and len(typed) == len([p for p in parts if isinstance(p, dict) and p.get("type") != "image"]):
            parent = self.rows.get(str(d.get("parentUuid")))
            if parent is not None and self.s.requests and self.last_row_of.get(self.s.requests[-1].id, 0) > parent:
                self.rewind_to = parent
        for p in parts:
            if not isinstance(p, dict):
                continue
            if p.get("type") == "tool_result":
                self.result(p, uuid, row)
            elif p.get("type") == "image":
                self.image(p, "image in a message", uuid, row)
            elif p.get("type") == "text" and isinstance(p.get("text"), str):
                if d.get("isMeta"):
                    self.add("reminders and hooks", "added by Claude Code", p["text"], uuid, row)
                elif len(p["text"]) >= PASTE:
                    self.add("pasted text", "text in a message: " + " ".join(p["text"][:50].split()) + "...", p["text"], uuid, row)
                else:
                    self.add("typed messages", "message", p["text"], uuid, row)

    def attachment(self, d: dict, row: int, rendered_known: bool) -> None:
        a = d.get("attachment")
        if not isinstance(a, dict):
            return
        kind, uuid = str(a.get("type")), str(d.get("uuid") or "")
        if kind == "prompt_snapshot":
            self.prompt(a, uuid, row)
            return
        if "rendered" in d:
            sent = d["rendered"]
            sent = [x.get("content") if isinstance(x, dict) else x for x in sent] if isinstance(sent, list) else sent
        elif rendered_known:
            return
        elif kind in ("skill_listing", "hook_additional_context", "queued_command", "file", "edited_text_file", "instructions", "nested_memory", "deferred_tools_delta", "mcp_instructions_delta"):
            sent = [a.get(k) for k in ("content", "prompt", "snippet", "addedLines", "addedBlocks", "files")]
        else:
            return
        images = [x for x in sent if isinstance(x, list)] if isinstance(sent, list) else []
        for x in [y for z in images for y in z if isinstance(y, dict)]:
            if x.get("type") == "image":
                self.image(x, "attached image", uuid, row)
        text = "\n".join(t for x in (sent if isinstance(sent, list) else [sent]) for t in self.texts(x))
        if not text:
            return
        if kind in ("file", "edited_text_file"):
            path = str(a.get("filename") or "")
            self.add("files read", f"attached {path}", text, uuid, row, path=path, tool="attachment")
        elif kind in LISTS:
            blocks, names = a.get("addedBlocks"), a.get("addedNames")
            if kind == "mcp_instructions_delta" and isinstance(blocks, list) and isinstance(names, list) and len(blocks) == len(names):
                for n, t in zip(names, blocks, strict=True):
                    self.add("instructions and lists", f"instructions of MCP server {n}", str(t), uuid, row, server=str(n), tool=kind)
            else:
                self.add("instructions and lists", kind.replace("_", " ").replace(" delta", ""), text, uuid, row, tool=kind)
        elif kind == "queued_command":
            self.add("pasted text" if len(text) >= PASTE else "typed messages", "message sent while working", text, uuid, row)
        else:
            self.add("reminders and hooks", kind.replace("_", " "), text, uuid, row)

    def texts(self, v: Any) -> list[str]:
        """Strings that were sent, without the base64 of images."""
        if isinstance(v, dict):
            if v.get("type") == "image":
                return []
            return _strings(v.get("text", v.get("content"))) if v.get("type") in ("text", "file", "tool_result") else _strings(v)
        return [s for x in v for s in self.texts(x)] if isinstance(v, list) else _strings(v)

    def prompt(self, a: dict, uuid: str, row: int) -> None:
        """The system prompt and tool definitions, which newer versions record. Only changes are added."""
        new = {}
        system = "\n".join(_strings(a.get("systemPrompt")))
        if system:
            new["system"] = ("system prompt", "system prompt", system, "")
        for t in a.get("tools") if isinstance(a.get("tools"), list) else []:
            if isinstance(t, dict) and t.get("name"):
                words = _schema_words(t.get("schema") or t.get("input_schema") or {})
                text = "\n".join([str(t["name"]), str(t.get("description") or ""), *words])
                new["tool " + str(t["name"])] = ("tool definitions", f"definition of {t['name']}", text, _server(str(t["name"])))
        first_system, first_tools = "system" not in self.snapshot, not any(k != "system" for k in self.snapshot)
        for key, (category, label, text, server) in new.items():
            old = self.snapshot.get(key)
            if old and old.text == text:
                continue
            if old:
                old.leave = len(self.s.requests)
            size = estimate(text)[0] + (TOOL_FRAME if key != "system" else 0)
            b = self.add(category, label, text, uuid, row, tokens=size, server=server, tool=key.removeprefix("tool ") if key != "system" else "")
            if b:
                if first_system if key == "system" else first_tools:
                    b.enter = 0  # recorded for the first time, but sent from the start
                self.snapshot[key] = b
        if isinstance(a.get("tools"), list) and a["tools"]:
            for key in [k for k in self.snapshot if k not in new and k != "system"]:
                self.snapshot.pop(key).leave = len(self.s.requests)

    def compact(self, d: dict) -> None:
        self.close_reply()
        meta = d.get("compactMetadata") if isinstance(d.get("compactMetadata"), dict) else {}
        kept = meta.get("preservedMessages") if isinstance(meta.get("preservedMessages"), dict) else {}
        keep = {str(x) for k in ("uuids", "allUuids") for x in (kept.get(k) if isinstance(kept.get(k), list) else [])}
        self.drop(lambda b: b.uuid in keep)
        self.s.compactions.append(len(self.s.requests))
        self.fresh = True


def read(file: Path) -> Session:
    """Read one transcript. Raises TranscriptError when there is nothing to account for."""
    r = _Reader(file)
    rows = []
    try:
        with file.open(encoding="utf-8", errors="replace") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    d = json.loads(line)
                except (ValueError, RecursionError):
                    r.s.bad_lines += 1
                    continue
                if isinstance(d, dict) and d.get("type") in ("assistant", "user", "attachment", "system"):
                    d["uuid"] = str(d.get("uuid") or "")
                    d["message"] = d["message"] if isinstance(d.get("message"), dict) else {}
                    rows.append(d)
    except OSError as e:
        raise TranscriptError(f"cannot read {file}: {e.strerror or e}") from e
    first = next((d for d in rows if d["type"] == "assistant"), None)
    if first is None:
        raise TranscriptError(f"{file} has no model replies, so there is nothing to account for")
    side = bool(first.get("isSidechain"))
    rendered = any("rendered" in d for d in rows)
    seen = set()
    for i, d in enumerate(rows):
        uuid = d.get("uuid")
        if uuid and uuid in seen:
            continue
        seen.add(uuid)
        if bool(d.get("isSidechain")) != side:
            r.s.other_branch += 1
            continue
        if d["type"] == "assistant":
            r.assistant(d, i)
        elif d["type"] == "user":
            r.user(d, i)
        elif d["type"] == "attachment":
            r.attachment(d, i, rendered)
        elif d.get("subtype") == "compact_boundary":
            r.compact(d)
        if uuid:
            r.rows[uuid] = i
    s = r.s
    if not s.requests:
        raise TranscriptError(f"{file} has no model replies with usage numbers")
    n = len(s.requests)
    for b in s.blocks:
        b.leave = n if b.leave is None else b.leave
        if not b.exact:
            b.tokens *= model_factor(s.requests[min(b.enter, n - 1)].model)
    return s
