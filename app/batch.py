from __future__ import annotations

from .pipeline import render_project
from .store import read_project, write_project
from .url_import import import_youtube_source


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

            import_youtube_source(project_id, job["url"])
            project = read_project(project_id)
            if project.get("status") != "ready":
                project["batch_status"] = "error"
                write_project(project)
                continue

            timing_status = (project.get("lyrics_match") or {}).get("status")
            if timing_status in {"version_mismatch", "alignment_failed"}:
                project["batch_status"] = "needs_review"
                project["message"] = "Paroles à vérifier avant l’export vidéo"
                write_project(project)
                continue

            project["batch_status"] = "rendering"
            project["message"] = "Export automatique de la vidéo karaoké"
            write_project(project)
            render_project(project_id, "clean")
            project = read_project(project_id)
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
                write_project(project)
            except FileNotFoundError:
                pass
