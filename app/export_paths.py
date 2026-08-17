from __future__ import annotations

import os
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


def copy_export_audio(
    project: dict,
    output_root: Path,
    variants: set[str] | None = None,
) -> dict[str, str]:
    from .store import project_dir

    output_root = output_root.resolve()
    label = song_export_label(project)
    files = project.get("files") or {}
    exports = project.get("exports") or {}
    audio_exports: dict[str, str] = {}
    definitions = {
        "clean": (
            ("instrumental", "Instrumental"),
            ("vocals", "Voix isolée"),
        ),
        "fidelity": (
            ("instrumental_fidelity", "Instrumental (fidélité musicale)"),
            ("vocals_fidelity", "Voix isolée (fidélité musicale)"),
        ),
    }
    for variant, stem_definitions in definitions.items():
        if variants is not None and variant not in variants:
            continue
        relative_video = str(exports.get(variant) or "")
        if not relative_video:
            continue
        video = (output_root / relative_video).resolve()
        if video == output_root or output_root not in video.parents:
            raise RuntimeError("Le chemin d’export enregistré est invalide.")
        expected_video_stem = f"{label} - Karaoké"
        if variant == "fidelity":
            expected_video_stem += " (fidélité musicale)"
        copy_marker = video.stem[len(expected_video_stem):] if video.stem.startswith(expected_video_stem) else ""
        video.parent.mkdir(parents=True, exist_ok=True)

        for file_key, display_name in stem_definitions:
            source_name = str(files.get(file_key) or "")
            if not source_name:
                continue
            source = project_dir(str(project["id"])) / source_name
            if not source.is_file():
                continue
            extension = source.suffix.lower() or ".wav"
            target = video.parent / f"{label} - {display_name}{copy_marker}{extension}"
            if not (
                target.is_file()
                and target.stat().st_size == source.stat().st_size
                and target.stat().st_mtime_ns >= source.stat().st_mtime_ns
            ):
                partial = target.with_name(f".{target.name}.partial")
                try:
                    shutil.copy2(source, partial)
                    os.replace(partial, target)
                finally:
                    partial.unlink(missing_ok=True)
            audio_exports[f"{variant}_{file_key}"] = target.relative_to(output_root).as_posix()
    return audio_exports


def sync_existing_export_audio() -> int:
    from .store import OUTPUTS_DIR, PROJECTS_DIR, read_project, write_project

    synchronized = 0
    for folder in PROJECTS_DIR.iterdir():
        if not folder.is_dir() or not (folder / "project.json").exists():
            continue
        try:
            project = read_project(folder.name)
            if not project.get("exports"):
                continue
            audio_exports = copy_export_audio(project, OUTPUTS_DIR)
            if audio_exports and project.get("export_audio") != audio_exports:
                project["export_audio"] = audio_exports
                write_project(project)
                synchronized += 1
        except (FileNotFoundError, OSError, RuntimeError, ValueError):
            continue
    return synchronized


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
