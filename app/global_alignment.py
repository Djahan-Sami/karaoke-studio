from __future__ import annotations

import gc
import os
import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from statistics import mean
from typing import Any

from .timing import estimate_final_word_duration


SAMPLE_RATE = 16_000


def _display_words(text: str) -> list[str]:
    # A lyrics site may put punctuation in its own whitespace-delimited token
    # (`Gaelle !`). Punctuation has no phoneme and must not become a required
    # aligned word.
    return [word for word in re.findall(r"[^\s]+", text.strip()) if any(character.isalnum() for character in word)]


def _normalize_text(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return " ".join(
        "".join(character for character in word if character.isalnum())
        for word in decomposed.split()
        if any(character.isalnum() for character in word)
    )


def _encode_line(text: str, dictionary: dict[str, int], wildcard_id: int) -> tuple[list[int], list[int], list[str]]:
    words = _display_words(text)
    token_ids: list[int] = []
    token_words: list[int] = []
    for word_index, word in enumerate(words):
        for character in word.casefold():
            if character in dictionary:
                token_ids.append(dictionary[character])
                token_words.append(word_index)
            elif character.isalnum():
                token_ids.append(wildcard_id)
                token_words.append(word_index)
        if word_index + 1 < len(words) and "|" in dictionary:
            token_ids.append(dictionary["|"])
            token_words.append(-1)
    return token_ids, token_words, words


def _extract_emissions(model: Any, model_type: str, audio: Any, device: str) -> tuple[Any, Any]:
    import torch

    if len(audio.shape) == 1:
        audio = audio.unsqueeze(0)
    total_samples = audio.shape[-1]
    chunk_samples = 24 * SAMPLE_RATE
    overlap_samples = 2 * SAMPLE_RATE
    stride = chunk_samples - overlap_samples
    emission_parts = []
    time_parts = []

    for start_sample in range(0, total_samples, stride):
        end_sample = min(total_samples, start_sample + chunk_samples)
        waveform = audio[:, start_sample:end_sample].to(device)
        with torch.inference_mode():
            if model_type == "torchaudio":
                logits, _ = model(waveform)
            elif model_type == "huggingface":
                logits = model(waveform).logits
            else:
                raise ValueError(f"Unsupported alignment model: {model_type}")
            emissions = torch.log_softmax(logits[0], dim=-1).cpu()

        start_time = start_sample / SAMPLE_RATE
        end_time = end_sample / SAMPLE_RATE
        frame_duration = (end_time - start_time) / max(1, emissions.shape[0])
        times = start_time + (torch.arange(emissions.shape[0]) + 0.5) * frame_duration
        trim_left = overlap_samples / SAMPLE_RATE / 2 if start_sample else 0.0
        trim_right = overlap_samples / SAMPLE_RATE / 2 if end_sample < total_samples else 0.0
        keep = (times >= start_time + trim_left) & (times < end_time - trim_right)
        emission_parts.append(emissions[keep])
        time_parts.append(times[keep])
        if end_sample >= total_samples:
            break

    return torch.cat(emission_parts), torch.cat(time_parts)


def _candidate_from_endpoint(
    endpoint: int,
    backtrack: Any,
    emissions: Any,
    times: Any,
    tokens: list[int],
    token_words: list[int],
    words: list[str],
) -> dict[str, Any] | None:
    import torch

    token_index = len(tokens)
    time_index = endpoint + 1
    path: list[tuple[int, int, bool]] = []
    while token_index > 0 and time_index > 0:
        changed = bool(backtrack[time_index, token_index])
        path.append((token_index - 1, time_index - 1, changed))
        if changed:
            token_index -= 1
        time_index -= 1
    if token_index:
        return None
    path.reverse()

    word_frames: list[list[int]] = [[] for _ in words]
    word_transition_scores: list[list[float]] = [[] for _ in words]
    transition_scores: list[float] = []
    for path_token, frame, changed in path:
        word_index = token_words[path_token]
        if word_index >= 0 and changed:
            word_frames[word_index].append(frame)
        if changed:
            transition_score = float(torch.exp(emissions[frame, tokens[path_token]]))
            transition_scores.append(transition_score)
            if word_index >= 0:
                word_transition_scores[word_index].append(transition_score)
    if any(not frames for frames in word_frames):
        return None

    typical_frame = float((times[-1] - times[0]) / max(1, len(times) - 1))
    aligned_words = []
    for word, frames, scores in zip(words, word_frames, word_transition_scores, strict=True):
        aligned_words.append({
            "text": word,
            "start": round(float(times[frames[0]] - typical_frame / 2), 3),
            "end": round(float(times[frames[-1]] + typical_frame / 2), 3),
            "score": round(mean(scores), 3) if scores else 0.0,
        })
    return {
        "start": aligned_words[0]["start"],
        "end": aligned_words[-1]["end"],
        "score": mean(transition_scores) if transition_scores else 0.0,
        "words": aligned_words,
    }


def line_candidates(
    text: str,
    emissions: Any,
    times: Any,
    dictionary: dict[str, int],
    blank_id: int,
    *,
    limit: int = 10,
) -> list[dict[str, Any]]:
    import torch
    import torch.nn.functional as functional

    non_blank = torch.ones(emissions.shape[1], dtype=torch.bool)
    non_blank[blank_id] = False
    wildcard = emissions[:, non_blank].max(dim=1).values.unsqueeze(1)
    searchable = torch.cat([emissions, wildcard], dim=1)
    tokens, token_words, words = _encode_line(text, dictionary, emissions.shape[1])
    if not tokens or not words:
        return []

    token_tensor = torch.tensor(tokens, dtype=torch.long)
    frame_count = searchable.shape[0]
    token_count = len(tokens)
    previous = torch.full((token_count + 1,), -torch.inf)
    previous[0] = 0.0
    backtrack = torch.zeros((frame_count + 1, token_count + 1), dtype=torch.bool)
    endpoint_scores = torch.full((frame_count,), -torch.inf)

    for frame in range(frame_count):
        stayed = previous[1:] + searchable[frame, blank_id]
        changed = previous[:-1] + searchable[frame, token_tensor]
        current = torch.empty_like(previous)
        current[0] = 0.0
        current[1:] = torch.maximum(stayed, changed)
        backtrack[frame + 1, 1:] = changed > stayed
        endpoint_scores[frame] = current[-1]
        previous = current

    finite = torch.isfinite(endpoint_scores)
    if not finite.any():
        return []
    safe_scores = endpoint_scores.clone()
    safe_scores[~finite] = -torch.inf
    frames_per_second = max(1, round(len(times) / max(0.1, float(times[-1] - times[0]))))
    peak_window = frames_per_second * 2 + 1
    pooled = functional.max_pool1d(
        safe_scores.view(1, 1, -1), peak_window, stride=1, padding=peak_window // 2
    ).flatten()
    peak_indexes = torch.where((safe_scores == pooled) & finite)[0]
    ranked = peak_indexes[torch.argsort(safe_scores[peak_indexes], descending=True)]

    candidates: list[dict[str, Any]] = []
    for endpoint in ranked.tolist():
        candidate = _candidate_from_endpoint(
            endpoint, backtrack, searchable, times, tokens, token_words, words
        )
        if candidate is None:
            continue
        if any(abs(candidate["start"] - existing["start"]) < 2.0 for existing in candidates):
            continue
        candidate["text"] = text
        candidates.append(candidate)
        if len(candidates) >= limit:
            break
    return sorted(candidates, key=lambda candidate: candidate["start"])


def _candidate_sequence_end(candidate: dict[str, Any]) -> float:
    """Return the visual end used for ordering, without a CTC tail."""
    words = candidate.get("words") or []
    if not words:
        return float(candidate["end"])
    natural_end = float(words[-1]["start"]) + estimate_final_word_duration(words)
    return max(float(candidate["start"]) + 0.08, min(float(candidate["end"]), natural_end))


def _context_groups(lines: list[dict[str, Any]], size: int = 3) -> list[list[int]]:
    """Build short, non-overlapping contexts inside each occurrence."""
    sections: list[list[int]] = []
    for index, line in enumerate(lines):
        identity = (line.get("section_index"), line.get("section_repeat"))
        if not sections:
            sections.append([index])
            continue
        previous = lines[sections[-1][0]]
        previous_identity = (previous.get("section_index"), previous.get("section_repeat"))
        if identity == previous_identity:
            sections[-1].append(index)
        else:
            sections.append([index])

    groups: list[list[int]] = []
    for section in sections:
        for start in range(0, len(section), size):
            group = section[start : start + size]
            if len(group) == 1 and start:
                group = section[start - 1 : start + 1]
            if len(group) >= 2 and group not in groups:
                groups.append(group)
    return groups


def _split_context_candidates(
    texts: list[str],
    candidates: list[dict[str, Any]],
) -> list[list[dict[str, Any]]]:
    """Turn a strongly matched multi-line phrase into per-line candidates."""
    word_counts = [len(_display_words(text)) for text in texts]
    if not word_counts or any(not count for count in word_counts):
        return [[] for _ in texts]
    total_words = sum(word_counts)
    split: list[list[dict[str, Any]]] = [[] for _ in texts]
    for candidate in candidates:
        words = candidate.get("words") or []
        if len(words) != total_words:
            continue
        duration = max(0.01, float(candidate["end"]) - float(candidate["start"]))
        largest_gap = max(
            (
                float(following["start"]) - float(previous["end"])
                for previous, following in zip(words, words[1:])
            ),
            default=0.0,
        )
        # Long section candidates can otherwise stitch the first half of one
        # chorus to the second half of a later occurrence through blank CTC
        # frames. Short repeated outros intentionally allow wider pauses.
        if len(texts) >= 4 and (total_words / duration < 0.45 or largest_gap > 6.0):
            continue
        offset = 0
        block_score = float(candidate.get("score") or 0)
        for line_index, (text, count) in enumerate(zip(texts, word_counts, strict=True)):
            line_words = [dict(word) for word in words[offset : offset + count]]
            offset += count
            local_score = mean(float(word.get("score") or block_score) for word in line_words)
            # The local phonemes remain the main proof. Context contributes a
            # small bonus because neighbouring lines disambiguate choruses.
            context_bonus = 0.04 if len(texts) <= 3 else min(0.10, 0.04 + (len(texts) - 3) * 0.01)
            score = min(1.0, local_score * 0.65 + block_score * 0.35 + context_bonus)
            split[line_index].append({
                "text": text,
                "start": float(line_words[0]["start"]),
                "end": float(line_words[-1]["end"]),
                "score": score,
                "words": line_words,
                "context_score": round(block_score, 3),
                "context_span": len(texts),
            })
    return split


def select_monotonic_candidates(
    candidates_by_line: list[list[dict[str, Any]]],
    coarse_lines: list[dict[str, Any]] | None = None,
    *,
    beam_size: int = 250,
) -> list[dict[str, Any] | None]:
    """Choose a song-wide sequence while allowing genuinely absent lines."""
    beam: list[tuple[float, float, list[dict[str, Any] | None]]] = [(0.0, -1.0, [])]
    coarse_lines = coarse_lines or []
    for line_index, candidates in enumerate(candidates_by_line):
        expanded: list[tuple[float, float, list[dict[str, Any] | None]]] = []
        for total, previous_end, choices in beam:
            expanded.append((total - 0.03, previous_end, choices + [None]))
            for candidate in candidates:
                if float(candidate["start"]) < previous_end + 0.005:
                    continue
                score = float(candidate.get("score") or 0) - 0.32
                if line_index < len(coarse_lines):
                    coarse_start = float(coarse_lines[line_index].get("start") or 0)
                    # ASR is a hint only. A remix or live version can diverge by
                    # tens of seconds, so it must never outweigh acoustic proof.
                    score -= min(0.08, abs(float(candidate["start"]) - coarse_start) / 300)
                expanded.append((total + score, _candidate_sequence_end(candidate), choices + [candidate]))

        expanded.sort(key=lambda state: state[0], reverse=True)
        deduplicated: dict[tuple[int, int], tuple[float, float, list[dict[str, Any] | None]]] = {}
        for state in expanded:
            key = (round(state[1] * 2), sum(choice is None for choice in state[2]))
            if key not in deduplicated:
                deduplicated[key] = state
            if len(deduplicated) >= beam_size:
                break
        beam = list(deduplicated.values())
    return max(beam, key=lambda state: state[0])[2] if beam else [None] * len(candidates_by_line)


def _candidate_is_safe_for_local_rescue(candidate: dict[str, Any]) -> bool:
    score = float(candidate.get("score") or 0)
    if candidate.get("source") == "repeated-line-asr":
        return score >= 0.40 and float(candidate.get("transcription_hint") or 0) >= 0.84
    if candidate.get("agreement") is not None:
        return score >= 0.30
    return (
        score >= 0.38
        and float(candidate.get("acoustic_score") or 0) >= 0.34
        and float(candidate.get("transcription_hint") or 0) >= 0.42
    )


def rescue_candidates_between_anchors(
    selected: list[dict[str, Any] | None],
    candidates_by_line: list[list[dict[str, Any]]],
    lines: list[dict[str, Any]],
    *,
    beam_size: int = 180,
) -> tuple[list[dict[str, Any] | None], list[int]]:
    """Resolve skipped lines locally without moving the global anchors.

    The first pass finds the song-wide sequence. This second pass resolves a
    complete gap inside the time window established by its surrounding global
    anchors. Section occurrences remain separate ordered lines, but adjacent
    missing sections are solved together so a rescue can never push the next
    section backwards. It is deliberately conservative: two-view acoustic
    agreement, or acoustic plus ASR agreement, remains mandatory.
    """
    rescued = list(selected)
    rescued_indexes: list[int] = []
    index = 0
    while index < len(rescued):
        if rescued[index] is not None:
            index += 1
            continue
        run_start = index
        while index < len(rescued) and rescued[index] is None:
            index += 1
        run_end = index

        left_end = -1.0
        for previous in range(run_start - 1, -1, -1):
            if rescued[previous] is not None:
                left_end = _candidate_sequence_end(rescued[previous])
                break
        right_start = float("inf")
        for following in range(run_end, len(rescued)):
            if rescued[following] is not None:
                right_start = float(rescued[following]["start"])
                break

        beam: list[tuple[int, float, float, list[dict[str, Any] | None]]] = [
            (0, 0.0, left_end, [])
        ]
        for line_index in range(run_start, run_end):
            expanded: list[tuple[int, float, float, list[dict[str, Any] | None]]] = []
            coarse_start = float(lines[line_index].get("start") or 0)
            for match_count, utility, previous_end, choices in beam:
                expanded.append((match_count, utility, previous_end, choices + [None]))
                skipped_since_anchor = 0
                for choice in reversed(choices):
                    if choice is not None:
                        break
                    skipped_since_anchor += 1
                for candidate in candidates_by_line[line_index]:
                    start = float(candidate["start"])
                    end = _candidate_sequence_end(candidate)
                    reserved_before = skipped_since_anchor * 0.18
                    boundary_tolerance = 0.14 if candidate.get("source") == "repeated-line-asr" else 0.0
                    if start < previous_end + 0.02 + reserved_before - boundary_tolerance:
                        continue
                    selected_candidate = candidate
                    if end > right_start - 0.02:
                        overlap = end - right_start
                        words = candidate.get("words") or []
                        if (
                            candidate.get("source") != "repeated-line-asr"
                            or overlap > 0.35
                            or not words
                            or float(words[-1]["start"]) >= right_start - 0.08
                        ):
                            continue
                        selected_candidate = dict(candidate)
                        selected_words = [dict(word) for word in words]
                        selected_words[-1]["end"] = round(right_start - 0.03, 3)
                        selected_candidate["words"] = selected_words
                        selected_candidate["end"] = selected_words[-1]["end"]
                        end = _candidate_sequence_end(selected_candidate)
                    if not _candidate_is_safe_for_local_rescue(candidate):
                        continue
                    proximity_penalty = min(0.16, abs(start - coarse_start) / 90)
                    agreement_bonus = 0.08 if candidate.get("agreement") is not None else 0.0
                    candidate_utility = float(candidate.get("score") or 0) + agreement_bonus - proximity_penalty
                    expanded.append((
                        match_count + 1,
                        utility + candidate_utility,
                        end,
                        choices + [selected_candidate],
                    ))

            expanded.sort(key=lambda state: (state[0], state[1]), reverse=True)
            deduplicated: dict[tuple[int, int], tuple[int, float, float, list[dict[str, Any] | None]]] = {}
            for state in expanded:
                key = (round(state[2] * 4), state[0])
                if key not in deduplicated:
                    deduplicated[key] = state
                if len(deduplicated) >= beam_size:
                    break
            beam = list(deduplicated.values())

        if not beam:
            continue
        viable = []
        for state in beam:
            match_count, _, previous_end, choices = state
            if not match_count:
                viable.append(state)
                continue
            trailing_skips = 0
            for choice in reversed(choices):
                if choice is not None:
                    break
                trailing_skips += 1
            if right_start == float("inf") or (
                right_start - previous_end >= 0.02 + trailing_skips * 0.18
            ):
                viable.append(state)
        best = max(viable, key=lambda state: (state[0], state[1]))
        for line_index, candidate in zip(range(run_start, run_end), best[3], strict=True):
            if candidate is not None:
                rescued[line_index] = candidate
                rescued_indexes.append(line_index)
    return rescued, rescued_indexes


def add_short_repetition_transcription_candidates(
    candidates_by_line: list[list[dict[str, Any]]],
    lines: list[dict[str, Any]],
    transcription: list[dict[str, Any]],
) -> list[int]:
    """Add exact ASR onsets only for short repeated lines in one section.

    Very short outros are intrinsically ambiguous to a song-wide CTC search.
    Exact consecutive ASR words are safe enough to propose reviewable timings,
    but never receive two-track acoustic agreement or a reliable status.
    """
    heard_words = [
        {
            "text": str(word.get("text") or word.get("word") or ""),
            "start": float(word.get("start") or segment.get("start") or 0),
            "end": float(word.get("end") or segment.get("end") or 0),
            "score": float(word.get("score") or 0),
        }
        for segment in transcription
        for word in (segment.get("words") or [])
    ]
    sections: dict[tuple[Any, Any], list[int]] = {}
    for index, line in enumerate(lines):
        identity = (line.get("section_index"), line.get("section_repeat"))
        sections.setdefault(identity, []).append(index)

    supplemented: list[int] = []
    for indexes in sections.values():
        if len(indexes) < 2:
            continue
        normalized_lines = [_normalize_text(str(lines[index].get("text") or "")) for index in indexes]
        if not normalized_lines[0] or len(set(normalized_lines)) != 1:
            continue
        expected_words = normalized_lines[0].split()
        if len(expected_words) > 3:
            continue

        matches: list[dict[str, Any]] = []
        for start_index in range(0, len(heard_words) - len(expected_words) + 1):
            heard = heard_words[start_index : start_index + len(expected_words)]
            if [_normalize_text(word["text"]) for word in heard] != expected_words:
                continue
            words = []
            for word_index, (expected, source) in enumerate(zip(expected_words, heard, strict=True)):
                start = float(source["start"])
                if word_index + 1 < len(heard):
                    end = min(float(source["end"]), float(heard[word_index + 1]["start"]) - 0.02)
                else:
                    provisional = [*words, {"text": expected, "start": start, "end": float(source["end"])}]
                    end = min(float(source["end"]), start + estimate_final_word_duration(provisional))
                words.append({
                    "text": _display_words(str(lines[indexes[0]].get("text") or ""))[word_index],
                    "start": round(start, 3),
                    "end": round(max(start + 0.08, end), 3),
                })
            confidence = mean(float(word["score"]) for word in heard)
            candidate = {
                "text": str(lines[indexes[0]].get("text") or ""),
                "start": words[0]["start"],
                "end": words[-1]["end"],
                "score": round(0.38 + min(0.12, confidence * 0.16), 3),
                "words": words,
                "agreement": None,
                "acoustic_score": 0.0,
                "transcription_hint": 1.0,
                "source": "short-repeat-asr",
            }
            if not any(abs(candidate["start"] - existing["start"]) < 0.4 for existing in matches):
                matches.append(candidate)
        if len(matches) < len(indexes):
            continue
        for index in indexes:
            candidates_by_line[index] = sorted(
                [*candidates_by_line[index], *(dict(candidate) for candidate in matches)],
                key=lambda candidate: float(candidate["start"]),
            )
            supplemented.append(index)
    return supplemented


def add_repeated_line_transcription_candidates(
    candidates_by_line: list[list[dict[str, Any]]],
    lines: list[dict[str, Any]],
    transcription: list[dict[str, Any]],
    target_indexes: list[int],
) -> list[int]:
    """Propose strict fuzzy ASR timings for unresolved repeated lyric lines."""
    normalized_counts: dict[str, int] = {}
    for line in lines:
        normalized = _normalize_text(str(line.get("text") or ""))
        normalized_counts[normalized] = normalized_counts.get(normalized, 0) + 1
    heard_words = [
        {
            "text": str(word.get("text") or word.get("word") or ""),
            "start": float(word.get("start") or segment.get("start") or 0),
            "end": float(word.get("end") or segment.get("end") or 0),
            "score": float(word.get("score") or 0),
        }
        for segment in transcription
        for word in (segment.get("words") or [])
    ]
    supplemented: list[int] = []

    def map_expected_to_heard(
        expected_display: list[str],
        expected_normalized: list[str],
        heard: list[dict[str, Any]],
    ) -> list[dict[str, Any]] | None:
        heard_normalized = [_normalize_text(word["text"]) for word in heard]
        matcher = SequenceMatcher(None, expected_normalized, heard_normalized, autojunk=False)
        mapped: list[dict[str, Any] | None] = [None] * len(expected_display)
        for opcode, expected_start, expected_end, heard_start, heard_end in matcher.get_opcodes():
            if opcode == "equal":
                for expected_index, heard_index in zip(
                    range(expected_start, expected_end),
                    range(heard_start, heard_end),
                    strict=True,
                ):
                    mapped[expected_index] = dict(heard[heard_index])
                continue
            if opcode == "insert":
                continue
            if opcode == "delete" or heard_start == heard_end:
                return None
            span_start = float(heard[heard_start]["start"])
            span_end = float(heard[heard_end - 1]["end"])
            if span_end <= span_start:
                return None
            weights = [max(1, len(expected_display[index])) for index in range(expected_start, expected_end)]
            cursor = span_start
            confidence = mean(float(word["score"]) for word in heard[heard_start:heard_end])
            for expected_index, weight in zip(range(expected_start, expected_end), weights, strict=True):
                duration = (span_end - span_start) * weight / sum(weights)
                mapped[expected_index] = {
                    "text": expected_display[expected_index],
                    "start": cursor,
                    "end": cursor + duration,
                    "score": confidence,
                }
                cursor += duration
        if any(word is None for word in mapped):
            return None
        return [word for word in mapped if word is not None]

    for index in target_indexes:
        text = str(lines[index].get("text") or "")
        normalized = _normalize_text(text)
        expected_display = _display_words(text)
        expected_words = normalized.split()
        if normalized_counts.get(normalized, 0) < 2 or not (2 <= len(expected_words) <= 6):
            continue
        matches: list[dict[str, Any]] = []
        window_sizes = sorted({
            size for size in (len(expected_words) - 1, len(expected_words), len(expected_words) + 1)
            if 2 <= size <= 7
        })
        for window_size in window_sizes:
            for start_index in range(0, len(heard_words) - window_size + 1):
                heard = heard_words[start_index : start_index + window_size]
                heard_normalized = [_normalize_text(word["text"]) for word in heard]
                if (
                    len(heard_normalized) < 2
                    or len(expected_words) < 2
                    or heard_normalized[:2] != expected_words[:2]
                ):
                    continue
                similarity = SequenceMatcher(
                    None,
                    normalized,
                    " ".join(heard_normalized),
                    autojunk=False,
                ).ratio()
                if similarity < 0.84:
                    continue
                timed_sources = map_expected_to_heard(expected_display, expected_words, heard)
                if timed_sources is None:
                    continue
                words = []
                for word_index, (display, source) in enumerate(zip(expected_display, timed_sources, strict=True)):
                    start = float(source["start"])
                    if word_index + 1 < len(timed_sources):
                        end = min(float(source["end"]), float(timed_sources[word_index + 1]["start"]) - 0.02)
                    else:
                        provisional = [*words, {"text": display, "start": start, "end": float(source["end"])}]
                        end = min(float(source["end"]), start + estimate_final_word_duration(provisional))
                    words.append({
                        "text": display,
                        "start": round(start, 3),
                        "end": round(max(start + 0.08, end), 3),
                    })
                confidence = mean(float(word["score"]) for word in heard)
                candidate = {
                    "text": text,
                    "start": words[0]["start"],
                    "end": words[-1]["end"],
                    "score": round(0.40 + min(0.10, confidence * 0.12), 3),
                    "words": words,
                    "agreement": None,
                    "acoustic_score": 0.0,
                    "transcription_hint": round(similarity, 3),
                    "source": "repeated-line-asr",
                }
                if not any(abs(candidate["start"] - existing["start"]) < 0.4 for existing in matches):
                    matches.append(candidate)
        if matches:
            candidates_by_line[index] = sorted(
                [*candidates_by_line[index], *matches],
                key=lambda candidate: float(candidate["start"]),
            )
            supplemented.append(index)
    return supplemented


def _emission_cache_path(audio_path: Path, language: str) -> Path:
    safe_language = re.sub(r"[^a-z0-9_-]+", "-", language.casefold()) or "unknown"
    return audio_path.with_name(f".{audio_path.name}.{safe_language}.ctc-cache.pt")


def _cached_emissions(audio_path: Path, language: str) -> dict[str, Any] | None:
    import torch

    cache_path = _emission_cache_path(audio_path, language)
    if not cache_path.exists():
        return None
    try:
        cached = torch.load(cache_path, map_location="cpu", weights_only=True)
    except (OSError, RuntimeError, TypeError, ValueError):
        return None
    signature = cached.get("signature") if isinstance(cached, dict) else None
    stat = audio_path.stat()
    if signature != [stat.st_size, stat.st_mtime_ns]:
        return None
    if not cached.get("dictionary") or cached.get("emissions") is None or cached.get("times") is None:
        return None
    return cached


def _save_emission_cache(
    audio_path: Path,
    language: str,
    emissions: Any,
    times: Any,
    dictionary: dict[str, int],
) -> None:
    import torch

    stat = audio_path.stat()
    cache_path = _emission_cache_path(audio_path, language)
    temporary = cache_path.with_suffix(cache_path.suffix + ".tmp")
    torch.save({
        "signature": [stat.st_size, stat.st_mtime_ns],
        "emissions": emissions,
        "times": times,
        "dictionary": dictionary,
    }, temporary)
    os.replace(temporary, cache_path)


def add_transcription_hints(
    candidates_by_line: list[list[dict[str, Any]]],
    lines: list[dict[str, Any]],
    transcription: list[dict[str, Any]],
) -> None:
    """Use ASR words as weak timing evidence, never as displayed lyrics."""
    heard_words = [
        {
            "text": str(word.get("text") or word.get("word") or ""),
            "start": float(word.get("start") or segment.get("start") or 0),
            "end": float(word.get("end") or segment.get("end") or 0),
        }
        for segment in transcription
        for word in (segment.get("words") or [])
    ]
    for line, candidates in zip(lines, candidates_by_line, strict=True):
        expected = _normalize_text(str(line.get("text") or ""))
        for candidate in candidates:
            start = float(candidate["start"]) - 0.8
            end = float(candidate["end"]) + 0.8
            heard = _normalize_text(" ".join(
                word["text"] for word in heard_words
                if word["end"] >= start and word["start"] <= end
            ))
            similarity = SequenceMatcher(None, expected, heard, autojunk=False).ratio() if heard else 0.0
            acoustic = float(candidate.get("score") or 0)
            candidate["acoustic_score"] = round(acoustic, 3)
            candidate["transcription_hint"] = round(similarity, 3)
            candidate["score"] = round(acoustic * 0.72 + similarity * 0.28, 3)


def _merge_audio_candidates(
    primary: list[dict[str, Any]], secondary: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    used_secondary: set[int] = set()
    for candidate in primary:
        matches = [
            (index, other)
            for index, other in enumerate(secondary)
            if index not in used_secondary and abs(float(candidate["start"]) - float(other["start"])) <= 0.6
        ]
        if matches:
            index, other = min(matches, key=lambda item: abs(float(candidate["start"]) - float(item[1]["start"])))
            used_secondary.add(index)
            chosen = candidate if candidate["score"] >= other["score"] else other
            combined = dict(chosen)
            combined["score"] = min(1.0, mean([float(candidate["score"]), float(other["score"])]) + 0.12)
            combined["agreement"] = round(abs(float(candidate["start"]) - float(other["start"])), 3)
            merged.append(combined)
        else:
            single = dict(candidate)
            single["score"] = float(single["score"]) * 0.82
            single["agreement"] = None
            merged.append(single)
    for index, candidate in enumerate(secondary):
        if index not in used_secondary:
            single = dict(candidate)
            single["score"] = float(single["score"]) * 0.82
            single["agreement"] = None
            merged.append(single)
    return sorted(merged, key=lambda candidate: candidate["start"])


def _place_unresolved_runs(
    aligned: list[dict[str, Any]],
    selected: list[dict[str, Any] | None],
) -> None:
    """Give unresolved lines an editable, monotonic placeholder interval.

    The interval is never presented as reliable and contains no word timings.
    It only prevents stale catalogue/ASR hints from jumping backwards in time.
    """
    index = 0
    while index < len(selected):
        if selected[index] is not None:
            index += 1
            continue
        run_start = index
        while index < len(selected) and selected[index] is None:
            index += 1
        run_end = index
        left = float(aligned[run_start - 1].get("end") or 0) if run_start else 0.0
        if run_end < len(aligned) and selected[run_end] is not None:
            right = float(aligned[run_end].get("start") or left)
        else:
            right = max(
                left + (run_end - run_start) * 0.3,
                max(
                    float(aligned[item].get("end") or 0)
                    for item in range(run_start, run_end)
                ),
            )
        count = run_end - run_start
        available = max(0.0, right - left)
        if available <= 0:
            continue
        weights = [max(1, len(_display_words(str(aligned[item].get("text") or "")))) for item in range(run_start, run_end)]
        gap = min(0.03, available / max(2, count * 4 + 1))
        usable = max(0.0, available - gap * (count + 1))
        cursor = left + gap
        for item, weight in zip(range(run_start, run_end), weights, strict=True):
            duration = usable * weight / sum(weights)
            aligned[item]["start"] = round(cursor, 3)
            aligned[item]["end"] = round(min(right - gap, cursor + duration), 3)
            aligned[item]["words"] = []
            cursor = float(aligned[item]["end"]) + gap


def _tighten_aligned_word_boundaries(aligned: list[dict[str, Any]]) -> None:
    """Remove blank-frame tails without crossing a word or line onset."""
    for index, line in enumerate(aligned):
        if not line.get("words") or line.get("timing_status") == "unreliable":
            continue
        words = line["words"]
        for word_index, word in enumerate(words):
            if word_index + 1 == len(words):
                natural_end = float(word["start"]) + estimate_final_word_duration(words)
                following_start = next(
                    (
                        float(following["start"])
                        for following in aligned[index + 1 :]
                        if float(following.get("start") or 0) > float(word["start"]) + 0.08
                    ),
                    None,
                )
                if following_start is not None:
                    natural_end = min(natural_end, following_start - 0.03)
                word["end"] = round(max(float(word["start"]) + 0.08, natural_end), 3)
                continue
            boundary = float(words[word_index + 1]["start"]) - 0.02
            cap = float(word["start"]) + 2.5
            natural_end = min(cap, max(float(word["end"]), float(word["start"]) + 0.1))
            word["end"] = round(
                max(float(word["start"]) + 0.06, min(natural_end, boundary, cap)), 3
            )
        line_end = max(float(words[-1]["end"]), float(line["start"]) + 0.3)
        if index + 1 < len(aligned):
            next_start = float(aligned[index + 1].get("start") or line_end)
            if next_start > float(line["start"]):
                line_end = min(line_end, next_start - 0.01)
        line["end"] = round(max(float(line["start"]) + 0.08, line_end), 3)


def global_force_align_lyrics(
    lines: list[dict[str, Any]],
    audio_paths: list[Path],
    language: str,
    transcription: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if not lines or not audio_paths:
        return [], {"status": "unavailable"}

    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    import torch
    import whisperx

    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = None
    metadata = None
    all_candidates: list[list[list[dict[str, Any]]]] = []

    for audio_path in audio_paths:
        if not audio_path.exists():
            continue
        cached = _cached_emissions(audio_path, language)
        if cached:
            emissions, times = cached["emissions"], cached["times"]
            dictionary = cached["dictionary"]
        else:
            if model is None or metadata is None:
                model, metadata = whisperx.load_align_model(language_code=language, device=device)
            dictionary = metadata["dictionary"]
            audio = torch.from_numpy(whisperx.load_audio(str(audio_path)))
            emissions, times = _extract_emissions(model, metadata["type"], audio, device)
            _save_emission_cache(audio_path, language, emissions, times, dictionary)
            del audio
            model = None
            metadata = None
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        blank_id = next((value for key, value in dictionary.items() if key in {"[pad]", "<pad>", "-"}), 0)
        candidates_for_text: dict[str, list[dict[str, Any]]] = {}
        audio_candidates: list[list[dict[str, Any]]] = []
        for line in lines:
            text = str(line.get("text") or "")
            if text not in candidates_for_text:
                candidates_for_text[text] = line_candidates(
                    text, emissions, times, dictionary, blank_id, limit=24
                )
            audio_candidates.append(candidates_for_text[text])

        context_cache: dict[tuple[str, ...], list[list[dict[str, Any]]]] = {}
        for group in _context_groups(lines):
            texts = tuple(str(lines[index].get("text") or "") for index in group)
            if texts not in context_cache:
                combined = " ".join(texts)
                context_cache[texts] = _split_context_candidates(
                    list(texts),
                    line_candidates(
                        combined,
                        emissions,
                        times,
                        dictionary,
                        blank_id,
                        limit=16,
                    ),
                )
            for line_index, contextual in zip(group, context_cache[texts], strict=True):
                audio_candidates[line_index] = sorted(
                    [*audio_candidates[line_index], *contextual],
                    key=lambda candidate: float(candidate["start"]),
                )
        all_candidates.append(audio_candidates)

    if not all_candidates:
        return [], {"status": "unavailable"}
    candidates_by_line = all_candidates[0]
    for audio_candidates in all_candidates[1:]:
        candidates_by_line = [
            _merge_audio_candidates(primary, secondary)
            for primary, secondary in zip(candidates_by_line, audio_candidates, strict=True)
        ]
    if transcription:
        add_transcription_hints(candidates_by_line, lines, transcription)
        short_repeat_indexes = add_short_repetition_transcription_candidates(
            candidates_by_line,
            lines,
            transcription,
        )
    else:
        short_repeat_indexes = []
    selected = select_monotonic_candidates(candidates_by_line, lines)
    if transcription:
        unresolved_indexes = [index for index, candidate in enumerate(selected) if candidate is None]
        repeated_targets = set(unresolved_indexes)
        for missing_index in unresolved_indexes:
            section_index = lines[missing_index].get("section_index")
            if section_index is None:
                continue
            section_repeat = lines[missing_index].get("section_repeat")
            for neighbor_index in range(
                max(0, missing_index - 1),
                min(len(lines), missing_index + 2),
            ):
                neighbor = lines[neighbor_index]
                if (
                    neighbor.get("section_index") == section_index
                    and neighbor.get("section_repeat") == section_repeat
                ):
                    repeated_targets.add(neighbor_index)
        repeated_line_indexes = add_repeated_line_transcription_candidates(
            candidates_by_line,
            lines,
            transcription,
            sorted(repeated_targets),
        )
        if repeated_line_indexes:
            reconsidered = select_monotonic_candidates(candidates_by_line, lines)
            if sum(candidate is not None for candidate in reconsidered) >= sum(
                candidate is not None for candidate in selected
            ):
                selected = reconsidered
    else:
        repeated_line_indexes = []
    selected, rescued_indexes = rescue_candidates_between_anchors(
        selected,
        candidates_by_line,
        lines,
    )
    rescued_set = set(rescued_indexes)
    contextual_indexes: list[int] = []

    aligned: list[dict[str, Any]] = []
    skipped: list[int] = []
    for index, (source, candidate) in enumerate(zip(lines, selected, strict=True)):
        if candidate is None:
            skipped.append(index)
            fallback = dict(source)
            fallback["timing_status"] = "unreliable"
            fallback["timing_issues"] = ["Ligne non retrouvée dans l’audio"]
            aligned.append(fallback)
            continue
        word_score = round(float(candidate.get("score") or 0), 3)
        words = [dict(word, score=word_score) for word in candidate["words"]]
        reliable = candidate.get("agreement") is not None and word_score >= 0.35
        if reliable:
            timing_issues: list[str] = []
        elif candidate.get("source") == "short-repeat-asr":
            timing_issues = ["Courte répétition repérée exactement par Whisper, à écouter"]
        elif candidate.get("source") == "repeated-line-asr":
            timing_issues = ["Phrase répétée rapprochée de la prononciation entendue, à écouter"]
        elif candidate.get("agreement") is None:
            timing_issues = ["Une seule piste audio confirme ce passage"]
        else:
            timing_issues = ["Correspondance acoustique faible à confirmer"]
        aligned_line = {
            "text": str(source.get("text") or "").strip(),
            "start": round(float(candidate["start"]), 3),
            "end": round(float(candidate["end"]), 3),
            "words": words,
            "timing_status": "reliable" if reliable else "review",
            "timing_issues": timing_issues,
        }
        if candidate.get("context_span"):
            aligned_line["alignment_pass"] = "contextual-phrases"
            contextual_indexes.append(index)
        if candidate.get("source") == "short-repeat-asr":
            aligned_line["alignment_pass"] = "short-repeat-asr"
        if candidate.get("source") == "repeated-line-asr":
            aligned_line["alignment_pass"] = "repeated-line-asr"
        elif index in rescued_set:
            aligned_line["alignment_pass"] = "anchor-local"
        for key in (
            "section", "section_index", "section_occurrence",
            "section_repeat", "section_repeat_count",
        ):
            if key in source:
                aligned_line[key] = source[key]
        aligned.append(aligned_line)

    _place_unresolved_runs(aligned, selected)

    # CTC blank frames are useful for locating phoneme attacks but must not be
    # interpreted as sung-word duration. Extend each word only toward the next
    # onset, with a cap for actual instrumental gaps.
    _tighten_aligned_word_boundaries(aligned)
    scores = [float(candidate.get("score") or 0) for candidate in selected if candidate]
    return aligned, {
        "status": "aligned" if not skipped else "review",
        "engine": "global-ctc",
        "audio_views": len(all_candidates),
        "aligned_lines": len(lines) - len(skipped),
        "total_lines": len(lines),
        "skipped_lines": skipped,
        "rescued_lines": rescued_indexes,
        "contextual_lines": contextual_indexes,
        "short_repeat_lines": [
            index for index in short_repeat_indexes
            if selected[index] is not None and selected[index].get("source") == "short-repeat-asr"
        ],
        "repeated_line_asr_lines": [
            index for index in repeated_line_indexes
            if selected[index] is not None and selected[index].get("source") == "repeated-line-asr"
        ],
        "alignment_passes": [
            "global",
            *(["contextual-phrases"] if contextual_indexes else []),
            *(["short-repeat-asr"] if short_repeat_indexes else []),
            *(["repeated-line-asr"] if repeated_line_indexes else []),
            *(["anchor-local"] if rescued_indexes else []),
        ],
        "acoustic_score": round(mean(scores), 3) if scores else 0.0,
    }
