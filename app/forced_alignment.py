from __future__ import annotations

import os
import re
import unicodedata
from copy import deepcopy
from pathlib import Path
from statistics import mean
from typing import Any


def _normalize(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return "".join(character for character in decomposed if character.isalnum())


def _tokens(text: str) -> list[str]:
    return [part for part in re.findall(r"[^\s]+", text) if _normalize(part)]


def alignment_chunks(
    lines: list[dict[str, Any]],
    duration: float,
    *,
    max_lines: int = 4,
    padding: float = 10.0,
) -> list[dict[str, Any]]:
    """Group lyrics into bounded acoustic search windows."""
    chunks: list[dict[str, Any]] = []
    for first in range(0, len(lines), max_lines):
        last = min(len(lines), first + max_lines)
        group = lines[first:last]
        if not group:
            continue
        coarse_start = float(group[0].get("start") or 0)
        coarse_end = float(group[-1].get("end") or coarse_start + 1)
        word_count = sum(len(_tokens(str(line.get("text") or ""))) for line in group)
        start = max(0.0, coarse_start - padding)
        end = min(duration, coarse_end + padding) if duration else coarse_end + padding

        # A bad transcript can collapse several lines into a tiny interval. Give
        # the acoustic model enough signal to find the complete known passage.
        minimum_window = min(60.0, max(18.0, word_count * 0.45 + padding * 2))
        if end - start < minimum_window:
            missing = minimum_window - (end - start)
            start = max(0.0, start - missing / 2)
            end = end + missing / 2
            if duration and end > duration:
                start = max(0.0, start - (end - duration))
                end = duration

        chunks.append({
            "first": first,
            "last": last,
            "start": round(start, 3),
            "end": round(end, 3),
            "text": " ".join(str(line.get("text") or "").strip() for line in group),
        })
    return chunks


def _words_with_fallback_timing(line: dict[str, Any]) -> list[dict[str, Any]]:
    tokens = _tokens(str(line.get("text") or ""))
    start = float(line.get("start") or 0)
    end = max(start + 0.3, float(line.get("end") or start + 0.3))
    slot = (end - start) / max(1, len(tokens))
    return [
        {
            "text": token,
            "start": round(start + index * slot, 3),
            "end": round(start + (index + 1) * slot, 3),
            "score": 0.0,
        }
        for index, token in enumerate(tokens)
    ]


def _rebuild_chunk_lines(
    source_lines: list[dict[str, Any]],
    acoustic_words: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], float] | None:
    expected = [token for line in source_lines for token in _tokens(str(line.get("text") or ""))]
    timed = [word for word in acoustic_words if "start" in word and "end" in word]
    if not expected or len(timed) != len(expected):
        return None
    if any(_normalize(expected[index]) != _normalize(str(word.get("word") or "")) for index, word in enumerate(timed)):
        return None

    rebuilt: list[dict[str, Any]] = []
    cursor = 0
    scores: list[float] = []
    for line in source_lines:
        expected_line_words = _tokens(str(line.get("text") or ""))
        selected = timed[cursor:cursor + len(expected_line_words)]
        cursor += len(expected_line_words)
        if not selected:
            return None
        words = []
        for expected_word, aligned_word in zip(expected_line_words, selected, strict=True):
            score = float(aligned_word.get("score") or 0)
            scores.append(score)
            words.append({
                "text": expected_word,
                "start": round(float(aligned_word["start"]), 3),
                "end": round(float(aligned_word["end"]), 3),
                "score": round(score, 3),
            })
        rebuilt.append({
            "text": str(line.get("text") or "").strip(),
            "start": words[0]["start"],
            "end": max(words[-1]["end"], words[0]["start"] + 0.3),
            "words": words,
        })
    return rebuilt, mean(scores) if scores else 0.0


def force_align_lyrics(
    lines: list[dict[str, Any]],
    vocals_path: Path,
    language: str,
    duration: float,
) -> tuple[list[dict[str, Any]], float, int, int]:
    """Align known lyrics directly against vocals using WhisperX CTC alignment.

    A failed or ambiguous chunk keeps its coarse timing, so one difficult
    passage cannot damage the remainder of the song.
    """
    if not lines or not vocals_path.exists():
        return [], 0.0, 0, 0

    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    import torch
    import whisperx

    device = "cuda" if torch.cuda.is_available() else "cpu"
    audio = whisperx.load_audio(str(vocals_path))
    align_model, metadata = whisperx.load_align_model(language_code=language, device=device)
    chunks = alignment_chunks(lines, duration)
    result_lines = deepcopy(lines)
    scores: list[float] = []
    aligned_count = 0
    previous_end = 0.0

    for chunk in chunks:
        # Repeated choruses can otherwise be attracted to an earlier identical
        # passage inside the padded window. Alignment must always move forward.
        search_start = max(float(chunk["start"]), previous_end + 0.04 if previous_end else 0.0)
        search_end = float(chunk["end"])
        if search_end <= search_start + 1:
            search_end = min(duration, search_start + 15) if duration else search_start + 15
        result = whisperx.align(
            [{"start": search_start, "end": search_end, "text": chunk["text"]}],
            align_model,
            metadata,
            audio,
            device,
            return_char_alignments=False,
        )
        source = lines[chunk["first"]:chunk["last"]]
        rebuilt = _rebuild_chunk_lines(source, result.get("word_segments") or [])
        if rebuilt is None:
            for index in range(chunk["first"], chunk["last"]):
                result_lines[index]["words"] = _words_with_fallback_timing(result_lines[index])
            previous_end = max(previous_end, float(source[-1].get("end") or previous_end))
            continue
        rebuilt_lines, score = rebuilt
        if score < 0.12:
            for index in range(chunk["first"], chunk["last"]):
                result_lines[index]["words"] = _words_with_fallback_timing(result_lines[index])
            previous_end = max(previous_end, float(source[-1].get("end") or previous_end))
            continue
        result_lines[chunk["first"]:chunk["last"]] = rebuilt_lines
        previous_end = float(rebuilt_lines[-1]["end"])
        scores.append(score)
        aligned_count += 1

    confidence = mean(scores) if scores else 0.0
    return result_lines, round(confidence, 3), aligned_count, len(chunks)
