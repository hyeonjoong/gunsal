"""Invented transcripts, small enough to add up by hand.

Tokens of a text without a tokenizer: 1.47 per Hangul letter, 0.8 per word piece plus 0.2 per letter, 0.8 per digit or mark.
"""

import json

MODEL = "claude-opus-5-5"  # per million: input 4, 5-minute write 5, 1-hour write 8, read 0.2


class Log:
    def __init__(self):
        self.rows = []

    def row(self, kind, **more):
        n = len(self.rows) + 1
        self.rows.append({"type": kind, "uuid": f"u{n}", "parentUuid": f"u{n - 1}", "isSidechain": False, **more})
        return self

    def user(self, text, **more):
        return self.row("user", message={"role": "user", "content": text}, **more)

    def result(self, ref, content):
        return self.row("user", message={"role": "user", "content": [{"type": "tool_result", "tool_use_id": ref, "content": content}]})

    def reply(self, mid, read, write, fresh, out, content, thinking=0, model=MODEL, hour=0, **usage):
        u = {
            "input_tokens": fresh,
            "cache_read_input_tokens": read,
            "cache_creation_input_tokens": write + hour,
            "cache_creation": {"ephemeral_5m_input_tokens": write, "ephemeral_1h_input_tokens": hour},
            "output_tokens": out,
            "output_tokens_details": {"thinking_tokens": thinking},
            **usage,
        }
        return self.row("assistant", message={"id": mid, "model": model, "role": "assistant", "content": content, "usage": u})

    def save(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in self.rows) + "\n", encoding="utf-8")
        return path


def call(ref, name, **given):
    return {"type": "tool_use", "id": ref, "name": name, "input": given}


def say(text):
    return {"type": "text", "text": text}


THINK = {"type": "thinking", "thinking": "", "signature": "x"}
KOREAN = "가나다라" * 250  # 1000 letters, 1470 tokens


def simple():
    """Three requests. Prompts 10,000, then +100 reply +1,470 result = 11,570, then +10 reply = 11,580. Sum 33,150."""
    log = Log().user("go")  # one piece, two letters: 1.2 tokens
    log.reply("m1", 0, 10_000, 0, 1, [THINK])  # first line of a streamed reply: output is a placeholder
    log.reply("m1", 0, 10_000, 0, 100, [call("t1", "Bash", command="ls")], thinking=40)
    log.result("t1", KOREAN)
    log.reply("m2", 10_000, 1_570, 0, 10, [say("ok")])
    log.reply("m3", 11_570, 10, 0, 5, [say("done")])
    return log
