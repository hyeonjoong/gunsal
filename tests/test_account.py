import base64
import random
import struct
import time

import pytest
from helpers import KOREAN, THINK, Log, call, say, simple

from gunsal.account import account, by_category, habits, signs
from gunsal.prices import PRICES, PriceError, load, rates
from gunsal.tokens import estimate, image_size, image_tokens, model_factor
from gunsal.transcript import TranscriptError, read


def run(log, tmp_path, **more):
    return account(read(log.save(tmp_path / "s.jsonl")), PRICES, **more)


def of(a, category):
    return next(r for r in by_category([a]) if r["category"] == category)


def test_totals_by_hand(tmp_path):
    a = run(simple(), tmp_path)
    assert (a.counted, a.reported, a.read_tokens) == (3, 33_150, 21_570)
    assert of(a, "command output")["carried"] == pytest.approx(1470 * 2)
    assert of(a, "thinking")["carried"] == pytest.approx(40 * 2)
    assert of(a, "replies and tool calls")["carried"] == pytest.approx(60 * 2 + 10)
    assert of(a, "typed messages")["carried"] == pytest.approx(1.2 * 3)
    assert a.start_gap == pytest.approx((10_000 - 1.2) * 3)
    assert a.growth_gap == pytest.approx(0, abs=1e-6)


def test_cost_by_hand(tmp_path):
    a = run(simple(), tmp_path)
    # request 1: 10,000 x 5. request 2: 10,000 x 0.2 + 1,570 x 5. request 3: 11,570 x 0.2 + 10 x 5
    assert a.dollars * 1e6 == pytest.approx(50_000 + 9_850 + 2_364)
    assert of(a, "command output")["dollars"] * 1e6 == pytest.approx(1470 * 5 + 1470 * 0.2)
    assert a.start_gap_dollars * 1e6 == pytest.approx(9998.8 * 5.4)
    parts = sum(r["dollars"] for r in by_category([a])) + a.start_gap_dollars + a.growth_gap_dollars
    assert parts == pytest.approx(a.dollars)


def test_expired_cache_makes_a_block_pay_the_write_price_again(tmp_path):
    log = simple()
    u = log.rows[-1]["message"]["usage"]
    u |= {"cache_read_input_tokens": 0, "cache_creation_input_tokens": 11_580, "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 11_580}}
    a = run(log, tmp_path)
    assert of(a, "command output")["dollars"] * 1e6 == pytest.approx(1470 * 5 + 1470 * 8)


def test_remainder_is_shown_when_growth_has_no_source(tmp_path):
    log = simple()
    log.rows[-1]["message"]["usage"]["cache_creation_input_tokens"] += 700  # the prompt grew by 700 more than the file explains
    log.rows[-1]["message"]["usage"]["cache_creation"]["ephemeral_5m_input_tokens"] += 700
    a = run(log, tmp_path)
    assert a.growth_gap == a.growth_gap_absolute == pytest.approx(700)
    assert a.growth_gap_dollars > 0


def test_result_that_arrives_inside_a_reply_belongs_to_the_next_request(tmp_path):
    log = Log().user("go")
    log.reply("m1", 0, 5_000, 0, 1, [call("t1", "Bash", command="ls")])
    log.result("t1", KOREAN)
    log.reply("m1", 0, 5_000, 0, 50, [call("t2", "Bash", command="pwd")])
    log.result("t2", KOREAN)
    log.reply("m2", 5_000, 2_990, 0, 5, [say("ok")])
    a = run(log, tmp_path)
    assert a.counted == 2
    assert of(a, "command output")["carried"] == pytest.approx(2940)
    assert of(a, "replies and tool calls")["carried"] == pytest.approx(50)
    assert a.growth_gap == pytest.approx(0, abs=1e-6)


def test_compaction_drops_all_but_the_preserved(tmp_path):
    log = simple()
    log.result("t1", "나" * 100)  # row 7, kept: 147 tokens
    log.row("system", subtype="compact_boundary", compactMetadata={"preservedMessages": {"uuids": ["u7"], "allUuids": ["u7"]}})
    log.user("다" * 200, isCompactSummary=True, isVisibleInTranscriptOnly=True)  # 294 tokens
    log.reply("m4", 0, 10_440, 0, 5, [say("ok")])
    a = run(log, tmp_path)
    assert a.session.compactions == [3]
    assert of(a, "command output")["carried"] == pytest.approx(1470 * 2 + 147)
    assert of(a, "compaction summary")["carried"] == pytest.approx(294)
    assert of(a, "typed messages")["carried"] == pytest.approx(1.2 * 3)
    assert a.stacks["not explained"][3] == pytest.approx(10_440 - 147 - 294)


def test_rewind_drops_the_abandoned_branch(tmp_path):
    log = simple()
    log.user("again", parentUuid="u1")  # back to the first message; "again" is 1.8 tokens
    log.reply("m4", 0, 10_001, 0, 5, [say("ok")])
    a = run(log, tmp_path)
    assert a.session.rewinds == 1
    assert of(a, "command output")["carried"] == pytest.approx(2940)
    assert a.stacks["not explained"][3] == pytest.approx(10_001 - 1.2 - 1.8)


def test_side_messages_are_not_mixed_in(tmp_path):
    log = simple()
    log.reply("side", 0, 99_999, 0, 5, [say("x")])
    log.rows[-1]["isSidechain"] = True
    a = run(log, tmp_path)
    assert (a.reported, a.session.other_branch) == (33_150, 1)


def test_requests_counted_elsewhere_cost_nothing(tmp_path):
    a = run(simple(), tmp_path, skip={"m1", "m2"})
    assert (a.counted, a.reported) == (1, 11_580)
    assert of(a, "command output")["carried"] == pytest.approx(1470)


def numbered(n, start=1):
    return "\n".join(f"{i}\tset shelf_{i:04d}_depth = lookup_table_{i:04d}" for i in range(start, start + n))


def test_repeat_range_and_use(tmp_path):
    log = Log().user("go")
    log.reply("m1", 0, 9_000, 0, 10, [call("t1", "Read", file_path="/w/a.py")])
    log.result("t1", numbered(400))
    log.reply("m2", 9_000, 9_000, 0, 10, [call("t2", "Read", file_path="/w/a.py", offset=101, limit=50)])
    log.result("t2", numbered(50, 101))
    log.reply("m3", 18_000, 1_200, 0, 10, [say("The problem is shelf_0120_depth and also shelf_0130_depth, see lookup_table_0125.")])
    log.reply("m4", 19_200, 10, 0, 10, [say("bye")])
    a = run(log, tmp_path)
    first, again = [e for e in a.entries if e.block.category == "files read"]
    assert (first.use.level, first.use.last, first.use.span) == ("clear", 2, (120, 130))
    assert first.habit == "range"
    assert first.saves == pytest.approx(1 - (11 + 40) / 400)
    assert again.habit == "repeat" and a.entries[again.repeat_of] is first
    rows = {r["habit"]: r for r in habits([a])}
    assert rows["repeat"]["carried"] == pytest.approx(again.block.tokens * 2)
    assert rows["repeat"]["low"] == pytest.approx(again.block.tokens * 2 * 0.85)  # no measured error in so short a session
    assert rows["range"]["carried"] == pytest.approx(first.block.tokens * 3 * 0.8725)
    assert rows["range"]["low"] == 0  # the rest of the file may have mattered, so this is an upper limit
    assert sum(r["carried"] for r in rows.values()) < first.carried + again.carried


def test_changed_file_is_not_a_repeat(tmp_path):
    log = Log().user("go")
    log.reply("m1", 0, 9_000, 0, 10, [call("t1", "Read", file_path="/w/a.py")])
    log.result("t1", numbered(20))
    log.reply("m2", 9_000, 900, 0, 10, [call("t2", "Read", file_path="/w/a.py")])
    log.result("t2", numbered(20).replace("shelf_0007", "shelf_7000"))
    log.reply("m3", 9_900, 900, 0, 10, [say("ok")])
    assert all(e.repeat_of is None for e in run(log, tmp_path).entries)


def test_use_needs_something_the_block_brought_in(tmp_path):
    log = Log().user("look at parse_header_row please")
    log.reply("m1", 0, 9_000, 0, 10, [call("t1", "Bash", command="grep parse_header_row")])
    log.result("t1", "parse_header_row is here " + KOREAN)
    log.reply("m2", 9_000, 1_500, 0, 10, [call("t2", "Bash", command="cat log")])
    log.result("t2", "failed in build_index_7 " + KOREAN + "x")
    log.reply("m3", 10_500, 1_500, 0, 10, [say("parse_header_row is fine, build_index_7 is not")])
    a = run(log, tmp_path)
    known, new = [e for e in a.entries if e.block.category == "command output"]
    assert known.use.level == "none"  # the name was already in the question
    assert (new.use.level, new.use.last) == ("weak", 2)


def test_signs_leave_out_what_turns_up_by_accident():
    found = signs("import os, sys and many more modules here\nutf-8 2026 1000 200 main.py\nparse_header 48213 /srv/data/table.csv\n재고목록을 확인")
    line = "\nparse_header 48213 /srv/data/table.csv"
    assert found == {"parse_header": "name", "48213": "number", "/srv/data/table.csv": "path", "table.csv": "name", "재고목록을": "word", line: "line"}


def test_unused_server_and_snapshot(tmp_path):
    long = "가" * 1000
    tools = [
        {"name": "Bash", "description": "x", "schema": {}},
        {"name": "mcp__garden__water", "description": long, "schema": {}},
        {"name": "mcp__shop__buy", "description": long, "schema": {}},
    ]
    log = Log().user("go")
    log.row("attachment", attachment={"type": "prompt_snapshot", "systemPrompt": ["나" * 100]})
    log.reply("m1", 0, 9_000, 0, 10, [call("t1", "mcp__shop__buy")])
    log.row("attachment", attachment={"type": "prompt_snapshot", "systemPrompt": ["나" * 100], "tools": tools})
    log.result("t1", "sold")
    log.reply("m2", 9_000, 11, 0, 10, [say("ok")])
    a = run(log, tmp_path)
    assert of(a, "system prompt")["carried"] == pytest.approx(147 * 2)
    servers = [r for r in habits([a]) if r["habit"] == "server"]
    assert len(servers) == 1 and servers[0]["advice"].endswith("never called: garden")
    garden = next(e for e in a.entries if e.block.server == "garden")
    assert garden.requests == 2 and servers[0]["carried"] == pytest.approx(garden.block.tokens * 2)


def test_turning_point_by_hand(tmp_path):
    log = Log().user("go")
    big = "\n".join(f"record_{i:05d}_value" for i in range(1500))
    log.reply("m0", 0, 1_000, 0, 1, [call("t0", "Bash", command="dump")])
    log.result("t0", big)
    size = 1_000 + 30_000
    for i in range(1, 16):
        text = "record_00001_value record_00002_value record_00003_value" if i == 4 else "next"
        log.reply(f"m{i}", 0, size, 0, 1, [say(text)])
        size += 1
    a = run(log, tmp_path)
    block = next(e for e in a.entries if e.block.category == "command output")
    assert block.use.last == 4
    # last used by request index 4, so it is idle from index 5, which is request 6 of 16
    assert (a.turning["request"], a.turning["requests_after"]) == (6, 11)
    assert a.turning["carried_after"] == pytest.approx(block.block.tokens * 11)


def test_calibration_finds_the_factor_and_a_held_out_error(tmp_path):
    log, size = Log().user("go"), 10_000
    log.reply("m0", 0, size, 0, 10, [call("t0", "Bash", command="ls")])
    for i in range(1, 13):
        log.result(f"t{i - 1}", "가" * 1000)  # estimated 1,470, reported 10% more or 20% more in turn
        size += 10 + round(1470 * (1.1 if i % 2 else 1.2))
        log.reply(f"m{i}", 0, size, 0, 10, [call(f"t{i}", "Bash", command="ls")])
    a = run(log, tmp_path)
    assert a.factors["Korean"] == pytest.approx(1.15, abs=0.001)
    steps, typical, overall = a.step_error["Korean"]
    # each half holds one kind of step, so each is predicted with the factor of the other: 1.2/1.1 and 1.1/1.2
    assert steps == 12
    assert typical == pytest.approx((0.0909 + 0.0833) / 2, abs=0.001)
    assert overall == pytest.approx(0, abs=0.001)
    assert "English" not in a.step_error


def test_estimates_against_measured_probes():
    # sizes measured with Claude Haiku 5.5: the text eight times, minus the empty prompt
    english = (
        "Soil that has been worked for many years needs rest. Farmers in the valley leave one field empty each season and let clover grow on it, "
        "which returns nitrogen to the ground and keeps the rain from washing the topsoil away. It costs them part of the harvest, "
        "but the next year the wheat is taller and the ground holds water longer.\n"
    )
    tokens, kind = estimate(english * 8)
    assert kind == "English" and tokens == pytest.approx(824, rel=0.05)
    assert estimate("가" * 10) == (pytest.approx(14.7), "Korean")
    assert estimate("a_1 = b[2];")[1] == "code and logs"


def test_models_images_and_prices(tmp_path):
    assert model_factor("claude-haiku-4-5-20251001") == pytest.approx(1 / 1.3)
    assert model_factor("claude-opus-4-20250514") == pytest.approx(1 / 1.3)
    assert model_factor("claude-opus-4-7") == 1
    png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\0" * 8 + struct.pack(">II", 200, 200)).decode()
    assert image_size(png) == (200, 200)
    assert image_tokens((200, 200), "claude-opus-5-5") == 64
    assert image_tokens((3840, 2160), "claude-opus-5-5") == 4784
    assert rates(PRICES, "claude-haiku-5-5-20260901", 100_001)[0] == 0.5
    assert rates(PRICES, "claude-haiku-5-5-20260901", 100_000)[0] == 0.1
    assert rates(PRICES, "claude-opus-5-5", 1, fast=True, us_only=True)[0] == pytest.approx(8.8)
    assert rates(PRICES, "other", 1) is None
    f = tmp_path / "p.json"
    f.write_text('{"other": [1, 2, 3, 4]}', encoding="utf-8")
    assert load(str(f))["other"] == [1, 2, 3, 4]
    f.write_text('{"other": [1, 2]}', encoding="utf-8")
    with pytest.raises(PriceError, match="four numbers"):
        load(str(f))


def test_nothing_to_account_for(tmp_path):
    with pytest.raises(TranscriptError, match="no model replies"):
        read(Log().user("hi").save(tmp_path / "s.jsonl"))
    with pytest.raises(TranscriptError, match="cannot read"):
        read(tmp_path / "missing.jsonl")


def test_odd_lines_do_not_stop_it(tmp_path):
    f = simple().save(tmp_path / "s.jsonl")
    f.write_text("not json\n[1]\n{}\n" + f.read_text(encoding="utf-8") + '{"type":"user","message":null}\n{"type":"attachment","attachment":7}\n', encoding="utf-8")
    a = account(read(f), PRICES)
    assert (a.reported, a.session.bad_lines) == (33_150, 1)
    assert THINK["thinking"] == ""


def test_block_across_cache_write_and_fresh_input_by_hand(tmp_path):
    log = Log().user("go")
    log.reply("m1", 0, 10_000, 0, 1_030, [call("t1", "Bash", command="ls")])
    log.result("t1", KOREAN)
    log.reply("m2", 10_000, 1_000, 500, 5, [say("ok")], hour=1_000)
    a = run(log, tmp_path)
    # request 2 is 12,500: 10,000 read, 2,000 written at (5 + 8) / 2, 500 fresh at 4. The result fills 11,030 to 12,500.
    assert a.dollars * 1e6 == pytest.approx(50_000 + 2_000 + 5_000 + 8_000 + 2_000)
    assert of(a, "command output")["dollars"] * 1e6 == pytest.approx(970 * 6.5 + 500 * 4)
    assert of(a, "replies and tool calls")["dollars"] * 1e6 == pytest.approx(1_030 * 6.5)


def rerun(second="pytest", edit=False):
    log = Log().user("go")
    log.reply("m1", 0, 9_000, 0, 10, [call("t1", "Bash", command="pytest")])
    log.result("t1", KOREAN)
    given = {"file_path": "/w/a.py", "old_string": "a", "new_string": "b"}
    log.reply("m2", 9_000, 1_480, 0, 10, [call("t2", "Edit", **given) if edit else say("again"), call("t3", "Bash", command=second)])
    log.result("t3", KOREAN)
    log.reply("m3", 10_480, 1_480, 0, 10, [say("ok")])
    return log


def test_command_run_again_is_a_repeat_only_when_nothing_was_edited(tmp_path):
    a = run(rerun(), tmp_path)
    row = next(r for r in habits([a]) if r["habit"] == "repeat")
    assert row["carried"] == pytest.approx(1470) and row["low"] == 0  # it may have been run to see a change
    for log in (rerun(edit=True), rerun(second="make check")):
        assert all(e.repeat_of is None for e in run(log, tmp_path).entries)


def test_repeat_saves_only_while_the_first_copy_was_there(tmp_path):
    log = rerun()  # the second result is row 5
    log.row("system", subtype="compact_boundary", compactMetadata={"preservedMessages": {"uuids": ["u5"]}})
    log.reply("m4", 0, 10_000, 0, 5, [say("ok")])
    a = run(log, tmp_path)
    again = next(e for e in a.entries if e.repeat_of is not None)
    assert (again.requests, again.saves) == (2, 0.5)


def test_message_id_that_comes_back_much_later_counts_once(tmp_path):
    log = Log().user("go")
    for i in [*range(30), 0]:
        log.reply(f"m{i}", 0, 1_000, 0, 5, [say("ok")])
    assert run(log, tmp_path).reported == 30_000


def test_no_input_tokens_and_long_unbroken_text(tmp_path):
    a = run(Log().user("go").reply("m1", 0, 0, 0, 0, [say("ok")]), tmp_path)
    assert (a.reported, a.dollars) == (0, 0)
    assert signs("a" * 1_000_000 + " src/one/two.py") == {"a" * 1_000_000: "word", "src/one/two.py": "path", "\n" + "a" * 1_000_000 + " src/one/two.py": "line"}


def test_values_of_the_wrong_type_do_not_stop_it(tmp_path):
    log = simple()
    log.rows += [{"type": "user", "uuid": ["x"], "message": "text"}, {"type": "assistant", "uuid": "y", "message": {"id": ["z"], "usage": {}}}]
    log.rows[-3]["message"]["content"] += [{"type": "text", "text": 5}, {"type": "thinking", "thinking": 5}]
    assert run(log, tmp_path).reported == 33_150


def test_use_is_seen_again_after_a_rewind(tmp_path):
    names = "alpha_beta_1 gamma_delta_2 eps_zeta_3 "
    log = Log().user("go")
    log.reply("m1", 0, 9_000, 0, 10, [say("starting with theta_iota_4"), call("t1", "Bash", command="cat a")])  # row 2, stays
    log.result("t1", names + KOREAN)
    log.reply("m2", 9_000, 1_600, 0, 10, [say("fine")])
    log.user("once more", parentUuid="u2")
    log.reply("m3", 0, 9_020, 0, 10, [call("t2", "Bash", command="cat a")])
    log.result("t2", names + "theta_iota_4 " + KOREAN)
    log.reply("m4", 9_020, 1_600, 0, 10, [say(names + "theta_iota_4")])
    a = run(log, tmp_path)
    gone, new = [e for e in a.entries if e.block.category == "command output"]
    assert a.session.rewinds == 1
    assert (gone.requests, gone.use.level) == (1, "none")
    assert (new.use.level, new.use.found["name"]) == ("clear", 3)  # theta_iota_4 was already said before the result


def test_same_command_with_another_description_is_a_repeat(tmp_path):
    log = rerun()
    log.rows[1]["message"]["content"][0]["input"]["description"] = "Run the tests"
    log.rows[3]["message"]["content"][1]["input"]["description"] = "Run them again"
    first, again = [e for e in run(log, tmp_path).entries if e.block.category == "command output"]
    assert (first.habit, again.habit) == ("filter", "repeat")


def test_line_of_an_attached_file_is_recognised(tmp_path):
    line = "a line of the file that is long enough to count"
    log = Log().user("go")
    log.row("attachment", attachment={"type": "file", "filename": "/w/a.py"}, rendered=[f"1\t{line}\n2\tb"])
    log.reply("m1", 0, 9_000, 0, 10, [say(line)])
    entry = next(e for e in run(log, tmp_path).entries if e.block.category == "files read")
    assert (entry.use.level, entry.use.found["line"]) == ("clear", 1)


def test_own_prices_hold_for_dated_names_and_long_prompts(tmp_path):
    f = tmp_path / "p.json"
    f.write_text('{"mine-20260101": [1, 2, 3, 4], "claude-haiku-5-5": [5, 6, 7, 8]}', encoding="utf-8")
    table = load(str(f))
    assert rates(table, "mine-20260101", 1) == [1, 2, 3, 4]
    assert rates(table, "claude-haiku-5-5", 100_001) == [5, 6, 7, 8]


def test_costs_are_the_same_as_when_every_block_is_priced_in_every_request(tmp_path):
    rnd = random.Random(3)
    log, size = Log().user("go"), 9_000
    log.row("attachment", attachment={"type": "prompt_snapshot", "systemPrompt": ["word " * 200], "tools": [{"name": "Bash", "description": "runs it"}]})
    for i in range(60):
        read_part, write = rnd.choice([(size, 700), (size, 700), (0, size + 700), (size // 2, size // 2)])
        log.reply(f"m{i}", read_part, write, rnd.choice([0, 300]), 50, [say(f"step {i}"), call(f"t{i}", "Bash", command=f"run {i}")], hour=rnd.choice([0, 200]))
        size += 900
        log.result(f"t{i}", KOREAN[: rnd.randint(1, 900)])
        if i in (20, 41):
            log.row("system", subtype="compact_boundary", compactMetadata={"preservedMessages": {"uuids": [log.rows[-1]["uuid"]]}})
            size = 12_000
    a = run(log, tmp_path)
    front = ("system prompt", "tool definitions")
    order = sorted(a.entries, key=lambda e: (e.block.category not in front, e.block.enter if e.block.category not in front else 0, e.block.category not in ("thinking", "replies and tool calls")))
    wanted = {id(e): 0.0 for e in a.entries}
    for q, r in enumerate(a.session.requests):
        carried = [e for e in order if e.block.enter <= q < e.block.leave]
        known = sum(e.block.tokens for e in carried)
        at = min(max(a.stacks["not explained"][0], 0), r.prompt)
        stretch = (r.prompt - at) / known
        written = r.write_5m + r.write_1h
        write_price = (r.write_5m * 5 + r.write_1h * 8) / written if written else 0
        for e in carried:
            end = at + e.block.tokens * stretch
            cached = max(0, min(end, r.read) - at)
            new = max(0, min(end, r.read + written) - max(at, r.read))
            wanted[id(e)] += (cached * 0.2 + new * write_price + (end - at - cached - new) * 4) / stretch
            at = end
    for e in a.entries:
        assert e.requests == e.block.leave - e.block.enter
        assert e.dollars * 1e6 == pytest.approx(wanted[id(e)], abs=0.01)


def test_long_session_does_not_take_minutes(tmp_path):
    log, size = Log().user("go"), 9_000
    for i in range(3_000):
        given = {"file_path": "/w/a.py", "offset": i} if i % 3 else {"command": f"ls {i}"}
        log.reply(f"m{i}", size, 500, 0, 20, [say(f"step_{i:05d}_x"), call(f"t{i}", "Read" if i % 3 else "Bash", **given)])
        log.result(f"t{i}", "\n".join(f"{i + k}\trow_{i:05d}_{k:03d} value" for k in range(20)))
        size += 500
    session = read(log.save(tmp_path / "s.jsonl"))
    start = time.process_time()
    account(session, PRICES)
    assert time.process_time() - start < 10  # under 1 second here, 0.1.0 needed more than 20
