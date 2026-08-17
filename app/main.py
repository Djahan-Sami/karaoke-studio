from __future__ import annotations

import os
import shutil
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .batch import process_persisted_batch, resume_persisted_batches
from .export_paths import migrate_legacy_exports, sync_existing_export_audio
from .pipeline import generate_fidelity, process_project, refresh_subtitles, render_project
from .store import (
    OUTPUTS_DIR,
    PROJECTS_DIR,
    ROOT,
    now_iso,
    list_batches,
    project_dir,
    public_project,
    read_batch,
    read_project,
    write_batch,
    write_project,
)
from .url_import import import_youtube_source, validate_youtube_url


ALLOWED_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus"}
MAX_UPLOAD_SIZE = 250 * 1024 * 1024

@asynccontextmanager
async def lifespan(_app: FastAPI):
    migrate_legacy_exports()
    sync_existing_export_audio()
    resume_persisted_batches()
    yield


app = FastAPI(title="Karaoké Studio", version="0.1.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
app.mount("/media", StaticFiles(directory=PROJECTS_DIR), name="media")
app.mount("/outputs", StaticFiles(directory=OUTPUTS_DIR), name="outputs")


class LyricsPayload(BaseModel):
    lines: list[dict] = Field(default_factory=list)
    validate_timing: bool = False


class UrlImportPayload(BaseModel):
    url: str
    title: str = ""
    artist: str = ""
    language: str = "fr"
    rights_confirmed: bool = False


class UrlSongPayload(BaseModel):
    url: str
    title: str = ""
    artist: str = ""


class UrlBatchPayload(BaseModel):
    songs: list[UrlSongPayload] = Field(default_factory=list)
    language: str = "fr"
    rights_confirmed: bool = False


class LyricsMatchPayload(BaseModel):
    text: str = ""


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


@app.get("/api/outputs")
def output_folder() -> dict:
    return {"path": str(OUTPUTS_DIR)}


@app.post("/api/outputs/open")
def open_output_folder() -> dict:
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        raise HTTPException(501, "L’ouverture automatique du dossier est disponible sous Windows.")
    os.startfile(OUTPUTS_DIR)  # type: ignore[attr-defined]
    return {"opened": True, "path": str(OUTPUTS_DIR)}


@app.post("/api/projects", status_code=201)
def create_project(
    background_tasks: BackgroundTasks,
    audio: UploadFile = File(...),
    title: str = Form(""),
    artist: str = Form(""),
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
    resolved_title = title.strip() or Path(original_name).stem
    project = {
        "id": project_id,
        "title": resolved_title,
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
    if title.strip() or artist.strip():
        project["lyrics_identity"] = {
            "track": resolved_title,
            "artist": artist.strip(),
            "source": "manual",
        }
    write_project(project)
    background_tasks.add_task(process_project, project_id)
    return public_project(project)


def _create_url_project(payload: UrlImportPayload, batch: dict | None = None) -> dict:
    project_id = uuid.uuid4().hex
    folder = project_dir(project_id)
    folder.mkdir(parents=True, exist_ok=False)
    timestamp = now_iso()
    custom_title = payload.title.strip()
    custom_artist = payload.artist.strip()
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
    if custom_title or custom_artist:
        project["lyrics_identity"] = {
            "track": custom_title,
            "artist": custom_artist,
            "source": "manual",
        }
    if batch:
        project.update(batch)
    write_project(project)
    return project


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

    project = _create_url_project(payload)
    project_id = project["id"]
    background_tasks.add_task(import_youtube_source, project_id, url)
    return public_project(project)


@app.post("/api/projects/from-urls", status_code=201)
def create_projects_from_urls(payload: UrlBatchPayload, background_tasks: BackgroundTasks) -> dict:
    if not payload.rights_confirmed:
        raise HTTPException(400, "Confirmez que vous êtes autorisé à télécharger et traiter ces contenus.")
    if payload.language not in {"auto", "fr", "en", "es", "de", "it"}:
        raise HTTPException(422, "Langue non prise en charge.")
    if len(payload.songs) < 2:
        raise HTTPException(422, "Ajoutez au moins 2 chansons à la file.")

    validated: list[tuple[UrlSongPayload, str]] = []
    seen: set[str] = set()
    for song in payload.songs:
        try:
            url = validate_youtube_url(song.url)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        if url in seen:
            raise HTTPException(422, "Le même lien YouTube apparaît plusieurs fois dans la file.")
        seen.add(url)
        validated.append((song, url))

    batch_id = uuid.uuid4().hex
    projects: list[dict] = []
    jobs: list[dict[str, str]] = []
    total = len(validated)
    for index, (song, url) in enumerate(validated):
        project = _create_url_project(
            UrlImportPayload(
                url=url,
                title=song.title,
                artist=song.artist,
                language=payload.language,
                rights_confirmed=True,
            ),
            {
                "batch_id": batch_id,
                "batch_index": index + 1,
                "batch_total": total,
                "batch_status": "queued",
                "queue_position": index + 1,
                "auto_render": True,
                "message": f"En attente — position {index + 1} sur {total}",
            },
        )
        projects.append(project)
        jobs.append({"project_id": project["id"], "url": url})

    batch = {
        "id": batch_id,
        "project_ids": [project["id"] for project in projects],
        "jobs": jobs,
        "language": payload.language,
        "created_at": now_iso(),
    }
    write_batch(batch)
    background_tasks.add_task(process_persisted_batch, batch_id)
    return public_batch(batch)


def public_batch(batch: dict) -> dict:
    projects = []
    for project_id in batch.get("project_ids") or []:
        try:
            projects.append(public_project(read_project(str(project_id))))
        except FileNotFoundError:
            continue
    completed = sum(1 for project in projects if project.get("output_url"))
    errors = sum(1 for project in projects if project.get("batch_status") == "error")
    reviews = sum(1 for project in projects if project.get("batch_status") == "needs_review")
    active_project = next(
        (project for project in projects if project.get("batch_status") in {"processing", "rendering", "queued"}),
        None,
    )
    status = "active" if active_project else "attention" if reviews else "complete"
    return {
        "id": batch["id"],
        "created_at": batch.get("created_at"),
        "updated_at": batch.get("updated_at"),
        "status": status,
        "total": len(projects),
        "completed": completed,
        "errors": errors,
        "needs_review": reviews,
        "active_title": active_project.get("title") if active_project else None,
        "active_progress": active_project.get("progress") if active_project else 100,
        "projects": projects,
    }


@app.get("/api/batches")
def get_batches(active_only: bool = True) -> dict:
    batches = [public_batch(batch) for batch in list_batches()]
    batches.sort(key=lambda batch: str(batch.get("created_at") or ""), reverse=True)
    if active_only:
        batches = [batch for batch in batches if batch["status"] in {"active", "attention"}]
    return {"batches": batches}


@app.get("/api/batches/{batch_id}")
def get_batch(batch_id: str) -> dict:
    try:
        return public_batch(read_batch(batch_id))
    except FileNotFoundError:
        raise HTTPException(404, "File d’attente introuvable.") from None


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
