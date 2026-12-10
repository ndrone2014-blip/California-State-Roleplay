"""Small pure helpers (no Discord imports) so they can be unit-tested: money amounts, XP, spam, durations."""
from __future__ import annotations

import math
import re
from typing import Optional


def parse_amount(raw: str, available: float) -> int:
    """'all', 'half', '50%', '10k', '1.5m', '2,500' -> int. Raises ValueError for anything invalid."""
    s = (raw or "").strip().lower().replace(",", "").replace("_", "")
    if s in {"all", "max", "everything"}:
        return int(available)
    if s == "half":
        return int(available // 2)
    m = re.fullmatch(r"(\d+(?:\.\d+)?)%", s)
    if m:
        return int(available * min(float(m.group(1)), 100) / 100)
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([kmb]?)", s)
    if not m:
        raise ValueError("Enter a number like `500`, `10k`, `1.5m`, `half` or `all`.")
    value = float(m.group(1)) * {"": 1, "k": 1e3, "m": 1e6, "b": 1e9}[m.group(2)]
    if not math.isfinite(value) or value > 1e15:
        raise ValueError("That number is too large.")
    return int(value)


def xp_for_next(level: int) -> int:
    return 5 * level * level + 50 * level + 100


def level_from_xp(total: int) -> tuple[int, int, int]:
    """total XP -> (level, xp into this level, xp needed for the next level)"""
    level = 0
    while total >= xp_for_next(level):
        total -= xp_for_next(level)
        level += 1
    return level, total, xp_for_next(level)


def looks_like_spam(text: str) -> bool:
    t = re.sub(r"<a?:\w+:\d+>|<@!?\d+>|https?://\S+", "", text.lower()).strip()
    letters = re.sub(r"[^a-z]", "", t)
    if len(letters) < 3:
        return True
    if len(set(letters)) <= 2:                                  # "aaaaaa", "hahahaha"
        return True
    if re.search(r"[bcdfghjklmnpqrstvwxz]{6,}", letters):       # keyboard mash "sdfghjk"
        return True
    return False


def parse_duration(text: str) -> Optional[int]:
    total = 0
    for n, unit in re.findall(r"(\d+)\s*([smhdw])", (text or "").lower()):
        total += int(n) * {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[unit]
    return total or None


def fmt_duration(seconds: float) -> str:
    s = int(seconds)
    if s < 3600:
        return f"{max(1, s // 60)}m"
    if s < 86400:
        return f"{s // 3600}h {s % 3600 // 60}m"
    return f"{s // 86400}d {s % 86400 // 3600}h"
