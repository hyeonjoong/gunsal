# Changelog

## 0.1.1 (2026-12-30)

- After rewinding, a result that was fetched again and then used was reported as having no visible use.
- A command run again with a differently worded description was not reported as a repeat.
- A line copied from an attached file was not recognised as use.
- `--prices`: a model name that ends in a date was ignored, and a new price for Claude Haiku 5.5 did not hold for prompts above 100,000 tokens.
- The time grew with the square of the number of requests. An invented session with 2,000 requests took 10 seconds and now takes less than 1.
- `gunsal session` did not find the subagents that `gunsal all` lists.
- Without any reported input tokens, the last row of the table said 1 instead of 0.

## 0.1.0 (2026-12-30)

First release: an account of the context of one Claude Code session or of all of them, with reported totals, calibrated estimates and their error, an unexplained remainder, signs of use, repeated reads, a turning point, habits with estimated savings, JSON output and an HTML page with area charts.
