from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
PROJECTS_DIR = Path(os.getenv("KARAOKE_PROJECTS_DIR", ROOT / "work" / "projects"))
OUTPUTS_DIR = Path(os.getenv("KARAOKE_OUTPUTS_DIR", ROOT / "Exports"))
BATCHES_DIR = Path(os.getenv("KARAOKE_BATCHES_DIR", PROJECTS_DIR.parent / "batches"))
PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
BATCHES_DIR.mkdir(parents=True, exist_ok=True)

_WRITE_LOCKS_GUARD = threading.Lock()
_WRITE_LOCKS: dict[str, threading.Lock] = {}


def _write_lock(path: Path) -> threading.Lock:
    key = os.path.normcase(str(path.resolve()))
    with _WRITE_LOCKS_GUARD:
        return _WRITE_LOCKS.setdefault(key, threading.Lock())


def _atomic_write_json(target: Path, payload: dict[str, Any], prefix: str) -> None:
    """Write JSON atomically and tolerate short-lived Windows file locks."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with _write_lock(target):
        fd, temporary = tempfile.mkstemp(prefix=prefix, suffix=".json", dir=target.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            for attempt in range(8):
                try:
                    os.replace(temporary, target)
                    return
                except PermissionError:
                    if attempt == 7:
                        raise
                    time.sleep(0.025 * (attempt + 1))
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


def project_dir(project_id: str) -> Path:
    return PROJECTS_DIR / project_id


def project_file(project_id: str) -> Path:
    return project_dir(project_id) / "project.json"


def read_project(project_id: str) -> dict[str, Any]:
    path = project_file(project_id)
    if not path.exists():
        raise FileNotFoundError(project_id)
    return json.loads(path.read_text(encoding="utf-8"))


def write_project(project: dict[str, Any]) -> None:
    folder = project_dir(project["id"])
    folder.mkdir(parents=True, exist_ok=True)
    project["updated_at"] = now_iso()
    target = folder / "project.json"
    _atomic_write_json(target, project, "project-")


def batch_file(batch_id: str) -> Path:
    return BATCHES_DIR / f"{batch_id}.json"


def read_batch(batch_id: str) -> dict[str, Any]:
    path = batch_file(batch_id)
    if not path.exists():
        raise FileNotFoundError(batch_id)
    return json.loads(path.read_text(encoding="utf-8"))


def write_batch(batch: dict[str, Any]) -> None:
    batch["updated_at"] = now_iso()
    target = batch_file(batch["id"])
    _atomic_write_json(target, batch, "batch-")


def list_batches() -> list[dict[str, Any]]:
    batches: list[dict[str, Any]] = []
    for path in BATCHES_DIR.glob("*.json"):
        try:
            batches.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    return batches


def list_projects() -> list[dict[str, Any]]:
    projects: list[dict[str, Any]] = []
    for path in PROJECTS_DIR.glob("*/project.json"):
        try:
            projects.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    return projects


def public_project(project: dict[str, Any]) -> dict[str, Any]:
    result = dict(project)
    # Full provider transcripts are internal alignment evidence.  Keeping them
    # out of the browser payload avoids large responses and accidental display.
    result.pop("_ai_transcript_text", None)
    result.pop("_ai_timed_transcription", None)
    from .alignment_quality import export_quality
    from .lyrics_online import suggested_lyrics_sources

    result["export_quality"] = export_quality(project)
    result["lyrics_sources"] = suggested_lyrics_sources(project)
    result["media"] = {
        key: f"/media/{project['id']}/{value}"
        for key, value in project.get("files", {}).items()
        if value
    }
    return result
