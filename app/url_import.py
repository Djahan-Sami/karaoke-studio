from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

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
        })
        write_project(project)

        last_progress = -1

        def progress_hook(data: dict[str, Any]) -> None:
            nonlocal last_progress, project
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
            "retries": 3,
            "fragment_retries": 3,
            "progress_hooks": [progress_hook],
        }
        with yt_dlp.YoutubeDL(options) as downloader:
            info = downloader.extract_info(url, download=True)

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
        project["files"]["source"] = source.name
        write_project(project)
        process_project(project_id)
    except Exception as exc:
        for partial in folder.glob("source.*"):
            if partial.suffix in {".part", ".ytdl"}:
                partial.unlink(missing_ok=True)
        _set_import_error(project_id, str(exc), type(exc).__name__)
