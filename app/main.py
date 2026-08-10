from __future__ import annotations

import shutil
import uuid
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .pipeline import generate_fidelity, process_project, refresh_subtitles, render_project
from .store import OUTPUTS_DIR, PROJECTS_DIR, ROOT, now_iso, project_dir, public_project, read_project, write_project
from .settings import musixmatch_api_key, save_musixmatch_api_key
from .url_import import import_youtube_source, validate_youtube_url


ALLOWED_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus"}
MAX_UPLOAD_SIZE = 250 * 1024 * 1024

app = FastAPI(title="Karaoké Studio", version="0.1.0")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
app.mount("/media", StaticFiles(directory=PROJECTS_DIR), name="media")
app.mount("/outputs", StaticFiles(directory=OUTPUTS_DIR), name="outputs")


class LyricsPayload(BaseModel):
    lines: list[dict] = Field(default_factory=list)
    validate_timing: bool = False


class UrlImportPayload(BaseModel):
    url: str
    title: str = ""
    language: str = "fr"
    rights_confirmed: bool = False


class LyricsMatchPayload(BaseModel):
    text: str = ""


class LyricsSettingsPayload(BaseModel):
    musixmatch_api_key: str = ""


@app.get("/")
def index() -> FileResponse:
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/api/health")
def health() -> dict:
    import importlib.util
    import shutil as system

    return {
        "ok": bool(system.which("ffmpeg") and system.which("ffprobe")),
        "ffmpeg": bool(system.which("ffmpeg")),
        "demucs": bool(importlib.util.find_spec("demucs")),
        "whisperx": bool(importlib.util.find_spec("whisperx")),
        "yt_dlp": bool(importlib.util.find_spec("yt_dlp")),
    }


@app.get("/api/lyrics/settings")
def get_lyrics_settings() -> dict:
    key = musixmatch_api_key()
    return {
        "musixmatch_configured": bool(key),
        "musixmatch_key_hint": f"••••{key[-4:]}" if key else "",
    }


@app.put("/api/lyrics/settings")
def update_lyrics_settings(payload: LyricsSettingsPayload) -> dict:
    api_key = payload.musixmatch_api_key.strip()
    if api_key and len(api_key) < 8:
        raise HTTPException(422, "La clé Musixmatch semble incomplète.")
    save_musixmatch_api_key(api_key)
    return {
        "musixmatch_configured": bool(api_key),
        "musixmatch_key_hint": f"••••{api_key[-4:]}" if api_key else "",
    }


@app.post("/api/projects", status_code=201)
def create_project(
    background_tasks: BackgroundTasks,
    audio: UploadFile = File(...),
    title: str = Form(""),
    language: str = Form("fr"),
) -> dict:
    original_name = Path(audio.filename or "song.wav").name
    extension = Path(original_name).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(415, "Format audio non pris en charge.")

    project_id = uuid.uuid4().hex
    folder = project_dir(project_id)
    folder.mkdir(parents=True, exist_ok=False)
    source_name = f"source{extension}"
    source_path = folder / source_name
    size = 0
    with source_path.open("wb") as destination:
        while chunk := audio.file.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_UPLOAD_SIZE:
                destination.close()
                shutil.rmtree(folder, ignore_errors=True)
                raise HTTPException(413, "Le fichier dépasse la limite de 250 Mo.")
            destination.write(chunk)

    timestamp = now_iso()
    project = {
        "id": project_id,
        "title": title.strip() or Path(original_name).stem,
        "original_name": original_name,
        "language": None if language == "auto" else language,
        "status": "queued",
        "stage": "queued",
        "progress": 0,
        "message": "En attente du traitement",
        "warnings": [],
        "lyrics": [],
        "files": {"source": source_name},
        "created_at": timestamp,
        "updated_at": timestamp,
    }
    write_project(project)
    background_tasks.add_task(process_project, project_id)
    return public_project(project)


@app.post("/api/projects/from-url", status_code=201)
def create_project_from_url(payload: UrlImportPayload, background_tasks: BackgroundTasks) -> dict:
    if not payload.rights_confirmed:
        raise HTTPException(400, "Confirmez que vous êtes autorisé à télécharger et traiter ce contenu.")
    try:
        url = validate_youtube_url(payload.url)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if payload.language not in {"auto", "fr", "en", "es", "de", "it"}:
        raise HTTPException(422, "Langue non prise en charge.")

    project_id = uuid.uuid4().hex
    folder = project_dir(project_id)
    folder.mkdir(parents=True, exist_ok=False)
    timestamp = now_iso()
    custom_title = payload.title.strip()
    project = {
        "id": project_id,
        "title": custom_title or "Import YouTube",
        "title_is_custom": bool(custom_title),
        "original_name": "",
        "language": None if payload.language == "auto" else payload.language,
        "status": "queued",
        "stage": "import",
        "progress": 0,
        "message": "Import YouTube en attente",
        "warnings": [],
        "lyrics": [],
        "files": {},
        "created_at": timestamp,
        "updated_at": timestamp,
    }
    write_project(project)
    background_tasks.add_task(import_youtube_source, project_id, url)
    return public_project(project)


@app.get("/api/projects/{project_id}")
def get_project(project_id: str) -> dict:
    try:
        return public_project(read_project(project_id))
    except FileNotFoundError:
        raise HTTPException(404, "Projet introuvable.") from None


@app.put("/api/projects/{project_id}/lyrics")
def update_lyrics(project_id: str, payload: LyricsPayload) -> dict:
    try:
        project = read_project(project_id)
    except FileNotFoundError:
        raise HTTPException(404, "Projet introuvable.") from None
    project["lyrics"] = sorted(payload.lines, key=lambda line: float(line.get("start", 0)))
    timing_blocked = project.get("lyrics_match", {}).get("status") in {"version_mismatch", "alignment_failed"}
    if payload.validate_timing:
        project.pop("lyrics_alignment_review", None)
        project["lyrics_match"] = {
            "status": "manual",
            "applied": True,
            "provider": "Correction manuelle",
            "message": "Timing entièrement vérifié et validé manuellement.",
        }
    elif not timing_blocked:
        project["lyrics_match"] = {
            "status": "manual",
            "applied": True,
            "provider": "Correction manuelle",
            "message": "Corrections manuelles enregistrées.",
        }
    write_project(project)
    project = refresh_subtitles(project_id)
    return public_project(project)


@app.post("/api/projects/{project_id}/lyrics/online")
def match_online_lyrics(project_id: str) -> dict:
    try:
        project = read_project(project_id)
    except FileNotFoundError:
        raise HTTPException(404, "Projet introuvable.") from None
    from .lyrics_online import improve_lyrics

    project = improve_lyrics(project)
    write_project(project)
    if project.get("lyrics_match", {}).get("applied") or project.get("lyrics_match", {}).get("status") == "matched":
        project = refresh_subtitles(project_id)
    return public_project(project)


@app.post("/api/projects/{project_id}/lyrics/match")
def match_supplied_lyrics(project_id: str, payload: LyricsMatchPayload) -> dict:
    if not payload.text.strip():
        raise HTTPException(422, "Collez les paroles à rapprocher.")
    try:
        project = read_project(project_id)
    except FileNotFoundError:
        raise HTTPException(404, "Projet introuvable.") from None
    from .lyrics_online import improve_lyrics

    project = improve_lyrics(project, payload.text)
    write_project(project)
    if project.get("lyrics_match", {}).get("applied") or project.get("lyrics_match", {}).get("status") == "matched":
        project = refresh_subtitles(project_id)
    return public_project(project)


@app.post("/api/projects/{project_id}/render", status_code=202)
def render(project_id: str, background_tasks: BackgroundTasks, variant: str = "clean") -> dict:
    try:
        project = read_project(project_id)
    except FileNotFoundError:
        raise HTTPException(404, "Projet introuvable.") from None
    if not project.get("files", {}).get("instrumental"):
        raise HTTPException(409, "L'instrumental n'est pas encore prêt.")
    if project.get("lyrics_match", {}).get("status") in {"version_mismatch", "alignment_failed"}:
        raise HTTPException(409, "Corrigez ou validez les paroles de cette version avant l’export.")
    if variant == "fidelity" and not project.get("files", {}).get("instrumental_fidelity"):
        raise HTTPException(409, "La version fidèle n'est pas encore prête.")
    background_tasks.add_task(render_project, project_id, variant)
    return {"accepted": True, "project_id": project_id}


@app.post("/api/projects/{project_id}/fidelity", status_code=202)
def fidelity(project_id: str, background_tasks: BackgroundTasks) -> dict:
    try:
        project = read_project(project_id)
    except FileNotFoundError:
        raise HTTPException(404, "Projet introuvable.") from None
    if project.get("fidelity_status") == "processing":
        raise HTTPException(409, "La version fidèle est déjà en cours de création.")
    if project.get("files", {}).get("instrumental_fidelity"):
        return {"accepted": False, "project_id": project_id, "already_ready": True}
    background_tasks.add_task(generate_fidelity, project_id)
    return {"accepted": True, "project_id": project_id}
