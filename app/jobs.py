from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from .store import PROJECTS_DIR, project_dir, read_project, write_project


_HEAVY_LOCK = threading.RLock()
_ACTIVE_LOCK = threading.Lock()
_ACTIVE_JOBS: set[str] = set()
_STARTED_JOBS: set[str] = set()
_CANCEL_REQUESTED: set[str] = set()
CANCELLED_MESSAGE = "Traitement annulé. Vous pouvez le relancer depuis vos projets récents."


class Cancelled(Exception):
    """Raised at the next pipeline step once the user cancelled a running song."""

    def __init__(self) -> None:
        super().__init__(CANCELLED_MESSAGE)


def raise_if_cancelled(project_id: str | None) -> None:
    # shortcut: checked between steps only, so Demucs/WhisperX finish their current step; kill the subprocess if users need an instant stop.
    if project_id in _CANCEL_REQUESTED:
        raise Cancelled()


@contextmanager
def heavy_processing_lock() -> Iterator[None]:
    """Serialize model-heavy work across batches and standalone projects."""
    with _HEAVY_LOCK:
        yield


def prepare_job(project_id: str, action: str, **details: Any) -> None:
    project = read_project(project_id)
    project["pending_action"] = action
    project.update(details)
    write_project(project)


def run_project_job(
    project_id: str,
    action: str,
    function: Callable[..., Any],
    *args: Any,
) -> None:
    key = f"{project_id}:{action}"
    with _ACTIVE_LOCK:
        if key in _ACTIVE_JOBS:
            return
        _ACTIVE_JOBS.add(key)
    try:
        with heavy_processing_lock():
            with _ACTIVE_LOCK:
                # The user may have cancelled this job while it waited for its turn.
                project = read_project(project_id)
                if project.get("status") == "error" and project.get("error") == Cancelled.__name__:
                    return
                _STARTED_JOBS.add(key)
            function(*args)
    finally:
        try:
            project = read_project(project_id)
            if project.get("pending_action") == action:
                project.pop("pending_action", None)
                project.pop("pending_variant", None)
                write_project(project)
        except FileNotFoundError:
            pass
        with _ACTIVE_LOCK:
            _ACTIVE_JOBS.discard(key)
            _STARTED_JOBS.discard(key)
            _CANCEL_REQUESTED.discard(project_id)


def cancel_job(project_id: str) -> str:
    """Cancel a standalone import or processing job.

    Returns "cancelled" when it was still waiting, "stopping" when it is running
    and will stop at its next step, or "" when there is nothing to cancel.
    """
    with _ACTIVE_LOCK:
        project = read_project(project_id)
        status = project.get("status")
        if f"{project_id}:{project.get('pending_action')}" in _STARTED_JOBS:
            if status not in {"queued", "importing", "processing"}:
                return ""
            _CANCEL_REQUESTED.add(project_id)
            return "stopping"
        if status != "queued":
            return ""
        project.pop("pending_action", None)
        project.update({
            "status": "error",
            "stage": "error",
            "error": Cancelled.__name__,
            "message": CANCELLED_MESSAGE,
        })
        write_project(project)
        return "cancelled"


def _start_resumed_job(
    project_id: str,
    action: str,
    function: Callable[..., Any],
    *args: Any,
) -> None:
    threading.Thread(
        target=run_project_job,
        args=(project_id, action, function, *args),
        name=f"karaoke-{action}-{project_id[:8]}",
        daemon=True,
    ).start()


def resume_persisted_projects() -> None:
    """Resume safe standalone work that was persisted before an app shutdown."""
    from .ai_review import run_ai_review
    from .pipeline import generate_fidelity, process_project, render_project
    from .url_import import import_youtube_source

    for path in PROJECTS_DIR.glob("*/project.json"):
        project_id = path.parent.name
        try:
            project = read_project(project_id)
        except (FileNotFoundError, OSError, ValueError):
            continue
        action = str(project.get("pending_action") or "")
        if project.get("batch_id") and action != "ai_review":
            continue
        files = project.get("files") or {}
        folder = project_dir(project_id)
        if not action:
            if project.get("status") == "importing":
                action = "import"
            elif project.get("status") in {"queued", "processing"}:
                action = "process"
            elif project.get("status") == "rendering":
                action = "render"
            elif project.get("fidelity_status") == "processing":
                action = "fidelity"
            else:
                continue
            project["pending_action"] = action
            write_project(project)

        if action == "render" and files.get("instrumental"):
            _start_resumed_job(
                project_id,
                action,
                render_project,
                project_id,
                str(project.get("pending_variant") or "clean"),
            )
        elif action == "ai_review" and files.get("vocals"):
            _start_resumed_job(project_id, action, run_ai_review, project_id)
        elif action == "fidelity" and files.get("source"):
            _start_resumed_job(project_id, action, generate_fidelity, project_id)
        elif action in {"import", "process"}:
            source_name = str(files.get("source") or "")
            if source_name and (folder / source_name).exists():
                _start_resumed_job(project_id, action, process_project, project_id)
            elif project.get("source_url"):
                _start_resumed_job(
                    project_id,
                    "import",
                    import_youtube_source,
                    project_id,
                    str(project["source_url"]),
                )
            else:
                project.pop("pending_action", None)
                project.update({
                    "status": "error",
                    "stage": "error",
                    "message": "Le traitement interrompu ne peut pas reprendre car sa source audio est incomplète.",
                    "error": "MissingSource",
                })
                write_project(project)
