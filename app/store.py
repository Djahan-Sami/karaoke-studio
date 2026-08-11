from __future__ import annotations

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
PROJECTS_DIR = Path(os.getenv("KARAOKE_PROJECTS_DIR", ROOT / "work" / "projects"))
OUTPUTS_DIR = Path(os.getenv("KARAOKE_OUTPUTS_DIR", ROOT / "outputs"))
PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)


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


def public_project(project: dict[str, Any]) -> dict[str, Any]:
    result = dict(project)
    from .lyrics_online import suggested_lyrics_sources

    result["lyrics_sources"] = suggested_lyrics_sources(project)
    result["media"] = {
        key: f"/media/{project['id']}/{value}"
        for key, value in project.get("files", {}).items()
        if value
    }
    return result
