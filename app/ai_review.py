from __future__ import annotations

import json
import re
import subprocess
import unicodedata
import urllib.error
import urllib.request
import uuid
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from .ai_settings import (
    ensure_budget,
    get_secret,
    load_settings,
    record_usage,
)
from .alignment_quality import analyze_alignment_quality
from .store import project_dir, read_project, write_project
from .subtitles import write_subtitles
from .timing import tighten_final_word_timings


OPENAI_BASE_URL = "https://api.openai.com/v1"
ANTHROPIC_BASE_URL = "https://api.anthropic.com/v1"
TRANSCRIPTION_COST_PER_MINUTE = {
    "gpt-4o-mini-transcribe": 0.003,
    "gpt-4o-transcribe": 0.006,
    "whisper-1": 0.006,
}


class AiReviewError(RuntimeError):
    pass


def _normalized_words(text: str) -> list[str]:
    decomposed = unicodedata.normalize("NFKD", str(text).casefold())
    plain = "".join(character for character in decomposed if not unicodedata.combining(character))
    return re.findall(r"[a-z0-9]+", plain)


def _best_line_similarity(expected: list[str], heard: list[str]) -> float:
    if not expected or not heard:
        return 0.0
    expected_text = " ".join(expected)
    minimum = max(1, len(expected) - 2)
    maximum = min(len(heard), len(expected) + 3)
    best = 0.0
    for size in range(minimum, maximum + 1):
        for start in range(0, len(heard) - size + 1):
            candidate = " ".join(heard[start : start + size])
            best = max(best, SequenceMatcher(None, expected_text, candidate, autojunk=False).ratio())
            if best >= 0.999:
                return 1.0
    return round(best, 4)


def audit_transcript(lines: list[dict[str, Any]], transcript: str) -> dict[str, Any]:
    heard = _normalized_words(transcript)
    expected_all = [
        word
        for line in lines
        for word in _normalized_words(str(line.get("text") or ""))
    ]
    global_similarity = SequenceMatcher(None, expected_all, heard, autojunk=False).ratio() if expected_all else 0.0
    reports: list[dict[str, Any]] = []
    for index, line in enumerate(lines):
        expected = _normalized_words(str(line.get("text") or ""))
        similarity = _best_line_similarity(expected, heard)
        threshold = 0.99 if len(expected) <= 2 else 0.8
        if similarity >= threshold:
            status = "confirmed"
        elif similarity >= 0.55:
            status = "review"
        else:
            status = "missing"
        reports.append({
            "index": index,
            "line_number": index + 1,
            "text": str(line.get("text") or ""),
            "similarity": round(similarity, 3),
            "status": status,
        })
    confirmed = sum(item["status"] == "confirmed" for item in reports)
    uncertain = [item for item in reports if item["status"] != "confirmed"]
    return {
        "global_similarity": round(global_similarity, 3),
        "confirmed_lines": confirmed,
        "review_lines": sum(item["status"] == "review" for item in reports),
        "missing_lines": sum(item["status"] == "missing" for item in reports),
        "line_count": len(reports),
        "issues": uncertain,
    }


def timed_transcription_to_lines(response: dict[str, Any]) -> list[dict[str, Any]]:
    words = [
        {
            "text": str(item.get("word") or item.get("text") or "").strip(),
            "start": round(float(item.get("start") or 0), 3),
            "end": round(float(item.get("end") or item.get("start") or 0), 3),
            "score": 0.72,
        }
        for item in (response.get("words") or [])
        if str(item.get("word") or item.get("text") or "").strip()
    ]
    segments = response.get("segments") or []
    if not segments and words:
        return [{
            "text": " ".join(word["text"] for word in words),
            "start": words[0]["start"],
            "end": words[-1]["end"],
            "words": words,
        }]
    result: list[dict[str, Any]] = []
    for segment in segments:
        start = float(segment.get("start") or 0)
        end = float(segment.get("end") or start)
        segment_words = [
            word for word in words
            if float(word["start"]) < end + 0.08 and float(word["end"]) > start - 0.08
        ]
        text = str(segment.get("text") or "").strip()
        if not text and segment_words:
            text = " ".join(word["text"] for word in segment_words)
        if text:
            result.append({
                "text": text,
                "start": round(start, 3),
                "end": round(max(end, start + 0.08), 3),
                "words": segment_words,
            })
    return result


def _multipart(fields: list[tuple[str, str]], file_path: Path) -> tuple[bytes, str]:
    boundary = f"karaoke-{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for name, value in fields:
        chunks.extend([
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
            str(value).encode("utf-8"),
            b"\r\n",
        ])
    chunks.extend([
        f"--{boundary}\r\n".encode(),
        f'Content-Disposition: form-data; name="file"; filename="{file_path.name}"\r\n'.encode(),
        b"Content-Type: audio/mpeg\r\n\r\n",
        file_path.read_bytes(),
        b"\r\n",
        f"--{boundary}--\r\n".encode(),
    ])
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _http_json(
    url: str,
    *,
    method: str = "POST",
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    timeout: int = 240,
) -> dict[str, Any]:
    request = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(detail)
            detail = str((parsed.get("error") or {}).get("message") or parsed.get("message") or detail)
        except json.JSONDecodeError:
            pass
        if exc.code == 401:
            raise AiReviewError("La clé API a été refusée par le fournisseur.") from None
        if exc.code == 429:
            raise AiReviewError("Le fournisseur IA a atteint sa limite temporaire ou son crédit disponible.") from None
        raise AiReviewError(f"Le fournisseur IA a répondu avec l’erreur {exc.code} : {detail[:300]}") from None
    except (urllib.error.URLError, TimeoutError) as exc:
        raise AiReviewError(f"Le fournisseur IA est momentanément inaccessible ({type(exc).__name__}).") from None
    try:
        result = json.loads(payload)
    except json.JSONDecodeError:
        raise AiReviewError("Le fournisseur IA a renvoyé une réponse illisible.") from None
    if not isinstance(result, dict):
        raise AiReviewError("Le fournisseur IA a renvoyé un format inattendu.")
    return result


def _transcription_endpoint(settings: dict[str, Any]) -> tuple[str, str, str]:
    provider = settings["speech_provider"]
    if provider == "openai":
        return OPENAI_BASE_URL, settings["speech_model"], get_secret("openai")
    if provider == "compatible":
        base = settings["compatible_base_url"]
        if not base.endswith("/v1"):
            base += "/v1"
        return base, settings["compatible_model"], get_secret("compatible")
    raise AiReviewError("Le contrôle acoustique externe est désactivé.")


def _transcribe(
    audio_path: Path,
    *,
    base_url: str,
    api_key: str,
    model: str,
    language: str,
    timed: bool = False,
) -> dict[str, Any]:
    if not api_key:
        raise AiReviewError("Ajoutez d’abord la clé API du fournisseur dans les réglages IA.")
    fields = [("model", model), ("language", language or "fr")]
    if timed:
        fields.extend([
            ("response_format", "verbose_json"),
            ("timestamp_granularities[]", "word"),
            ("timestamp_granularities[]", "segment"),
        ])
    else:
        fields.append(("response_format", "json"))
        if base_url == OPENAI_BASE_URL and model.startswith("gpt-4o"):
            fields.append(("include[]", "logprobs"))
    body, content_type = _multipart(fields, audio_path)
    return _http_json(
        f"{base_url}/audio/transcriptions",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": content_type},
        body=body,
    )


def _compress_vocals(source: Path, destination: Path) -> None:
    command = [
        "ffmpeg", "-y", "-v", "error", "-i", str(source), "-vn", "-ac", "1", "-ar", "24000",
        "-codec:a", "libmp3lame", "-b:a", "64k", str(destination),
    ]
    try:
        subprocess.run(command, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
    except (OSError, subprocess.CalledProcessError) as exc:
        raise AiReviewError("La voix isolée n’a pas pu être préparée pour le contrôle IA.") from exc


def _estimated_cost(model: str, duration_seconds: float) -> float:
    return TRANSCRIPTION_COST_PER_MINUTE.get(model, 0.0) * max(0.0, duration_seconds) / 60


def _perform_openai_cascade(
    audio_path: Path,
    project: dict[str, Any],
    settings: dict[str, Any],
) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    base_url, model, api_key = _transcription_endpoint(settings)
    language = str(project.get("language") or "fr")
    duration = float((project.get("audio") or {}).get("duration") or 0)
    projected = _estimated_cost(model, duration)
    if settings["speech_provider"] == "openai":
        projected += _estimated_cost("whisper-1", duration)
    ensure_budget(projected)

    semantic = _transcribe(
        audio_path, base_url=base_url, api_key=api_key, model=model, language=language
    )
    semantic_text = str(semantic.get("text") or "").strip()
    calls = [{"model": model, "estimated_cost_usd": round(_estimated_cost(model, duration), 4)}]
    timed_lines: list[dict[str, Any]] = []

    if settings["speech_provider"] == "openai":
        timed = _transcribe(
            audio_path,
            base_url=OPENAI_BASE_URL,
            api_key=api_key,
            model="whisper-1",
            language=language,
            timed=True,
        )
        timed_lines = timed_transcription_to_lines(timed)
        calls.append({
            "model": "whisper-1",
            "estimated_cost_usd": round(_estimated_cost("whisper-1", duration), 4),
        })

    initial_audit = audit_transcript(project.get("lyrics") or [], semantic_text)
    escalated = False
    if (
        settings["speech_provider"] == "openai"
        and model == "gpt-4o-mini-transcribe"
        and initial_audit["global_similarity"] < 0.72
    ):
        extra_cost = _estimated_cost("gpt-4o-transcribe", duration)
        ensure_budget(projected + extra_cost)
        precise = _transcribe(
            audio_path,
            base_url=OPENAI_BASE_URL,
            api_key=api_key,
            model="gpt-4o-transcribe",
            language=language,
        )
        precise_text = str(precise.get("text") or "").strip()
        precise_audit = audit_transcript(project.get("lyrics") or [], precise_text)
        if precise_audit["global_similarity"] >= initial_audit["global_similarity"]:
            semantic_text = precise_text
        calls.append({"model": "gpt-4o-transcribe", "estimated_cost_usd": round(extra_cost, 4)})
        escalated = True

    total_cost = sum(float(call["estimated_cost_usd"]) for call in calls)
    record_usage(cost_usd=total_cost, audio_seconds=duration * len(calls), requests=len(calls))
    return semantic_text, timed_lines, {
        "calls": calls,
        "estimated_cost_usd": round(total_cost, 4),
        "escalated": escalated,
    }


def _quality_rank(report: dict[str, Any]) -> tuple[int, int]:
    return int(report.get("unreliable_count") or 0), int(report.get("review_count") or 0)


def _quality_is_strictly_better(
    candidate: dict[str, Any], existing: dict[str, Any]
) -> bool:
    candidate_unreliable, candidate_review = _quality_rank(candidate)
    existing_unreliable, existing_review = _quality_rank(existing)
    candidate_total = candidate_unreliable + candidate_review
    existing_total = existing_unreliable + existing_review
    # Never trade a smaller number of severe warnings for a larger overall
    # amount of uncertainty.  An automatic second opinion is accepted only
    # when it removes uncertainty without creating a new regression.
    return (
        candidate_unreliable <= existing_unreliable
        and candidate_total <= existing_total
        and (
            candidate_unreliable < existing_unreliable
            or candidate_total < existing_total
        )
    )


def _try_timed_realign(
    project: dict[str, Any], timed_transcription: list[dict[str, Any]]
) -> tuple[dict[str, Any], dict[str, Any]]:
    if not timed_transcription or not project.get("lyrics"):
        return project, {"attempted": False, "applied": False}
    if (project.get("timing_validation") or {}).get("status") == "validated":
        return project, {"attempted": False, "applied": False, "reason": "timings_manually_validated"}
    files = project.get("files") or {}
    folder = project_dir(str(project["id"]))
    audio_paths = [folder / str(files["vocals"])] if files.get("vocals") else []
    if files.get("source"):
        audio_paths.append(folder / str(files["source"]))
    if not audio_paths:
        return project, {"attempted": False, "applied": False}

    from .global_alignment import global_force_align_lyrics

    existing_quality = analyze_alignment_quality(project.get("lyrics") or [])
    aligned, metadata = global_force_align_lyrics(
        project["lyrics"], audio_paths, str(project.get("language") or "fr"), timed_transcription
    )
    candidate_quality = analyze_alignment_quality(aligned)
    applied = _quality_is_strictly_better(candidate_quality, existing_quality)
    if not applied:
        return project, {
            "attempted": True,
            "applied": False,
            "before": _quality_rank(existing_quality),
            "after": _quality_rank(candidate_quality),
        }

    project["lyrics"] = aligned
    match = dict(project.get("lyrics_match") or {})
    match["status"] = "review" if sum(_quality_rank(candidate_quality)) else "matched"
    match["alignment"] = {**metadata, "external_timing_provider": "OpenAI Whisper"}
    match["quality"] = candidate_quality
    match["message"] = (
        "Le contrôle IA a amélioré la synchronisation. Les passages restants sont signalés ci-dessous."
        if sum(_quality_rank(candidate_quality))
        else "Le contrôle IA et l’alignement local concordent sur toutes les lignes."
    )
    project["lyrics_match"] = match
    project.pop("timing_validation", None)
    unresolved = [
        item["text"] for item in candidate_quality["lines"] if item["status"] == "unreliable"
    ]
    if unresolved:
        project["lyrics_alignment_review"] = {
            "engine": "global-ctc-openai",
            "matched_lines": len(aligned) - len(unresolved),
            "total_lines": len(aligned),
            "unmatched_lines": unresolved,
        }
    else:
        project.pop("lyrics_alignment_review", None)
    return project, {
        "attempted": True,
        "applied": True,
        "before": _quality_rank(existing_quality),
        "after": _quality_rank(candidate_quality),
    }


def _extract_json_object(value: str) -> dict[str, Any]:
    match = re.search(r"\{.*\}", value, re.DOTALL)
    if not match:
        return {}
    try:
        result = json.loads(match.group(0))
    except json.JSONDecodeError:
        return {}
    return result if isinstance(result, dict) else {}


def _review_with_claude(report: dict[str, Any], settings: dict[str, Any]) -> dict[str, Any]:
    api_key = get_secret("anthropic")
    if not api_key:
        raise AiReviewError("Ajoutez la clé API Anthropic pour utiliser Claude.")
    compact_issues = [
        {
            "line": item["line_number"],
            "text": item["text"],
            "similarity": item["similarity"],
            "status": item["status"],
        }
        for item in report.get("issues", [])[:40]
    ]
    prompt = (
        "Tu analyses un contrôle de paroles de karaoké. Tu ne reçois pas l'audio : ne prétends jamais "
        "l'avoir écouté. Classe seulement les divergences textuelles. Réponds en JSON strict avec les clés "
        '"summary" (une phrase en français), "priority_lines" (liste de numéros), et "version_risk" '
        '(low, medium ou high). Données : '
        + json.dumps({
            "global_similarity": report.get("global_similarity"),
            "line_count": report.get("line_count"),
            "issues": compact_issues,
        }, ensure_ascii=False)
    )
    body = json.dumps({
        "model": settings["analysis_model"],
        "max_tokens": 500,
        "temperature": 0,
        "messages": [{"role": "user", "content": prompt}],
    }).encode("utf-8")
    response = _http_json(
        f"{ANTHROPIC_BASE_URL}/messages",
        headers={
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        body=body,
    )
    text = "\n".join(
        str(block.get("text") or "")
        for block in (response.get("content") or [])
        if block.get("type") == "text"
    )
    parsed = _extract_json_object(text)
    return {
        "provider": "Anthropic Claude",
        "model": settings["analysis_model"],
        "summary": str(parsed.get("summary") or "Analyse Claude terminée."),
        "priority_lines": [int(value) for value in (parsed.get("priority_lines") or []) if str(value).isdigit()][:20],
        "version_risk": str(parsed.get("version_risk") or "unknown"),
        "audio_review": False,
    }


def automatic_review_available() -> bool:
    settings = load_settings()
    if not settings["enabled"] or not settings["automatic"]:
        return False
    if settings["speech_provider"] == "openai" and not get_secret("openai"):
        return False
    if settings["speech_provider"] == "compatible" and not get_secret("compatible"):
        return False
    if settings["analysis_provider"] == "anthropic" and not get_secret("anthropic"):
        return False
    return settings["speech_provider"] != "local" or settings["analysis_provider"] != "local"


def run_ai_review(project_id: str) -> None:
    project = read_project(project_id)
    settings = load_settings()
    folder = project_dir(project_id)
    files = project.get("files") or {}
    vocals_name = str(files.get("vocals") or "")
    vocals = folder / vocals_name if vocals_name else None
    project["ai_review"] = {
        "status": "processing",
        "message": "Préparation du contrôle IA",
        "started_at": datetime.now(UTC).isoformat(),
    }
    write_project(project)

    temporary_audio = folder / "_ai-review.mp3"
    try:
        semantic_text = " ".join(
            str(line.get("text") or "") for line in (project.get("lyrics_transcribed") or [])
        ).strip()
        timed_transcription: list[dict[str, Any]] = []
        usage: dict[str, Any] = {"calls": [], "estimated_cost_usd": 0.0, "escalated": False}
        acoustic_provider = "Moteur local"
        independent_audio = False

        if settings["speech_provider"] != "local":
            if not vocals or not vocals.exists():
                raise AiReviewError("La voix isolée n’est pas disponible pour le contrôle IA.")
            project["ai_review"]["message"] = "Écoute de la voix isolée par le fournisseur IA"
            write_project(project)
            _compress_vocals(vocals, temporary_audio)
            semantic_text, timed_transcription, usage = _perform_openai_cascade(
                temporary_audio, project, settings
            )
            acoustic_provider = "OpenAI" if settings["speech_provider"] == "openai" else "API compatible"
            independent_audio = True

        project["_ai_transcript_text"] = semantic_text
        if timed_transcription:
            project["_ai_timed_transcription"] = timed_transcription
            project["ai_review"]["message"] = "Comparaison des deux pistes de synchronisation"
            write_project(project)
            project, realignment = _try_timed_realign(project, timed_transcription)
        else:
            realignment = {"attempted": False, "applied": False}

        report = audit_transcript(project.get("lyrics") or [], semantic_text)
        analysis: dict[str, Any] = {
            "provider": "Analyse locale",
            "summary": "Les divergences ont été classées par comparaison déterministe.",
            "priority_lines": [item["line_number"] for item in report["issues"][:20]],
            "audio_review": False,
        }
        analysis_warning = ""
        if settings["analysis_provider"] == "anthropic":
            try:
                analysis = _review_with_claude(report, settings)
            except AiReviewError as exc:
                analysis_warning = str(exc)

        issue_ratio = (report["review_lines"] + report["missing_lines"]) / max(1, report["line_count"])
        status = "confirmed" if report["global_similarity"] >= 0.78 and issue_ratio <= 0.15 else "attention"
        message = (
            "Le contrôle externe concorde avec les paroles et les repères locaux."
            if status == "confirmed" and independent_audio
            else "Le contrôle IA a isolé les passages qui méritent encore une écoute."
            if independent_audio
            else "Analyse textuelle terminée sans seconde écoute externe."
        )
        project["ai_review"] = {
            "status": status,
            "message": message,
            "acoustic_provider": acoustic_provider,
            "acoustic_model": settings.get("speech_model") if independent_audio else "local",
            "independent_audio": independent_audio,
            "analysis": analysis,
            "analysis_warning": analysis_warning,
            "report": report,
            "realignment": realignment,
            "usage": usage,
            "completed_at": datetime.now(UTC).isoformat(),
        }
        if realignment.get("applied"):
            # A manual AI review runs outside the main processing pipeline.
            # Keep the downloadable subtitles in sync with the accepted timings.
            tighten_final_word_timings(project.get("lyrics") or [])
            srt, ass = write_subtitles(folder, project.get("lyrics") or [])
            project.setdefault("files", {}).update({"srt": srt.name, "ass": ass.name})
        write_project(project)
    except Exception as exc:
        project = read_project(project_id)
        project["ai_review"] = {
            "status": "error",
            "message": str(exc),
            "error": type(exc).__name__,
            "completed_at": datetime.now(UTC).isoformat(),
        }
        write_project(project)
        # This optional second opinion must never turn a valid local project
        # into a failed project.  The UI exposes the error and offers a retry.
        return
    finally:
        try:
            temporary_audio.unlink(missing_ok=True)
        except OSError:
            pass


def test_provider_connection(provider: str) -> dict[str, Any]:
    settings = load_settings()
    if provider == "openai":
        key = get_secret("openai")
        if not key:
            raise AiReviewError("Ajoutez d’abord une clé OpenAI.")
        _http_json(
            f"{OPENAI_BASE_URL}/models",
            method="GET",
            headers={"Authorization": f"Bearer {key}"},
            timeout=30,
        )
        return {"ok": True, "provider": "OpenAI"}
    if provider == "anthropic":
        key = get_secret("anthropic")
        if not key:
            raise AiReviewError("Ajoutez d’abord une clé Anthropic.")
        _http_json(
            f"{ANTHROPIC_BASE_URL}/models",
            method="GET",
            headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
            timeout=30,
        )
        return {"ok": True, "provider": "Anthropic Claude"}
    if provider == "compatible":
        key = get_secret("compatible")
        if not key:
            raise AiReviewError("Ajoutez d’abord la clé de l’API compatible.")
        base = settings["compatible_base_url"]
        if not base.endswith("/v1"):
            base += "/v1"
        _http_json(
            f"{base}/models",
            method="GET",
            headers={"Authorization": f"Bearer {key}"},
            timeout=30,
        )
        return {"ok": True, "provider": "API compatible"}
    raise AiReviewError("Fournisseur inconnu.")
