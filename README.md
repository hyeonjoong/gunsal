# gunsal

Shows which parts of a Claude Code session's context were carried from request to request without a visible use.

A coding agent sends its whole context again with every request, so a log that was needed once is paid for dozens of times. In a study of coding agent sessions, useless, redundant and expired information was widespread, and removing it cut input tokens by 39.9% to 59.7% with the same performance ([arXiv 2509.23586](https://arxiv.org/abs/2509.23586)). gunsal (Korean for flab) reads the transcript of a finished or running session and shows which parts of yours were carried without a visible use.

[Korean](https://github.com/hyeonjoong/gunsal/blob/main/README.ko.md) | [Design notes (Korean)](https://github.com/hyeonjoong/gunsal/blob/main/docs/planning.ko.md)

This is the start of the report for the invented session in [examples](https://github.com/hyeonjoong/gunsal/blob/main/examples/session.jsonl), shortened at the dots:

```text
Session examples/session.jsonl
Carried in total: 2.5M input tokens over 31 requests, 96% of them read from the cache.
Input cost at list prices: $0.931 (prices read on 2026-12-30, not a bill).
0 compactions.

Where the tokens went
                                blocks  size  carried   share    cost  no visible use
files read                           2   42k     1.2M   48.1%  $0.434              0%
command output                      26   22k     484k   19.6%  $0.203            100%
search and web results               1  4.4k     124k    5.0%  $0.046            100%
instructions and lists               2  2.4k      76k    3.1%  $0.027               -
replies and tool calls              30  1.4k      21k    0.9%  $0.011               -
thinking                            26   990      17k    0.7%  $0.007               -
typed messages                       2    62     1.8k    0.1%  $0.001               -
other tool results                   1     8      202    0.0%  $0.000            100%
not explained, since the start                   565k   22.9%  $0.200               -
not explained, added later                      -6.8k   -0.3%  $0.002               -
reported by the API                              2.5M  100.0%  $0.931
Too high and too low can cancel out. Without signs, the remainder added later is 0.4%.
Carried is the size times the number of requests that included it. A negative remainder means the estimates came out too high.

Largest blocks with no visible use (10 of 28)
block                                             size  since request  carried by  carried    cost
Bash pytest -v                                     12k              3          29     361k  $0.130
Grep place(                                       4.4k              4          28     124k  $0.046
...

Read or run again while the same content was still there
block                        size  since request  carried by  carried    cost
Read /work/stock/shelves.py   21k              5          27     562k  $0.209

Where most results were no longer visibly used
From request 6 to the end, at least half of the results, files and pastes in the context were never visibly used again. At that point it was 58k of 58k tokens. The 26 requests from there carried them for 1.5M tokens. Compacting or starting fresh there saves at most that much, minus the summary. This overlaps with the list below.

What would have carried less
- Read a range (offset and limit) instead of the whole file. 1 block, at most 588k carried tokens, about $0.212 at most.
- Do not read or run the same thing again while it is still in the context. 1 block, 521k to 602k carried tokens, about $0.209.
- Pipe long command output through a filter or into a file (assumes 500 tokens would do). 1 block, at most 347k carried tokens, about $0.125 at most.
...

- code and logs: typical error 7% per step, +1% overall, on 28 steps not used for fitting them (sizes multiplied by 1.05).
```

## Start

```bash
pip install git+https://github.com/hyeonjoong/gunsal
```

```bash
gunsal session
```

It needs Python 3.11 or newer. That reports on your latest session. Everything stays on your computer.

| command | does |
|---|---|
| `gunsal session ID` | one session or subagent, by id, the beginning of an id, or file |
| `gunsal session --html report.html` | a new page with area charts over the requests, for light and dark screens and phones |
| `gunsal session --json` | the same numbers as data |
| `gunsal all --days 7` | all sessions and subagents whose file changed in the last 7 days, each counted whole, `--days 0` for everything |
| `gunsal prices` | the built-in prices, as a start for your own file |

`--prices FILE` replaces or adds prices. `--hide-names` leaves out file names, commands and server names, so that a report can be shared.

## How it works

1. Sizes. Claude Code writes the reported usage of every request into the transcript. The size of replies and thinking comes from there. Other texts are estimated from their letters, digits and marks, and the estimates are corrected with the reported growth of the prompt in the same session. The report states the error for Korean, English, and code and logs, measured on steps that were not used for the correction.
2. Remainder. What the reported numbers contain and the blocks do not explain is printed as its own rows, positive or negative. It is not folded into another category.
3. Cost. A block costs its size times the number of requests that carried it. In dollars, each request is split into the part read from the cache, the part written to it and the rest, in the order of the prompt. A block that was carried across an expired cache pays the write price again. Prices are from the [official page](https://platform.claude.com/docs/en/about-claude/pricing), read on 2026-12-30.
4. Signs of use. For each result, file or paste, gunsal takes the lines, names, numbers and paths that were not in the context before, and looks for them in later replies, commands and edits. Short names, round numbers, years and import lines do not count, because they turn up by accident.
5. Turning point. The earliest request from which, until the end, at least half of the results, files and pastes were never visibly used again.
6. Habits. Each block is assigned to the one habit that would have avoided most of it: no repeated read, a range, a filter, a subagent, an MCP server turned off, a shorter skill list. Savings are a range for a file read again unchanged, servers that were never called and an unused skill list. For the others they are an upper limit, because it depends on whether the part left out mattered. A command that ran again after an edit is not counted as a repeat.

No visible use is not proof that a block was useless. A log that was read and found to be fine looks the same as one that was ignored. Use the list to decide what to look at.

## What was tested

- Invented transcripts whose tokens and dollars were added up by hand, including streamed replies, results that arrive in the middle of a reply, compaction, rewinding, an expired cache, resumed sessions and subagents.
- The estimate without any correction, on four new texts sent to Claude Haiku 5.5: 2% too high for Korean, 4% too high for English, 11% too low for code, 10% too low for logs. One text each, so treat these as rough. An English text used for fitting was off by 14%.
- Six short real sessions with Claude Haiku 5.5 on an invented project, three for each of two prompts. The remainder was -3% to -10% from the start and 0% to 8% added later. For the sessions told to read the whole file and run the full tests, gunsal pointed at the unfiltered test output. The other prompt asked for filtered output and ranges. All six solved the task. They carried 304k tokens on average without and 116k with these habits. The prompts were written to differ in this way, so this shows that the numbers follow the habits, not how much you will save.

## Limits

- Tool definitions and the system prompt can only be itemised when the transcript records them, which newer versions of Claude Code do. Otherwise they are the remainder from the start. Their sizes cannot be corrected with measured growth and are the least certain.
- A file counts as used when it is edited later, even if one line would have been enough. The used part is one range from the first to the last recognised line, so a file used at both ends is not reported.
- Signs can match by accident. How often has not been measured on public data.
- A file changed through a shell command does not count as edited, and names shorter than 8 characters leave no sign. Such use can be missed.
- Meaning is not recognised. "All tests pass" after a long log counts as no visible use of the log.
- When Claude Code removes something from the context without writing it down, blocks are counted for too long and the remainder turns negative. The report says when the prompt shrank without a record.
- The request that writes a compaction summary is not in the transcript, so its cost is missing.
- An MCP server counts as never called if this session did not call it. Its subagents may have.
- Rewinding is recognised from the message links and a smaller prompt. This was tested on an invented transcript only.
- Dollars are list prices for input. They are not a bill and mean little on a subscription. Output is not included.
- The format of the transcripts is not documented and can change.

## Similar tools

[ContextViz](https://github.com/last-brain-cell/ContextViz) shows the content of the context in an app, including content that was carried more than once. It assigns the remainder to the system prompt. [cctx](https://pypi.org/project/cctx-cli/) finds patterns such as retry loops and results that stayed long after their last reference, and writes rules for CLAUDE.md. [ctxprof](https://github.com/rishidandu/ctxprof) is the closest: an HTML report with the time each item stayed after its last use, repeated reads and a separate unattributed part. I read their descriptions on 2026-12-30 and did not run them. In none of them did I find a measured error for the size estimates, which gunsal reports for each session that is long enough.

## Development

```bash
pip install -e ".[test]"
```

```bash
pytest -n auto
```

`python examples/make_session.py` writes the example again. There are no dependencies. MIT license.
