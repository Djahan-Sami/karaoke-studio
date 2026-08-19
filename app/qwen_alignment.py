from __future__ import annotations

import gc
import importlib.util
import os
import re
import subprocess
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable

from .ai_settings import SETTINGS_DIR


QWEN_MODEL_ID = "Qwen/Qwen3-ForcedAligner-0.6B"
QWEN_MODEL_DIR = SETTINGS_DIR.parent / "models" / "qwen3-forced-aligner-0.6b"
MAX_CHUNK_SECONDS = 165.0
CHUNK_PADDING_SECONDS = 10.0

LANGUAGE_NAMES = {
    "fr": "French",
    "en": "English",
    "es": "Spanish",
    "de": "German",
    "it": "Italian",
    "pt": "Portuguese",
    "nl": "Dutch",
    "ru": "Russian",
    "ja": "Japanese",
    "ko": "Korean",
    "zh": "Chinese",
}


class QwenAlignmentError(RuntimeError):
    pass


def runtime_available() -> bool:
    return bool(importlib.util.find_spec("qwen_asr") and importlib.util.find_spec("torch"))


def model_cached() -> bool:
    return (QWEN_MODEL_DIR / "config.json").exists() and (
        QWEN_MODEL_DIR / "model.safetensors"
    ).exists()


def public_status() -> dict[str, Any]:
    return {
        "runtime_available": runtime_available(),
        "model_cached": model_cached(),
        "model_id": QWEN_MODEL_ID,
        "download_size_gb": 1.9,
    }


def _display_words(text: str) -> list[str]:
    return [
        word
        for word in re.findall(r"[^\s]+", str(text).strip())
        if any(character.isalnum() for character in word)
    ]


def _safe_time(line: dict[str, Any], key: str, fallback: float) -> float:
    try:
        return max(0.0, float(line.get(key) or fallback))
    except (TypeError, ValueError):
        return max(0.0, fallback)


def chunk_plan(
    lines: list[dict[str, Any]],
    duration: float,
    *,
    max_seconds: float = MAX_CHUNK_SECONDS,
    padding: float = CHUNK_PADDING_SECONDS,
) -> list[dict[str, Any]]:
    """Split trusted lyrics using existing coarse timings as search windows.

    Qwen's forced aligner accepts a bounded audio window.  The existing timings
    are used only to choose a generous crop; Qwen and the local CTC engine still
    decide the final word positions.
    """
    if not lines:
        return []
    duration = max(duration, max(_safe_time(line, "end", 0.0) for line in lines))
    groups: list[dict[str, Any]] = []
    index = 0
    while index < len(lines):
        first = index
        first_start = _safe_time(lines[first], "start", 0.0)
        crop_start = max(0.0, first_start - padding)
        last = first
        last_end = max(first_start + 0.2, _safe_time(lines[last], "end", first_start + 0.2))
        crop_end = min(duration, last_end + padding) if duration else last_end + padding

        while last + 1 < len(lines):
            next_start = _safe_time(lines[last + 1], "start", last_end)
            next_end = max(next_start + 0.2, _safe_time(lines[last + 1], "end", next_start + 0.2))
            proposed_end = min(duration, next_end + padding) if duration else next_end + padding
            if proposed_end - crop_start > max_seconds:
                break
            last += 1
            last_end = next_end
            crop_end = proposed_end

        crop_end = max(crop_start + 1.0, min(crop_start + max_seconds, crop_end))
        text = "\n".join(
            str(line.get("text") or "").strip() for line in lines[first : last + 1]
            if str(line.get("text") or "").strip()
        )
        if text:
            groups.append({
                "first_line": first,
                "last_line": last,
                "start": round(crop_start, 3),
                "end": round(crop_end, 3),
                "text": text,
            })
        index = last + 1
    return groups


def _download_model() -> Path:
    if model_cached():
        return QWEN_MODEL_DIR
    if not runtime_available():
        raise QwenAlignmentError("Le composant local Qwen n’est pas installé.")
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    from huggingface_hub import snapshot_download

    QWEN_MODEL_DIR.mkdir(parents=True, exist_ok=True)
    snapshot_download(
        repo_id=QWEN_MODEL_ID,
        local_dir=QWEN_MODEL_DIR,
        allow_patterns=[
            "*.json",
            "*.txt",
            "*.safetensors",
            ".gitattributes",
        ],
    )
    if not model_cached():
        raise QwenAlignmentError("Le modèle Qwen n’a pas été téléchargé complètement.")
    return QWEN_MODEL_DIR


def _load_model() -> Any:
    model_path = _download_model()
    import torch
    from qwen_asr import Qwen3ForcedAligner

    # This laptop has enough RAM but no discrete GPU. Float32 is slower than
    # bfloat16, yet avoids unsupported CPU kernels and protects correctness.
    return Qwen3ForcedAligner.from_pretrained(
        str(model_path),
        dtype=torch.float32,
        device_map="cpu",
        low_cpu_mem_usage=True,
    )


def _render_chunk(source: Path, destination: Path, start: float, end: float) -> None:
    length = max(0.2, end - start)
    command = [
        "ffmpeg", "-y", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{length:.3f}",
        "-i", str(source), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
        str(destination),
    ]
    try:
        subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise QwenAlignmentError("Un extrait vocal n’a pas pu être préparé pour Qwen.") from exc


def _normalized(text: str) -> str:
    return "".join(character.casefold() for character in str(text) if character.isalnum())


def _items_to_segment(
    items: list[Any],
    expected_text: str,
    offset: float,
    crop_duration: float,
) -> dict[str, Any] | None:
    expected_words = _display_words(expected_text)
    if not items or not expected_words:
        return None
    returned_words = [str(getattr(item, "text", "") or "").strip() for item in items]
    returned_words = [word for word in returned_words if word]
    if len(returned_words) < max(1, round(len(expected_words) * 0.75)):
        return None

    normalized_expected = _normalized(" ".join(expected_words))
    normalized_returned = _normalized(" ".join(returned_words))
    if SequenceMatcher(
        None, normalized_expected, normalized_returned, autojunk=False
    ).ratio() < 0.88:
        return None

    words: list[dict[str, Any]] = []
    previous_start = offset
    for item in items:
        text = str(getattr(item, "text", "") or "").strip()
        if not text:
            continue
        local_start = max(0.0, float(getattr(item, "start_time", 0.0) or 0.0))
        local_end = max(local_start, float(getattr(item, "end_time", local_start) or local_start))
        start = min(offset + crop_duration, max(previous_start, offset + local_start))
        end = min(offset + crop_duration, max(start + 0.08, offset + local_end))
        words.append({
            "text": text,
            "start": round(start, 3),
            "end": round(end, 3),
            "score": 0.78,
        })
        previous_start = start
    if not words:
        return None
    return {
        "text": " ".join(word["text"] for word in words),
        "start": words[0]["start"],
        "end": words[-1]["end"],
        "words": words,
    }


def align_trusted_lyrics(
    vocals: Path,
    lines: list[dict[str, Any]],
    language: str,
    duration: float,
    *,
    progress: Callable[[str], None] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if not vocals.exists() or not lines:
        return [], {"status": "unavailable", "reason": "missing_audio_or_lyrics"}
    qwen_language = LANGUAGE_NAMES.get(str(language or "fr").casefold())
    if not qwen_language:
        return [], {"status": "unavailable", "reason": "unsupported_language"}
    if not runtime_available():
        return [], {"status": "unavailable", "reason": "runtime_missing"}

    groups = chunk_plan(lines, duration)
    if not groups:
        return [], {"status": "unavailable", "reason": "no_valid_chunks"}
    if progress:
        progress(
            "Téléchargement du modèle local Qwen (1,9 Go, uniquement la première fois)"
            if not model_cached()
            else "Chargement de l’alignement local Qwen"
        )
    model = _load_model()
    segments: list[dict[str, Any]] = []
    failed_chunks = 0
    temporary_files: list[Path] = []
    try:
        for group_index, group in enumerate(groups, start=1):
            if progress:
                progress(f"Alignement local Qwen — partie {group_index}/{len(groups)}")
            temporary = vocals.with_name(f"_qwen-align-{group_index}.wav")
            temporary_files.append(temporary)
            _render_chunk(vocals, temporary, float(group["start"]), float(group["end"]))
            try:
                result = model.align(
                    audio=str(temporary),
                    text=str(group["text"]),
                    language=qwen_language,
                )[0]
                segment = _items_to_segment(
                    list(result.items),
                    str(group["text"]),
                    float(group["start"]),
                    float(group["end"]) - float(group["start"]),
                )
            except Exception:
                segment = None
            if segment:
                segments.append(segment)
            else:
                failed_chunks += 1
    finally:
        for temporary in temporary_files:
            temporary.unlink(missing_ok=True)
        del model
        gc.collect()
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except (ImportError, RuntimeError):
            pass

    return segments, {
        "status": "aligned" if segments else "unavailable",
        "engine": "qwen3-forced-aligner-0.6b",
        "chunks": len(groups),
        "aligned_chunks": len(segments),
        "failed_chunks": failed_chunks,
        "word_count": sum(len(segment.get("words") or []) for segment in segments),
    }
