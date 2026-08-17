from __future__ import annotations

import re
import shutil
from pathlib import Path
from urllib.parse import quote, unquote, urlparse


INVALID_WINDOWS_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_path_component(value: str, fallback: str = "Karaoké") -> str:
    cleaned = INVALID_WINDOWS_CHARS.sub(" ", value)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return (cleaned or fallback)[:100].rstrip(" .")


def song_export_label(project: dict) -> str:
    from .lyrics_online import song_identity

    track, artist = song_identity(project)
    track = safe_path_component(track or str(project.get("title") or "Chanson"), "Chanson")
    artist = safe_path_component(artist, "") if artist else ""
    if artist and not track.casefold().startswith(f"{artist.casefold()} - "):
        return safe_path_component(f"{artist} - {track}")
    return track


def export_destination(project: dict, variant: str, output_root: Path) -> tuple[Path, str]:
    output_root = output_root.resolve()
    stored = str((project.get("exports") or {}).get(variant) or "")
    if stored:
        target = (output_root / stored).resolve()
        if target == output_root or output_root not in target.parents:
            raise RuntimeError("Le chemin d’export enregistré est invalide.")
        target.parent.mkdir(parents=True, exist_ok=True)
        return target, target.relative_to(output_root).as_posix()

    label = song_export_label(project)
    folder = output_root / label
    folder.mkdir(parents=True, exist_ok=True)
    suffix = " - Karaoké (fidélité musicale)" if variant == "fidelity" else " - Karaoké"
    candidate = folder / f"{label}{suffix}.mp4"
    index = 2
    while candidate.exists():
        candidate = folder / f"{label}{suffix} ({index}).mp4"
        index += 1
    return candidate, candidate.relative_to(output_root).as_posix()


def output_url(relative_path: str) -> str:
    return f"/outputs/{quote(relative_path, safe='/')}"


def migrate_legacy_exports() -> int:
    from .store import OUTPUTS_DIR, PROJECTS_DIR, ROOT, read_project, write_project

    legacy_roots = {
        (PROJECTS_DIR.parent / "outputs").resolve(),
        (ROOT / "outputs").resolve(),
    }
    legacy_roots.discard(OUTPUTS_DIR.resolve())
    migrated = 0
    for folder in PROJECTS_DIR.iterdir():
        if not folder.is_dir() or not (folder / "project.json").exists():
            continue
        try:
            project = read_project(folder.name)
        except (FileNotFoundError, OSError, ValueError):
            continue
        if project.get("exports"):
            continue
        current_url = str(project.get("output_url") or "")
        filename = Path(unquote(urlparse(current_url).path)).name
        if not filename:
            continue
        source = next((root / filename for root in legacy_roots if (root / filename).is_file()), None)
        if source is None:
            continue
        variant = "fidelity" if "fidele" in filename.casefold() else "clean"
        target, relative = export_destination(project, variant, OUTPUTS_DIR)
        shutil.copy2(source, target)
        project.setdefault("exports", {})[variant] = relative
        project.setdefault("files", {})["video"] = target.name
        project["output_url"] = output_url(relative)
        write_project(project)
        migrated += 1
    return migrated
