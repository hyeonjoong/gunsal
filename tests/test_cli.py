import json
import os
import re
import runpy
from pathlib import Path

import pytest
from helpers import simple

from gunsal.cli import main

HERE = Path(__file__).parent.parent
EXAMPLE = HERE / "examples" / "session.jsonl"


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "c"))
    return tmp_path / "c" / "projects"


def out(capsys, *args):
    code = main([str(a) for a in args])
    got = capsys.readouterr()
    assert code == 0, got.err
    return got.out


def test_text_shows_the_hand_worked_numbers(tmp_path, capsys):
    text = out(capsys, "session", simple().save(tmp_path / "s.jsonl"))
    assert "Carried in total: 33k input tokens over 3 requests, 65% of them read from the cache." in text
    assert "Input cost at list prices: $0.062" in text
    assert re.search(r"command output +1 +1\.5k +2\.9k +8\.9% +\$0\.008 +100%", text)
    assert re.search(r"not explained, since the start +30k +90\.5% +\$0\.054", text)
    assert re.search(r"not explained, added later +0 +0\.0% +\$0\.000", text)
    assert "not proof" in text


def test_json_adds_up_to_the_reported_total(capsys):
    d = json.loads(out(capsys, "session", EXAMPLE, "--json"))
    t = d["totals"]
    parts = sum(r["carried"] for r in d["categories"]) + t["unexplained_from_start"] + t["unexplained_growth"]
    reported = 0
    seen = set()
    for line in EXAMPLE.read_text(encoding="utf-8").splitlines():
        m = json.loads(line).get("message", {})
        if m.get("role") == "assistant" and m["id"] not in seen:
            seen.add(m["id"])
            u = m["usage"]
            reported += u["input_tokens"] + u["cache_read_input_tokens"] + u["cache_creation_input_tokens"]
    assert t["carried_reported"] == reported
    assert parts == pytest.approx(reported, abs=15)
    dollars = sum(r["dollars"] for r in d["categories"]) + t["unexplained_from_start_dollars"] + t["unexplained_growth_dollars"]
    assert dollars == pytest.approx(t["input_dollars"], abs=1e-4)


def test_example_and_readme_are_current(tmp_path, capsys, monkeypatch):
    made = runpy.run_path(str(HERE / "examples" / "make_session.py"))["build"]()
    assert made == EXAMPLE.read_text(encoding="utf-8")
    monkeypatch.chdir(HERE)
    text = out(capsys, "session", "examples/session.jsonl")
    sample = (HERE / "README.md").read_text(encoding="utf-8").split("```text\n")[1].split("```")[0]
    for line in sample.splitlines():
        assert line == "..." or line in text.splitlines()


def test_all_counts_a_copied_request_once(home, capsys):
    simple().save(home / "p" / "one.jsonl")
    log = simple()
    log.reply("m4", 11_580, 5, 0, 5, [{"type": "text", "text": "more"}])
    log.save(home / "p" / "two.jsonl")
    simple().save(home / "p" / "one" / "subagents" / "agent-1.jsonl")
    for i, name in enumerate(["one.jsonl", "two.jsonl"]):
        os.utime(home / "p" / name, (2_000_000_000 + i, 2_000_000_000 + i))
    # the subagent file is older and has the same ids here, so it is the one that counts m1 to m3
    os.utime(home / "p" / "one" / "subagents" / "agent-1.jsonl", (1_999_999_999, 1_999_999_999))
    d = json.loads(out(capsys, "all", "--days", 0, "--json"))
    assert d["totals"]["requests"] == 4
    assert d["totals"]["carried_reported"] == 33_150 + 11_585
    assert (d["sessions"], d["subagent_files"], d["subagent_totals"]["carried_reported"]) == (1, 1, 33_150)
    text = out(capsys, "all", "--days", 0)
    assert "1 session and 1 subagent file, all time" in text and "Carried in total: 45k input tokens over 4 requests" in text


def test_session_by_id_latest_and_subagents(home, capsys):
    f = simple().save(home / "p" / "abc123.jsonl")
    simple().save(home / "p" / "abc123" / "subagents" / "agent-1.jsonl")
    empty = home / "p" / "newer.jsonl"
    empty.write_text("{}\n", encoding="utf-8")
    os.utime(f, (1e9, 1e9))
    for args in (["session"], ["session", "abc"]):
        text = out(capsys, *args)
        assert "abc123.jsonl" in text and "1 subagent with 3 requests, 33k tokens and $0.062 of their own" in text


def test_subagent_listed_by_all_can_be_opened_by_its_id(home, capsys):
    simple().save(home / "p" / "abc123" / "subagents" / "agent-77.jsonl")
    assert "agent-77 " in out(capsys, "all", "--days", 0)
    assert "agent-77.jsonl" in out(capsys, "session", "agent-77")


def test_page_is_escaped_and_self_contained(tmp_path, capsys):
    log = simple()
    log.rows[2]["message"]["content"][0]["input"]["command"] = "echo '<script>alert(1)</script>' &"
    page = tmp_path / "o.html"
    out(capsys, "session", log.save(tmp_path / "s.jsonl"), "--html", page)
    html = page.read_text(encoding="utf-8")
    assert "<script>alert" not in html and "&lt;script&gt;alert(1)" in html
    assert not re.search(r"(?:src|href)=|https?://(?!www\.w3\.org)|@import|url\(", html)
    assert "prefers-color-scheme:dark" in html and "width=device-width" in html
    data = json.loads(re.search(r'<script type="application/json">(.*?)</script>', html)[1])
    assert data["total"] == [10_000, 11_570, 11_580]
    assert next(s for s in data["series"] if s["name"] == "command output")["values"] == [0, 1470, 1470]


def test_hide_names(capsys):
    for more in ([], ["--json"]):
        text = out(capsys, "session", EXAMPLE, "--hide-names", *more)
        assert not re.search(r"shelves|garden|pytest|session\.jsonl|bay", text)
        assert "command output no. 1" in text


def test_missing_price_is_said_and_can_be_given(tmp_path, capsys):
    log = simple()
    for r in log.rows:
        if r["type"] == "assistant":
            r["message"]["model"] = "claude-new-9"
    f = log.save(tmp_path / "s.jsonl")
    assert "No price for claude-new-9 (3 requests)" in out(capsys, "session", f)
    prices = tmp_path / "p.json"
    prices.write_text('{"claude-new-9": [4, 5, 8, 0.2]}', encoding="utf-8")
    assert "list prices: $0.062" in out(capsys, "session", f, "--prices", prices)


def test_html_does_not_overwrite_anything(tmp_path, capsys):
    f = simple().save(tmp_path / "s.jsonl")
    before = f.read_bytes()
    assert main(["session", str(f), "--html", str(f)]) == 1
    assert "ends in .html" in capsys.readouterr().err and f.read_bytes() == before
    mine = tmp_path / "mine.html"
    mine.write_text("mine", encoding="utf-8")
    assert main(["session", str(f), "--html", str(mine)]) == 1
    assert "exists already" in capsys.readouterr().err and mine.read_text(encoding="utf-8") == "mine"


def test_errors_are_short(home, capsys):
    assert main(["session", "nope"]) == 1
    assert "no file and no session called nope" in capsys.readouterr().err
    assert main(["all"]) == 1
    assert "no sessions with model replies" in capsys.readouterr().err
    assert json.loads(out(capsys, "prices"))["claude-opus-5-6"] == [4, 5, 8, 0.2]


def test_no_tokens_at_all_and_half_a_character(tmp_path, capsys):
    log = simple()
    for r in log.rows:
        if r["type"] == "assistant":
            r["message"]["usage"] = {"input_tokens": 0}
    log.rows[2]["message"]["content"][0]["input"]["command"] = "cut \ud83d"
    f = tmp_path / "s.jsonl"
    f.write_text("\n".join(json.dumps(r) for r in log.rows), encoding="utf-8")
    text = out(capsys, "session", f)
    assert "No input tokens reported." in text and re.search(r"reported by the API +0 ", text)
    out(capsys, "session", f, "--html", tmp_path / "o.html")
    assert "cut ?" in (tmp_path / "o.html").read_text(encoding="utf-8")


def test_wording_does_not_call_a_block_useless(capsys):
    text = out(capsys, "session", EXAMPLE)
    assert "useless" not in text.replace("not proof that a block was useless", "")
    assert not re.search(r"wast|earning|unneeded", text)
