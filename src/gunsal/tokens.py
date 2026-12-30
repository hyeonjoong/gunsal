"""Token estimates without a tokenizer.

The weights were fitted by hand on eight invented texts (Korean, English, code, logs) whose size was measured with
Claude Haiku 5.5 on 2026-12-30, and then checked on four new texts: +2% Korean, +4% English, -11% code, -10% logs.
A session's own usage numbers correct them further, see account.calibrate.
"""

from __future__ import annotations

import base64
import re
import struct

WIDE = re.compile(r"[\u1100-\u11ff\u3040-\u30ff\u3130-\u318f\u3400-\u9fff\uac00-\ud7a3]")
PIECE = re.compile(r"[A-Z]?[a-z]+|[A-Z]+")
DIGIT = re.compile(r"\d")
MARK = re.compile(r"[^\w\s]|_")
GAP = re.compile(r"\n\s*|  +")
OLD_TOKENIZER = 1 / 1.3  # "approximately 30% more tokens for the same text" from Claude 4.7 on, pricing page

KINDS = ("Korean", "English", "code and logs")


def estimate(text: str) -> tuple[float, str]:
    """Tokens for the newer Claude tokenizer, and which kind of text it mostly is."""
    pieces = PIECE.findall(text)
    wide = 1.47 * len(WIDE.findall(text))
    words = 0.2 * sum(map(len, pieces)) + 0.8 * len(pieces)
    marks = 0.8 * (len(DIGIT.findall(text)) + len(MARK.findall(text)))
    total = wide + words + marks + 0.5 * len(GAP.findall(text))
    kind = "Korean" if wide > total / 2 else "code and logs" if marks > total / 5 else "English"
    return total, kind


def version(model: str) -> tuple[int, int]:
    """(5, 6) for claude-opus-5-6, (4, 5) for claude-haiku-4-5-20251001. Unknown names count as new."""
    m = re.match(r"claude-[a-z]+-(\d+)(?:-(\d{1,2}))?(?!\d)", model)
    return (int(m[1]), int(m[2] or 0)) if m else (99, 0)


def model_factor(model: str) -> float:
    return 1.0 if version(model) >= (4, 7) else OLD_TOKENIZER


def image_size(data: str) -> tuple[int, int] | None:
    """Width and height from the first bytes of a base64 PNG, GIF, JPEG or WebP."""
    try:
        raw = base64.b64decode(data[:200_000])
        if raw[:8] == b"\x89PNG\r\n\x1a\n":
            return struct.unpack(">II", raw[16:24])
        if raw[:4] == b"GIF8":
            return struct.unpack("<HH", raw[6:10])
        if raw[:4] == b"RIFF" and raw[12:16] == b"VP8X":
            return 1 + int.from_bytes(raw[24:27], "little"), 1 + int.from_bytes(raw[27:30], "little")
        if raw[:4] == b"RIFF" and raw[12:16] == b"VP8 ":
            w, h = struct.unpack("<HH", raw[26:30])
            return w & 0x3FFF, h & 0x3FFF
        if raw[:2] == b"\xff\xd8":
            i = 2
            while i + 9 < len(raw):
                if raw[i] != 0xFF:
                    return None
                if raw[i + 1] in (0xC0, 0xC1, 0xC2):
                    h, w = struct.unpack(">HH", raw[i + 5 : i + 9])
                    return w, h
                i += 2 + struct.unpack(">H", raw[i + 2 : i + 4])[0]
    except (ValueError, struct.error):
        pass
    return None


def image_tokens(size: tuple[int, int] | None, model: str) -> float:
    """28 x 28 pixel patches after downscaling, from the vision page of the Claude docs (read 2026-12-30)."""
    edge, most = (2576, 4784) if version(model) >= (4, 7) else (1568, 1568)
    if not size or min(size) < 1:
        return float(most) / 2  # size unknown: middle of the possible range
    w, h = size
    scale = min(1.0, edge / max(w, h))
    cost = -(-w * scale // 28) * -(-h * scale // 28)
    return float(min(cost, most))
