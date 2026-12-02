from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from .jobs import Cancelled, raise_if_cancelled
from .pipeline import process_project
from .store import project_dir, read_project, write_project


MAX_SOURCE_SIZE = 250 * 1024 * 1024
YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
}
YOUTUBE_DOWNLOAD_STRATEGIES: tuple[tuple[str, dict[str, Any] | None], ...] = (
    ("default", None),
    ("android-vr", {"youtube": {"player_client": ["android_vr"]}}),
    ("web-embedded", {"youtube": {"player_client": ["web_embedded"]}}),
)


def parse_youtube_json3(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert YouTube ASR captions into timing hints, never display lyrics."""
    lines: list[dict[str, Any]] = []
    for event in data.get("events") or []:
        event_start = float(event.get("tStartMs") or 0) / 1000
        event_end = event_start + float(event.get("dDurationMs") or 0) / 1000
        segments = [segment for segment in (event.get("segs") or []) if str(segment.get("utf8") or "").strip()]
        if not segments:
            continue
        words: list[dict[str, Any]] = []
        for index, segment in enumerate(segments):
            text = str(segment.get("utf8") or "").strip()
            start = event_start + float(segment.get("tOffsetMs") or 0) / 1000
            following = (
                event_start + float(segments[index + 1].get("tOffsetMs") or 0) / 1000
                if index + 1 < len(segments)
                else min(event_end, start + 0.6)
            )
            words.append({
                "text": text,
                "start": round(start, 3),
                "end": round(max(start + 0.08, following - 0.02), 3),
            })
        lines.append({
            "text": " ".join(word["text"] for word in words),
            "start": words[0]["start"],
            "end": words[-1]["end"],
            "words": words,
        })
    return lines


def _youtube_timing_captions(info: dict[str, Any], language: str) -> list[dict[str, Any]]:
    captions = info.get("automatic_captions") or info.get("subtitles") or {}
    preferred = [f"{language}-orig", language]
    preferred.extend(key for key in captions if str(key).startswith(f"{language}-"))
    formats = next((captions.get(key) for key in preferred if captions.get(key)), None)
    json3 = next((item for item in (formats or []) if item.get("ext") == "json3" and item.get("url")), None)
    if not json3:
        return []
    try:
        request = Request(str(json3["url"]), headers={"User-Agent": "Mozilla/5.0 KaraokeStudio/0.1"})
        with urlopen(request, timeout=15) as response:
            return parse_youtube_json3(json.load(response))
    except (OSError, TimeoutError, ValueError, json.JSONDecodeError):
        return []


def validate_youtube_url(value: str) -> str:
    """Return a safe, normalized YouTube URL or raise ValueError."""
    url = value.strip()
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme != "https" or host not in YOUTUBE_HOSTS:
        raise ValueError("Utilisez une URL HTTPS YouTube valide.")
    if parsed.username or parsed.password or parsed.port not in (None, 443):
        raise ValueError("Cette URL YouTube n'est pas autorisée.")
    if host == "youtu.be" and not parsed.path.strip("/"):
        raise ValueError("Le lien YouTube ne contient pas de vidéo.")
    if host != "youtu.be" and parsed.path.rstrip("/") == "/playlist":
        raise ValueError("Les playlists ne sont pas prises en charge. Collez le lien d'une vidéo.")
    return url


def _set_import_error(project_id: str, message: str, error: str) -> None:
    project = read_project(project_id)
    project.update({
        "status": "error",
        "stage": "error",
        "message": message,
        "error": error,
    })
    write_project(project)


def _remove_download_sources(folder: Path) -> None:
    for candidate in folder.glob("source.*"):
        if candidate.is_file():
            candidate.unlink(missing_ok=True)


def _remove_partial_sources(folder: Path) -> None:
    for pattern in ("source.*.part", "source.*.ytdl"):
        for candidate in folder.glob(pattern):
            if candidate.is_file():
                candidate.unlink(missing_ok=True)


def _download_youtube_audio(
    yt_dlp: Any,
    project: dict[str, Any],
    folder: Path,
    url: str,
    base_options: dict[str, Any],
) -> tuple[dict[str, Any], str]:
    last_error: Exception | None = None
    for attempt, (strategy, extractor_args) in enumerate(YOUTUBE_DOWNLOAD_STRATEGIES):
        options = dict(base_options)
        if extractor_args:
            options["extractor_args"] = extractor_args
        if attempt:
            project["message"] = "YouTube a refusé le premier accès, nouvelle tentative"
            write_project(project)
        try:
            with yt_dlp.YoutubeDL(options) as downloader:
                return downloader.extract_info(url, download=True), strategy
        except Exception as exc:
            _remove_download_sources(folder)
            if isinstance(exc, Cancelled):
                raise
            last_error = exc

    assert last_error is not None
    raise last_error


def import_youtube_source(project_id: str, url: str) -> None:
    """Download one authorized YouTube source, then run the normal pipeline."""
    folder = project_dir(project_id)
    project = read_project(project_id)
    try:
        try:
            import yt_dlp
        except ImportError as exc:
            raise RuntimeError(
                "yt-dlp n'est pas installé. Exécutez : python -m pip install -r requirements.txt"
            ) from exc

        project.update({
            "status": "importing",
            "stage": "import",
            "progress": 1,
            "message": "Connexion à la source YouTube",
            "source_url": url,
        })
        write_project(project)

        last_progress = -1

        def progress_hook(data: dict[str, Any]) -> None:
            nonlocal last_progress, project
            raise_if_cancelled(project_id)
            if data.get("status") != "downloading":
                return
            total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
            downloaded = data.get("downloaded_bytes") or 0
            percent = min(7, max(2, int(downloaded / total * 7))) if total else 3
            if percent == last_progress:
                return
            last_progress = percent
            project["progress"] = percent
            project["message"] = "Import de la piste audio"
            write_project(project)

        options: dict[str, Any] = {
            "format": "bestaudio[ext=m4a]/bestaudio/best",
            "outtmpl": str(folder / "source.%(ext)s"),
            "noplaylist": True,
            "max_filesize": MAX_SOURCE_SIZE,
            "overwrites": False,
            "continuedl": False,
            "quiet": True,
            "no_warnings": True,
            "cachedir": False,
            "socket_timeout": 30,
            "source_address": "0.0.0.0",
            "retries": 3,
            "fragment_retries": 3,
            "color": "never",
            "remote_components": {"ejs:github"},
            "progress_hooks": [progress_hook],
        }
        if node_path := shutil.which("node"):
            options["js_runtimes"] = {"node": {"path": node_path}}
        info, download_strategy = _download_youtube_audio(
            yt_dlp, project, folder, url, options,
        )

        candidates = [
            path for path in folder.glob("source.*")
            if path.is_file() and path.suffix not in {".part", ".ytdl"}
        ]
        if len(candidates) != 1:
            raise RuntimeError("yt-dlp n'a pas produit une piste audio exploitable.")
        source = candidates[0]
        if source.stat().st_size > MAX_SOURCE_SIZE:
            source.unlink(missing_ok=True)
            raise RuntimeError("La piste dépasse la limite de 250 Mo.")

        project = read_project(project_id)
        remote_title = str(info.get("title") or "Vidéo YouTube").strip()
        if not project.get("title_is_custom"):
            project["title"] = remote_title
        project.update({
            "original_name": source.name,
            "import_method": "yt-dlp",
            "youtube_download_strategy": download_strategy,
            "source_metadata": {
                "id": info.get("id"),
                "title": remote_title,
                "uploader": info.get("uploader"),
                "artist": info.get("artist"),
                "track": info.get("track"),
                "album": info.get("album"),
                "duration": info.get("duration"),
                "webpage_url": info.get("webpage_url") or url,
            },
        })
        timing_captions = _youtube_timing_captions(info, str(project.get("language") or "fr"))
        if timing_captions:
            project["source_captions"] = timing_captions
            project["timing_hint_engine"] = "youtube-captions"
        project["files"]["source"] = source.name
        write_project(project)
        process_project(project_id)
    except Exception as exc:
        _remove_partial_sources(folder)
        message = str(exc)
        if "HTTP Error 403" in message or "403: Forbidden" in message:
            message = (
                "YouTube refuse l'accès à cette piste (erreur 403), même après les tentatives de secours. "
                "La vidéo peut exiger une connexion, un PO Token, ou être bloquée par un VPN ou sa région."
            )
        _set_import_error(project_id, message, type(exc).__name__)
