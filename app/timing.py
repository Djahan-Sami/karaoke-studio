from __future__ import annotations

import re
import unicodedata
from statistics import median
from typing import Any


MIN_FINAL_WORD_SECONDS = 0.28
MAX_FINAL_WORD_SECONDS = 1.4


def _syllable_count(text: str) -> int:
    letters = "".join(character for character in text if character.isalpha())
    if letters.isupper() and 1 < len(letters) <= 4:
        return len(letters)
    decomposed = unicodedata.normalize("NFKD", letters.casefold())
    plain = "".join(character for character in decomposed if not unicodedata.combining(character))
    return max(1, len(re.findall(r"[aeiouy]+", plain)))


def estimate_final_word_duration(words: list[dict[str, Any]]) -> float:
    """Estimate the last word from the local vocal pace, not the following silence."""
    rates: list[float] = []
    for current, following in zip(words[:-1], words[1:], strict=False):
        interval = float(following.get("start") or 0) - float(current.get("start") or 0)
        if 0.08 <= interval <= 2.0:
            rates.append(interval / _syllable_count(str(current.get("text") or "")))
    seconds_per_syllable = min(0.65, max(0.18, median(rates) if rates else 0.32))
    syllables = _syllable_count(str(words[-1].get("text") or "")) if words else 1
    duration = seconds_per_syllable * syllables * 1.15
    return round(min(MAX_FINAL_WORD_SECONDS, max(MIN_FINAL_WORD_SECONDS, duration)), 3)


def tighten_final_word_timings(lines: list[dict[str, Any]]) -> bool:
    """Shorten artificial final-word tails in place and report whether data changed."""
    changed = False
    for index, line in enumerate(lines):
        words = line.get("words") or []
        if not words:
            continue
        last = words[-1]
        start = float(last.get("start") or line.get("start") or 0)
        current_end = float(last.get("end") or start)
        corrected_end = round(start + estimate_final_word_duration(words), 3)
        following_start = (
            float(lines[index + 1].get("start") or 0)
            if index + 1 < len(lines)
            else None
        )
        if following_start is not None and following_start > start + 0.08:
            corrected_end = round(min(corrected_end, following_start - 0.03), 3)
        if current_end > corrected_end + 0.02:
            last["end"] = corrected_end
            changed = True
        if following_start is not None:
            current_line_end = float(line.get("end") or current_end)
            capped_line_end = round(max(float(line.get("start") or 0) + 0.3, following_start - 0.03), 3)
            if current_line_end > capped_line_end + 0.02:
                line["end"] = capped_line_end
                changed = True
    return changed
