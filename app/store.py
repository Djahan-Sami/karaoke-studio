from __future__ import annotations

import json
import os
import tempfile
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
    fd, temporary = tempfile.mkstemp(prefix="project-", suffix=".json", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(project, handle, ensure_ascii=False, indent=2)
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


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
    fd, temporary = tempfile.mkstemp(prefix="batch-", suffix=".json", dir=BATCHES_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(batch, handle, ensure_ascii=False, indent=2)
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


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
