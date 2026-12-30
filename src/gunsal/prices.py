"""Prices in US dollars per million tokens, and what one request's input cost."""

from __future__ import annotations

import json
import re
from pathlib import Path

SOURCE = "https://platform.claude.com/docs/en/about-claude/pricing"
READ_ON = "2026-12-30"

# model: input, 5-minute cache write, 1-hour cache write, cache read
PRICES: dict[str, list[float]] = {
    "claude-fable-5-2": [8, 10, 16, 0.20],
    "claude-mythos-5-2": [8, 10, 16, 0.20],
    "claude-fable-5-1": [10, 12.5, 20, 0.25],
    "claude-mythos-5-1": [10, 12.5, 20, 0.25],
    "claude-fable-5": [10, 12.5, 20, 1],
    "claude-mythos-5": [10, 12.5, 20, 1],
    "claude-opus-5-6": [4, 5, 8, 0.20],
    "claude-opus-5-5": [4, 5, 8, 0.20],
    "claude-opus-5": [5, 6.25, 10, 0.50],
    "claude-opus-4-8": [5, 6.25, 10, 0.50],
    "claude-opus-4-7": [5, 6.25, 10, 0.50],
    "claude-opus-4-6": [5, 6.25, 10, 0.50],
    "claude-opus-4-5": [5, 6.25, 10, 0.50],
    "claude-opus-4-1": [15, 18.75, 30, 1.50],
    "claude-opus-4": [15, 18.75, 30, 1.50],
    "claude-sonnet-5-6": [2, 2.5, 4, 0.10],
    "claude-sonnet-5-5": [2, 2.5, 4, 0.10],
    "claude-sonnet-5": [2, 2.5, 4, 0.20],
    "claude-sonnet-4-6": [3, 3.75, 6, 0.30],
    "claude-sonnet-4-5": [3, 3.75, 6, 0.30],
    "claude-sonnet-4": [3, 3.75, 6, 0.30],
    "claude-haiku-5-5": [0.10, 0.125, 0.20, 0.01],
    "claude-haiku-5-5 over 100000": [0.50, 0.625, 1, 0.05],
    "claude-haiku-4-5": [1, 1.25, 2, 0.10],
}
LONG = " over 100000"  # rows with this ending hold for prompts above that many tokens
FAST = {"claude-fable-5-2", "claude-mythos-5-2", "claude-opus-5-6", "claude-opus-5-5", "claude-opus-5"}  # twice the price


class PriceError(ValueError):
    pass


def load(file: str | None) -> dict[str, list[float]]:
    """The built-in table, with the models in FILE replaced or added."""
    if not file:
        return PRICES
    try:
        new = json.loads(Path(file).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise PriceError(f"cannot read the price file {file}: {e}") from e
    if not isinstance(new, dict):
        raise PriceError(f"{file} must hold an object of model names, see gunsal prices")
    for model, row in new.items():
        if not (isinstance(row, list) and len(row) == 4 and all(isinstance(x, (int, float)) and not isinstance(x, bool) and x >= 0 for x in row)):
            raise PriceError(f"{file}: {model} needs four numbers: input, 5-minute cache write, 1-hour cache write, cache read (dollars per million tokens)")
    # A model that is replaced does not keep the built-in row for long prompts.
    return {k: v for k, v in PRICES.items() if k.removesuffix(LONG) not in new} | new


def rates(table: dict[str, list[float]], model: str, prompt: int, fast: bool = False, us_only: bool = False) -> list[float] | None:
    """The four prices that hold for this request, or None for a model that is not in the table."""
    name = model if model in table else re.sub(r"-\d{8}$", "", model)
    row = table.get(name + LONG) if prompt > 100_000 else None
    row = row or table.get(name)
    if row is None:
        return None
    k = (2.0 if fast and name in FAST else 1.0) * (1.1 if us_only else 1.0)
    return [x * k for x in row]
