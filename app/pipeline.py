from __future__ import annotations

import importlib.util
import gc
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .export_paths import copy_export_audio, export_destination, output_url
from .alignment_quality import export_quality
from .jobs import raise_if_cancelled
from .store import OUTPUTS_DIR, project_dir, read_project, write_project
from .subtitles import write_subtitles
from .timing import tighten_final_word_timings
from .lyrics_cleaning import is_known_transcription_hallucination


def _run(command: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _update(project: dict[str, Any], *, stage: str, progress: int, message: str) -> None:
    raise_if_cancelled(project.get("id"))
    project["stage"] = stage
    project["progress"] = progress
    project["message"] = message
    write_project(project)


def probe_audio(path: Path) -> dict[str, Any]:
    result = _run([
        "ffprobe", "-v", "error", "-show_entries",
        "format=duration:stream=codec_name,sample_rate,channels",
        "-of", "json", str(path),
    ])
    data = json.loads(result.stdout)
    audio_stream = next((item for item in data.get("streams", []) if item.get("sample_rate")), {})
    return {
        "duration": round(float(data.get("format", {}).get("duration", 0)), 3),
        "codec": audio_stream.get("codec_name"),
        "sample_rate": int(audio_stream.get("sample_rate", 0) or 0),
        "channels": audio_stream.get("channels"),
    }


def validate_video_export(path: Path) -> None:
    result = _run([
        "ffprobe", "-v", "error", "-show_entries",
        "format=duration:stream=codec_name,codec_type",
        "-of", "json", str(path),
    ])
    data = json.loads(result.stdout)
    streams = data.get("streams") or []
    duration = float((data.get("format") or {}).get("duration") or 0)
    has_video = any(stream.get("codec_type") == "video" for stream in streams)
    has_audio = any(stream.get("codec_type") == "audio" for stream in streams)
    if duration <= 0 or not has_video or not has_audio:
        raise RuntimeError("Le fichier vidéo généré est incomplet.")


def _separate_with_demucs(source: Path, folder: Path) -> tuple[Path, Path]:
    demucs_dir = folder / "_demucs"
    try:
        _run([
            sys.executable, "-m", "demucs", "--two-stems=vocals",
            "-n", "htdemucs", "-o", str(demucs_dir), str(source),
        ])
        vocal_candidates = list(demucs_dir.rglob("vocals.wav"))
        instrumental_candidates = list(demucs_dir.rglob("no_vocals.wav"))
        if not vocal_candidates or not instrumental_candidates:
            raise RuntimeError("Demucs n'a pas produit les pistes attendues.")
        vocals = folder / "vocals.wav"
        instrumental = folder / "instrumental.wav"
        shutil.copy2(vocal_candidates[0], vocals)
        shutil.copy2(instrumental_candidates[0], instrumental)
    finally:
        shutil.rmtree(demucs_dir, ignore_errors=True)
    return vocals, instrumental


def _separate_fidelity_with_demucs(source: Path, folder: Path) -> tuple[Path, Path]:
    """Create a slower accompaniment that prioritises musical completeness.

    The fine-tuned model is used with Demucs' ``minus`` reconstruction. Unlike
    adding only the three non-vocal estimates, this retains everything from
    the decoded mix that the vocal estimate did not explicitly remove.
    """
    demucs_dir = folder / "_demucs_fidelity"
    try:
        _run([
            sys.executable, "-m", "demucs", "--two-stems=vocals",
            "--other-method=minus", "--float32", "--clip-mode=none",
            "-n", "htdemucs_ft", "-o", str(demucs_dir), str(source),
        ])
        vocal_candidates = list(demucs_dir.rglob("vocals.wav"))
        instrumental_candidates = list(demucs_dir.rglob("minus_vocals.wav"))
        if not vocal_candidates or not instrumental_candidates:
            raise RuntimeError("Demucs n'a pas produit la version fidèle attendue.")
        vocals = folder / "vocals_fidelity.wav"
        instrumental = folder / "instrumental_fidelity.wav"
        shutil.copy2(vocal_candidates[0], vocals)
        shutil.copy2(instrumental_candidates[0], instrumental)
    finally:
        shutil.rmtree(demucs_dir, ignore_errors=True)
    return vocals, instrumental


def _separate_preview(source: Path, folder: Path) -> tuple[Path, Path]:
    vocals = folder / "vocals.wav"
    instrumental = folder / "instrumental.wav"
    _run(["ffmpeg", "-y", "-i", str(source), "-vn", "-af", "pan=mono|c0=0.5*c0+0.5*c1", "-ar", "44100", str(vocals)])
    _run(["ffmpeg", "-y", "-i", str(source), "-vn", "-af", "pan=stereo|c0=c0-c1|c1=c1-c0", "-ar", "44100", str(instrumental)])
    return vocals, instrumental


def _transcribe(vocals: Path, language: str | None) -> list[dict[str, Any]]:
    # The regular Hugging Face download path is more reliable than Xet on
    # managed Windows networks and works with the system certificate store.
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    import torch
    import whisperx

    device = "cuda" if torch.cuda.is_available() else "cpu"
    compute_type = "float16" if device == "cuda" else "int8"
    default_model = "large-v3" if device == "cuda" else "small"
    model_name = os.getenv("KARAOKE_WHISPER_MODEL", default_model)
    model = whisperx.load_model(model_name, device, compute_type=compute_type, language=language or None)
    audio = whisperx.load_audio(str(vocals))
    result = model.transcribe(audio, batch_size=8 if device == "cuda" else 2, language=language or None)
    align_model, metadata = whisperx.load_align_model(language_code=result["language"], device=device)
    aligned = whisperx.align(result["segments"], align_model, metadata, audio, device, return_char_alignments=False)

    lines: list[dict[str, Any]] = []
    for segment in aligned.get("segments", []):
        words = [
            {
                "text": str(word.get("word", "")).strip(),
                "start": round(float(word.get("start", segment.get("start", 0))), 3),
                "end": round(float(word.get("end", segment.get("end", 0))), 3),
                "score": round(float(word.get("score", 0)), 3),
            }
            for word in segment.get("words", [])
            if str(word.get("word", "")).strip()
        ]
        text = str(segment.get("text", "")).strip()
        if text and not is_known_transcription_hallucination(text):
            lines.append({
                "text": text,
                "start": round(float(segment.get("start", 0)), 3),
                "end": round(float(segment.get("end", segment.get("start", 0) + 2)), 3),
                "words": words,
            })
    del aligned, align_model, metadata, result, model, audio
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    return lines


def process_project(project_id: str) -> None:
    project = read_project(project_id)
    folder = project_dir(project_id)
    source = folder / project["files"]["source"]
    try:
        project["status"] = "processing"
        project["warnings"] = []
        _update(project, stage="analyse", progress=8, message="Analyse du fichier audio")
        project["audio"] = probe_audio(source)
        write_project(project)

        _update(project, stage="separation", progress=22, message="Séparation de la voix et de l'instrumental")
        if importlib.util.find_spec("demucs"):
            try:
                vocals, instrumental = _separate_with_demucs(source, folder)
                project["separation_engine"] = "demucs-htdemucs"
            except Exception as exc:
                if os.getenv("KARAOKE_ALLOW_PREVIEW_FALLBACK") == "1":
                    vocals, instrumental = _separate_preview(source, folder)
                    project["separation_engine"] = "ffmpeg-preview"
                    project["warnings"].append(
                        f"Mode de développement : séparation de secours utilisée ({type(exc).__name__})."
                    )
                else:
                    raise RuntimeError(
                        "La séparation IA haute qualité a échoué. Le projet est arrêté pour éviter de produire un instrumental dégradé."
                    ) from exc
        else:
            if os.getenv("KARAOKE_ALLOW_PREVIEW_FALLBACK") == "1":
                vocals, instrumental = _separate_preview(source, folder)
                project["separation_engine"] = "ffmpeg-preview"
                project["warnings"].append("Mode de développement : séparation de secours utilisée.")
            else:
                raise RuntimeError(
                    "Le moteur Demucs est indisponible. Le traitement est arrêté pour préserver la qualité audio."
                )
        project["files"].update({"vocals": vocals.name, "instrumental": instrumental.name})
        write_project(project)

        _update(project, stage="transcription", progress=62, message="Transcription et synchronisation des paroles")
        if importlib.util.find_spec("whisperx") and importlib.util.find_spec("torch"):
            try:
                project["lyrics"] = _transcribe(vocals, project.get("language"))
                project["lyrics_transcribed"] = project["lyrics"]
                project["transcription_engine"] = "whisperx"
            except Exception as exc:
                project["lyrics"] = project.get("lyrics", [])
                project["transcription_engine"] = "manual"
                project["warnings"].append(
                    f"La transcription automatique a échoué ; l'éditeur manuel reste disponible ({type(exc).__name__})."
                )
        else:
            project["lyrics"] = project.get("lyrics", [])
            project["transcription_engine"] = "manual"
            project["warnings"].append(
                "WhisperX n'est pas installé : collez les paroles dans l'éditeur pour tester l'affichage."
            )
        write_project(project)

        _update(project, stage="transcription", progress=78, message="Recherche de paroles fiables en ligne")
        try:
            from .lyrics_online import improve_lyrics

            project = improve_lyrics(project)
        except Exception as exc:
            project["lyrics_match"] = {
                "status": "error",
                "message": f"La recherche de paroles en ligne a échoué ({type(exc).__name__}).",
            }
        write_project(project)

        from .ai_review import automatic_review_available, run_ai_review

        if automatic_review_available():
            _update(
                project,
                stage="transcription",
                progress=82,
                message="Contrôle qualité automatique des paroles et des timings",
            )
            run_ai_review(project_id)
            project = read_project(project_id)

        _update(project, stage="subtitles", progress=86, message="Génération des sous-titres")
        srt, ass = write_subtitles(folder, project.get("lyrics", []))
        project["files"].update({"srt": srt.name, "ass": ass.name})

        project["status"] = "ready"
        _update(project, stage="ready", progress=100, message="Projet prêt à être corrigé")
    except Exception as exc:
        project["status"] = "error"
        project["stage"] = "error"
        project["message"] = str(exc)
        project["error"] = type(exc).__name__
        write_project(project)


def refresh_subtitles(project_id: str) -> dict[str, Any]:
    project = read_project(project_id)
    folder = project_dir(project_id)
    tighten_final_word_timings(project.get("lyrics") or [])
    srt, ass = write_subtitles(folder, project.get("lyrics", []))
    project["files"].update({"srt": srt.name, "ass": ass.name})
    write_project(project)
    return project


def generate_fidelity(project_id: str) -> None:
    project = read_project(project_id)
    folder = project_dir(project_id)
    source = folder / project["files"]["source"]
    try:
        project["fidelity_status"] = "processing"
        project["fidelity_progress"] = 8
        project["fidelity_message"] = "Chargement du modèle haute fidélité"
        write_project(project)

        project["fidelity_progress"] = 24
        project["fidelity_message"] = "Analyse approfondie du mix — cette étape est plus lente"
        write_project(project)
        vocals, instrumental = _separate_fidelity_with_demucs(source, folder)

        project["files"].update({
            "vocals_fidelity": vocals.name,
            "instrumental_fidelity": instrumental.name,
        })
        project["fidelity_engine"] = "demucs-htdemucs-ft-minus"
        project["fidelity_status"] = "ready"
        project["fidelity_progress"] = 100
        project["fidelity_message"] = "Version fidèle prête pour la comparaison"
        write_project(project)
    except Exception as exc:
        project["fidelity_status"] = "error"
        project["fidelity_message"] = f"Échec de la version fidèle : {type(exc).__name__}"
        warning = "La version haute fidélité n'a pas pu être créée ; la version standard reste disponible."
        warnings = project.setdefault("warnings", [])
        if warning not in warnings:
            warnings.append(warning)
        write_project(project)


def render_project(project_id: str, variant: str = "clean") -> None:
    project = read_project(project_id)
    quality = export_quality(project)
    if not quality["ready"]:
        project["status"] = "ready"
        project["stage"] = "ready"
        project["message"] = "Export suspendu : " + quality["blockers"][0]
        if project.get("batch_id"):
            project["batch_status"] = "needs_review"
            project.pop("pending_action", None)
            project.pop("pending_variant", None)
        write_project(project)
        raise RuntimeError(project["message"])
    project = refresh_subtitles(project_id)
    folder = project_dir(project_id)
    file_key = "instrumental_fidelity" if variant == "fidelity" else "instrumental"
    if not project.get("files", {}).get(file_key):
        raise RuntimeError("La version instrumentale demandée n'est pas disponible.")
    instrumental = folder / project["files"][file_key]
    output, relative_output = export_destination(project, variant, OUTPUTS_DIR)
    partial = output.with_name(f".{output.stem}.partial.mp4")
    previous_video = project.get("files", {}).pop("video", None)
    previous_output_url = project.pop("output_url", None)
    try:
        project["status"] = "rendering"
        _update(project, stage="export", progress=15, message="Création de la vidéo karaoké")
        _run([
            "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0x090f1f:s=1280x720:r=30",
            "-i", str(instrumental), "-vf", "ass=lyrics.ass", "-shortest",
            "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
            "-tag:v", "avc1", "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart", str(partial),
        ], cwd=folder)
        validate_video_export(partial)
        os.replace(partial, output)
        project["files"]["video"] = output.name
        project.setdefault("exports", {})[variant] = relative_output
        project["output_url"] = output_url(relative_output)
        try:
            project.setdefault("export_audio", {}).update(
                copy_export_audio(project, OUTPUTS_DIR, {variant})
            )
        except (OSError, RuntimeError) as exc:
            warning = f"La vidéo est prête, mais les pistes audio n’ont pas pu être copiées : {exc}"
            if warning not in project.setdefault("warnings", []):
                project["warnings"].append(warning)
        project["status"] = "ready"
        if project.get("batch_id"):
            project["batch_status"] = "completed"
            project.pop("pending_action", None)
            project.pop("pending_variant", None)
        _update(project, stage="ready", progress=100, message="Vidéo exportée")
    except Exception as exc:
        partial.unlink(missing_ok=True)
        if previous_video:
            project["files"]["video"] = previous_video
        if previous_output_url:
            project["output_url"] = previous_output_url
        project["status"] = "error"
        project["stage"] = "error"
        project["message"] = f"Échec de l'export : {exc}"
        if project.get("batch_id"):
            project["batch_status"] = "error"
            project.pop("pending_action", None)
            project.pop("pending_variant", None)
        write_project(project)
