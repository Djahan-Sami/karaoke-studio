from __future__ import annotations

import threading

from .alignment_quality import export_quality
from .jobs import heavy_processing_lock
from .pipeline import process_project, render_project
from .store import list_batches, project_dir, read_batch, read_project, write_project
from .url_import import import_youtube_source


_ACTIVE_LOCK = threading.Lock()
_ACTIVE_BATCHES: set[str] = set()


def _update_waiting_projects(jobs: list[dict[str, str]], current_index: int) -> None:
    for index, job in enumerate(jobs[current_index + 1 :], start=1):
        try:
            project = read_project(job["project_id"])
        except FileNotFoundError:
            continue
        project["queue_position"] = index
        project["batch_status"] = "queued"
        project["message"] = f"En attente — {index} chanson(s) avant celle-ci"
        write_project(project)


def process_youtube_batch(jobs: list[dict[str, str]]) -> None:
    """Process and render a batch sequentially to avoid competing AI jobs."""
    for index, job in enumerate(jobs):
        project_id = job["project_id"]
        try:
            project = read_project(project_id)
            project["queue_position"] = 0
            project["batch_status"] = "processing"
            project["message"] = "Démarrage de cette chanson"
            write_project(project)
            _update_waiting_projects(jobs, index)

            files = project.get("files") or {}
            folder = project_dir(project_id)
            if files.get("instrumental"):
                project["status"] = "ready"
                write_project(project)
            elif files.get("source") and (folder / str(files["source"])).exists():
                process_project(project_id)
            else:
                import_youtube_source(project_id, job["url"])
            project = read_project(project_id)
            if project.get("status") != "ready":
                project.pop("pending_action", None)
                project.pop("pending_variant", None)
                project["batch_status"] = "error"
                write_project(project)
                continue

            quality = export_quality(project)
            if not quality["ready"]:
                project.pop("pending_action", None)
                project.pop("pending_variant", None)
                project["batch_status"] = "needs_review"
                project["message"] = "Export suspendu : " + quality["blockers"][0]
                write_project(project)
                continue

            project["batch_status"] = "rendering"
            project["message"] = "Export automatique de la vidéo karaoké"
            write_project(project)
            render_project(project_id, "clean")
            project = read_project(project_id)
            project.pop("pending_action", None)
            project.pop("pending_variant", None)
            project["batch_status"] = "completed" if project.get("output_url") else "error"
            write_project(project)
        except Exception as exc:
            try:
                project = read_project(project_id)
                project.update({
                    "status": "error",
                    "stage": "error",
                    "batch_status": "error",
                    "message": str(exc),
                    "error": type(exc).__name__,
                })
                project.pop("pending_action", None)
                project.pop("pending_variant", None)
                write_project(project)
            except FileNotFoundError:
                pass


def _pending_jobs(batch: dict) -> list[dict[str, str]]:
    pending: list[dict[str, str]] = []
    for job in batch.get("jobs") or []:
        project_id = str(job.get("project_id") or "")
        url = str(job.get("url") or "")
        if not project_id or not url:
            continue
        try:
            project = read_project(project_id)
        except FileNotFoundError:
            continue
        if project.get("output_url"):
            continue
        if project.get("batch_status") in {"error", "needs_review", "completed"}:
            continue
        pending.append({"project_id": project_id, "url": url})
    return pending


def process_persisted_batch(batch_id: str) -> None:
    with _ACTIVE_LOCK:
        if batch_id in _ACTIVE_BATCHES:
            return
        _ACTIVE_BATCHES.add(batch_id)
    try:
        with heavy_processing_lock():
            batch = read_batch(batch_id)
            pending = _pending_jobs(batch)
            if pending:
                process_youtube_batch(pending)
    finally:
        with _ACTIVE_LOCK:
            _ACTIVE_BATCHES.discard(batch_id)


def resume_persisted_batches() -> None:
    for batch in list_batches():
        batch_id = str(batch.get("id") or "")
        for project_id in batch.get("project_ids") or []:
            try:
                project = read_project(str(project_id))
            except FileNotFoundError:
                continue
            changed = False
            if project.get("output_url") and project.get("batch_status") != "completed":
                project["batch_status"] = "completed"
                changed = True
            if project.get("batch_status") in {"completed", "error", "needs_review"}:
                if project.pop("pending_action", None) is not None:
                    changed = True
                if project.pop("pending_variant", None) is not None:
                    changed = True
            if changed:
                write_project(project)
        if not batch_id or not _pending_jobs(batch):
            continue
        worker = threading.Thread(
            target=process_persisted_batch,
            args=(batch_id,),
            name=f"karaoke-batch-{batch_id[:8]}",
            daemon=True,
        )
        worker.start()
