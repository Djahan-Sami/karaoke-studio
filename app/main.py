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

from .alignment_quality import export_quality
from .batch import process_persisted_batch, resume_persisted_batches
from .export_paths import migrate_legacy_exports, sync_existing_export_audio
from .jobs import (
    cancel_job,
    heavy_processing_lock,
    prepare_job,
    resume_persisted_projects,
    run_project_job,
)
from .pipeline import generate_fidelity, process_project, refresh_subtitles, render_project
from .store import (
    OUTPUTS_DIR,
    PROJECTS_DIR,
    ROOT,
    now_iso,
    list_batches,
    list_projects,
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
    resume_persisted_projects()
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


class AiSettingsPayload(BaseModel):
    enabled: bool = False
    automatic: bool = True
    local_qwen_enabled: bool = True
    external_review_enabled: bool = True
    monthly_budget_usd: float = 5.0
    groq_api_key: str = ""
    clear_groq_key: bool = False
    openai_api_key: str = ""
    clear_openai_key: bool = False


class AiProviderTestPayload(BaseModel):
    provider: str


@app.get("/")
def index() -> FileResponse:
    # Project URLs all serve this same shell.  Do not let a browser keep an old
    # copy for a previously visited ?project=… URL after the desktop app updates.
    return FileResponse(
        ROOT / "static" / "index.html",
        headers={"Cache-Control": "no-store"},
    )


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


@app.get("/api/ai/settings")
def get_ai_settings() -> dict:
    from .ai_settings import public_settings

    return public_settings()


@app.put("/api/ai/settings")
def update_ai_settings(payload: AiSettingsPayload) -> dict:
    from .ai_settings import public_settings, save_settings, set_secret

    try:
        save_settings(payload.model_dump(exclude={
            "groq_api_key",
            "clear_groq_key",
            "openai_api_key",
            "clear_openai_key",
        }))
        if payload.clear_groq_key:
            set_secret("groq", "")
        elif payload.groq_api_key.strip():
            set_secret("groq", payload.groq_api_key)
        if payload.clear_openai_key:
            set_secret("openai", "")
        elif payload.openai_api_key.strip():
            set_secret("openai", payload.openai_api_key)
    except (ValueError, RuntimeError, OSError) as exc:
        raise HTTPException(422, str(exc)) from None
    return public_settings()


@app.post("/api/ai/test")
def test_ai_provider(payload: AiProviderTestPayload) -> dict:
    from .ai_review import AiReviewError, test_provider_connection

    try:
        return test_provider_connection(payload.provider)
    except AiReviewError as exc:
        raise HTTPException(400, str(exc)) from None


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
        "pending_action": "process",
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
    background_tasks.add_task(run_project_job, project_id, "process", process_project, project_id)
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
        "source_url": payload.url.strip(),
        "pending_action": "import",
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
    background_tasks.add_task(run_project_job, project_id, "import", import_youtube_source, project_id, url)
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
    status = "active" if active_project else "attention" if reviews or errors else "complete"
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


@app.post("/api/batches/{batch_id}/retry", status_code=202)
def retry_batch_errors(batch_id: str, background_tasks: BackgroundTasks) -> dict:
    try:
        batch = read_batch(batch_id)
    except FileNotFoundError:
        raise HTTPException(404, "File d’attente introuvable.") from None

    batch_projects: list[dict] = []
    for project_id in batch.get("project_ids") or []:
        try:
            batch_projects.append(read_project(str(project_id)))
        except FileNotFoundError:
            continue
    if any(
        project.get("batch_status") in {"queued", "processing", "rendering"}
        for project in batch_projects
    ):
        raise HTTPException(409, "Attendez la fin du traitement en cours avant de relancer les erreurs.")

    retried = 0
    for position, project_id in enumerate(batch.get("project_ids") or [], start=1):
        project = next(
            (item for item in batch_projects if str(item.get("id")) == str(project_id)),
            None,
        )
        if project is None:
            continue
        if project.get("batch_status") != "error":
            continue
        files = project.get("files") or {}
        source_name = str(files.get("source") or "")
        source_exists = bool(source_name and (project_dir(str(project_id)) / source_name).exists())
        if not source_exists and not project.get("source_url"):
            continue
        project.pop("error", None)
        project.pop("pending_variant", None)
        project["pending_action"] = "process" if source_exists else "import"
        project.update({
            "status": "queued",
            "stage": "queued" if source_exists else "import",
            "progress": 0,
            "batch_status": "queued",
            "queue_position": position,
            "message": "Nouvelle tentative en attente",
        })
        write_project(project)
        retried += 1
    if not retried:
        raise HTTPException(409, "Aucune chanson en erreur ne peut être relancée dans cette file.")
    background_tasks.add_task(process_persisted_batch, batch_id)
    return {"accepted": True, "batch_id": batch_id, "retried": retried}


@app.get("/api/projects/{project_id}")
def get_project(project_id: str) -> dict:
    try:
        return public_project(read_project(project_id))
    except FileNotFoundError:
        raise HTTPException(404, "Projet introuvable.") from None


@app.get("/api/projects")
def get_projects(limit: int = 12) -> dict:
    limit = max(1, min(limit, 50))
    projects = sorted(
        list_projects(),
        key=lambda project: str(project.get("updated_at") or project.get("created_at") or ""),
        reverse=True,
    )[:limit]
    return {
        "projects": [
            {
                "id": project.get("id"),
                "title": project.get("title") or "Projet sans titre",
                "artist": (project.get("lyrics_identity") or {}).get("artist") or "",
                "status": project.get("status"),
                "stage": project.get("stage"),
                "progress": project.get("progress", 0),
                "message": project.get("message") or "",
                "updated_at": project.get("updated_at"),
                "output_url": project.get("output_url"),
                "batch_id": project.get("batch_id"),
                "pending_action": project.get("pending_action"),
                "export_quality": export_quality(project),
            }
            for project in projects
        ]
    }


@app.post("/api/projects/{project_id}/retry", status_code=202)
def retry_project(project_id: str, background_tasks: BackgroundTasks) -> dict:
    try:
        project = read_project(project_id)
    except FileNotFoundError:
        raise HTTPException(404, "Projet introuvable.") from None
    if project.get("batch_id"):
        raise HTTPException(409, "Relancez ce projet depuis sa file de chansons.")
    if project.get("pending_action"):
        raise HTTPException(409, "Ce projet est déjà en attente ou en cours de traitement.")

    files = project.get("files") or {}
    source_name = str(files.get("source") or "")
    source_exists = bool(source_name and (project_dir(project_id) / source_name).exists())
    if source_exists:
        project.update({"status": "queued", "stage": "queued", "progress": 0, "message": "Nouvelle tentative en attente"})
        write_project(project)
        prepare_job(project_id, "process")
        background_tasks.add_task(run_project_job, project_id, "process", process_project, project_id)
    elif project.get("source_url"):
        project.update({"status": "queued", "stage": "import", "progress": 0, "message": "Nouvelle tentative d’import en attente"})
        write_project(project)
        prepare_job(project_id, "import")
        background_tasks.add_task(
            run_project_job,
            project_id,
            "import",
            import_youtube_source,
            project_id,
            str(project["source_url"]),
        )
    else:
        raise HTTPException(409, "La source de ce projet n’est plus disponible. Réimportez la chanson.")
    return {"accepted": True, "project_id": project_id}


@app.post("/api/projects/{project_id}/cancel")
def cancel_project(project_id: str) -> dict:
    try:
        project = read_project(project_id)
    except FileNotFoundError:
        raise HTTPException(404, "Projet introuvable.") from None
    if project.get("batch_id"):
        raise HTTPException(409, "Les chansons d’une file ne peuvent pas être annulées une par une.")
    status = cancel_job(project_id)
    if not status:
        raise HTTPException(409, "Ce projet n’est pas en cours de traitement.")
    return {"accepted": True, "project_id": project_id, "status": status}


@app.put("/api/projects/{project_id}/lyrics")
def update_lyrics(project_id: str, payload: LyricsPayload) -> dict:
    try:
        project = read_project(project_id)
    except FileNotFoundError:
        raise HTTPException(404, "Projet introuvable.") from None
    def comparable(lines: list[dict]) -> list[tuple]:
        return [
            (
                str(line.get("text") or "").strip(),
                round(float(line.get("start") or 0), 3),
                round(float(line.get("end") or 0), 3),
                tuple(
                    (
                        str(word.get("text") or "").strip(),
                        round(float(word.get("start") or 0), 3),
                        round(float(word.get("end") or 0), 3),
                    )
                    for word in (line.get("words") or [])
                ),
            )
            for line in lines
        ]

    changed = comparable(project.get("lyrics") or []) != comparable(payload.lines)
    project["lyrics"] = payload.lines
    if payload.validate_timing:
        candidate = dict(project)
        candidate["timing_validation"] = {"status": "validated"}
        candidate["lyrics_match"] = {"status": "manual_validated"}
        structural_blockers = [
            blocker for blocker in export_quality(candidate)["blockers"]
            if blocker.startswith("Aucune parole")
            or "durée invalide" in blocker
            or "chevauche" in blocker
        ]
        if structural_blockers:
            raise HTTPException(409, " ".join(structural_blockers))
        project.pop("lyrics_alignment_review", None)
        project["timing_validation"] = {
            "status": "validated",
            "validated_at": now_iso(),
        }
        project["lyrics_match"] = {
            "status": "manual_validated",
            "applied": True,
            "provider": "Correction manuelle",
            "message": "Timings écoutés et validés manuellement.",
        }
    elif changed:
        project.pop("timing_validation", None)
        previous_provider = (project.get("lyrics_match") or {}).get("provider")
        project["lyrics_match"] = {
            "status": "manual_review",
            "applied": True,
            "provider": "Correction manuelle",
            "previous_provider": previous_provider,
            "message": "Corrections enregistrées. Les timings doivent être vérifiés avant l’export.",
        }
        if project.get("ai_review"):
            project["ai_review"] = {
                **project["ai_review"],
                "status": "stale",
                "message": "Les paroles ont changé depuis le dernier contrôle IA.",
            }
    write_project(project)
    project = refresh_subtitles(project_id)
    return public_project(project)


def _queue_automatic_ai_review(project_id: str, background_tasks: BackgroundTasks) -> dict:
    from .ai_review import automatic_review_available, run_ai_review

    project = read_project(project_id)
    if not automatic_review_available():
        if project.get("ai_review"):
            project["ai_review"] = {
                **project["ai_review"],
                "status": "stale",
                "message": "Les paroles ont changé. Relancez le contrôle IA si vous le souhaitez.",
            }
            write_project(project)
        return project
    project["ai_review"] = {
        "status": "queued",
        "message": "Contrôle IA ajouté à la file",
    }
    write_project(project)
    prepare_job(project_id, "ai_review")
    background_tasks.add_task(run_project_job, project_id, "ai_review", run_ai_review, project_id)
    return read_project(project_id)


@app.post("/api/projects/{project_id}/lyrics/online")
def match_online_lyrics(project_id: str, background_tasks: BackgroundTasks) -> dict:
    try:
        project = read_project(project_id)
    except FileNotFoundError:
        raise HTTPException(404, "Projet introuvable.") from None
    from .lyrics_online import improve_lyrics

    with heavy_processing_lock():
        project = improve_lyrics(project)
    write_project(project)
    if project.get("lyrics_match", {}).get("applied") or project.get("lyrics_match", {}).get("status") == "matched":
        project = refresh_subtitles(project_id)
        project = _queue_automatic_ai_review(project_id, background_tasks)
    return public_project(project)


@app.post("/api/projects/{project_id}/lyrics/match")
def match_supplied_lyrics(
    project_id: str, payload: LyricsMatchPayload, background_tasks: BackgroundTasks
) -> dict:
    if not payload.text.strip():
        raise HTTPException(422, "Collez les paroles à rapprocher.")
    try:
        project = read_project(project_id)
    except FileNotFoundError:
        raise HTTPException(404, "Projet introuvable.") from None
    from .lyrics_online import improve_lyrics

    with heavy_processing_lock():
        project = improve_lyrics(project, payload.text)
    write_project(project)
    if project.get("lyrics_match", {}).get("applied") or project.get("lyrics_match", {}).get("status") == "matched":
        project = refresh_subtitles(project_id)
        project = _queue_automatic_ai_review(project_id, background_tasks)
    return public_project(project)


@app.post("/api/projects/{project_id}/ai-review", status_code=202)
def start_ai_review(project_id: str, background_tasks: BackgroundTasks) -> dict:
    from .ai_review import run_ai_review
    from .ai_settings import load_settings

    try:
        project = read_project(project_id)
    except FileNotFoundError:
        raise HTTPException(404, "Projet introuvable.") from None
    if not load_settings()["enabled"]:
        raise HTTPException(409, "Activez d’abord le contrôle IA dans les réglages.")
    if project.get("pending_action"):
        raise HTTPException(409, "Attendez la fin du traitement en cours avant de lancer ce contrôle.")
    if not project.get("files", {}).get("vocals"):
        raise HTTPException(409, "La voix isolée n’est pas encore disponible.")
    project["ai_review"] = {"status": "queued", "message": "Contrôle IA ajouté à la file"}
    write_project(project)
    prepare_job(project_id, "ai_review")
    background_tasks.add_task(run_project_job, project_id, "ai_review", run_ai_review, project_id)
    return {"accepted": True, "project_id": project_id}


@app.post("/api/projects/{project_id}/render", status_code=202)
def render(project_id: str, background_tasks: BackgroundTasks, variant: str = "clean") -> dict:
    try:
        project = read_project(project_id)
    except FileNotFoundError:
        raise HTTPException(404, "Projet introuvable.") from None
    if not project.get("files", {}).get("instrumental"):
        raise HTTPException(409, "L'instrumental n'est pas encore prêt.")
    quality = export_quality(project)
    if not quality["ready"]:
        raise HTTPException(409, "Export bloqué : " + " ".join(quality["blockers"]))
    if variant == "fidelity" and not project.get("files", {}).get("instrumental_fidelity"):
        raise HTTPException(409, "La version fidèle n'est pas encore prête.")
    prepare_job(project_id, "render", pending_variant=variant)
    background_tasks.add_task(run_project_job, project_id, "render", render_project, project_id, variant)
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
    prepare_job(project_id, "fidelity")
    background_tasks.add_task(run_project_job, project_id, "fidelity", generate_fidelity, project_id)
    return {"accepted": True, "project_id": project_id}
