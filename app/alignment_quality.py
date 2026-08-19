from __future__ import annotations

from statistics import mean
from typing import Any


def _review_guidance(issues: list[str], status: str) -> tuple[str, str]:
    joined = " ".join(issues)
    if "Ligne non retrouvée" in joined:
        return (
            "Passage non retrouvé dans la voix",
            "Vérifiez le texte de cette version, puis placez le début et la fin de la ligne.",
        )
    if "Chevauche" in joined:
        return (
            "Deux phrases se chevauchent",
            "Corrigez la fin de la phrase précédente ou le début de celle-ci.",
        )
    if "Durée de ligne invalide" in joined:
        return (
            "Début et fin incohérents",
            "La fin doit être placée après le début de la phrase.",
        )
    if "Aucun timing mot à mot" in joined:
        return (
            "Surlignage mot à mot indisponible",
            "Écoutez cette phrase et vérifiez au minimum son début et sa fin.",
        )
    if "Une seule piste audio" in joined:
        return (
            "Repère acoustique à confirmer",
            "Écoutez le passage : le mix et la voix isolée n’ont pas confirmé exactement le même repère.",
        )
    if "Courte répétition" in joined or "Phrase répétée" in joined:
        return (
            "Répétition synchronisée automatiquement",
            "Écoutez cette occurrence : elle a été replacée grâce aux refrains voisins et aux mots entendus.",
        )
    if "Signal acoustique faible" in joined:
        return (
            "Voix difficile à distinguer",
            "Écoutez le passage, particulièrement si la voix est couverte par les instruments ou les chœurs.",
        )
    if "étirées" in joined or "trois secondes" in joined:
        return (
            "Un mot semble durer trop longtemps",
            "Vérifiez surtout la fin de la phrase et le dernier mot.",
        )
    if "comprimées" in joined:
        return (
            "Trop de mots dans un intervalle court",
            "Vérifiez le début et la fin de cette phrase.",
        )
    return (
        "Timing à corriger" if status == "unreliable" else "Timing à écouter",
        "Écoutez ce passage et ajustez son début ou sa fin si nécessaire.",
    )


def analyze_alignment_quality(lines: list[dict[str, Any]]) -> dict[str, Any]:
    """Detect suspicious timing without pretending to measure absolute accuracy."""
    reports: list[dict[str, Any]] = []
    previous_end = 0.0

    for index, line in enumerate(lines):
        text = str(line.get("text") or "").strip()
        start = float(line.get("start") or 0)
        end = float(line.get("end") or start)
        words = line.get("words") or []
        duration = max(0.0, end - start)
        issues: list[str] = list(line.get("timing_issues") or [])
        severity = str(line.get("timing_status") or "reliable")
        if severity not in {"reliable", "review", "unreliable"}:
            severity = "reliable"

        if not words:
            issues.append("Aucun timing mot à mot")
            severity = "unreliable"
        if index and start < previous_end - 0.03:
            issues.append("Chevauche la ligne précédente")
            severity = "unreliable"
        if end <= start:
            issues.append("Durée de ligne invalide")
            severity = "unreliable"

        if words:
            word_scores = [float(word.get("score") or 0) for word in words]
            word_durations = [
                max(0.0, float(word.get("end") or 0) - float(word.get("start") or 0))
                for word in words
            ]
            rate = len(words) / max(0.1, duration)
            if mean(word_scores) < 0.28:
                issues.append("Signal acoustique faible")
                severity = "review" if severity == "reliable" else severity
            if len(words) >= 5 and rate < 0.55:
                issues.append("Paroles anormalement étirées")
                severity = "review" if severity == "reliable" else severity
            if rate > 7.0:
                issues.append("Paroles anormalement comprimées")
                severity = "review" if severity == "reliable" else severity
            if max(word_durations, default=0) > 3.0:
                issues.append("Un mot dépasse trois secondes")
                severity = "review" if severity == "reliable" else severity
            if any(
                float(word.get("start") or 0) < start - 0.05
                or float(word.get("end") or 0) > end + 0.05
                for word in words
            ):
                issues.append("Un mot sort des limites de sa ligne")
                severity = "unreliable"

        reports.append({
            "index": index,
            "text": text,
            "status": severity,
            "issues": issues,
        })
        previous_end = max(previous_end, end)

    review_count = sum(report["status"] == "review" for report in reports)
    unreliable_count = sum(report["status"] == "unreliable" for report in reports)
    if unreliable_count:
        status = "unreliable"
    elif review_count:
        status = "review"
    else:
        status = "reliable"
    return {
        "status": status,
        "review_count": review_count,
        "unreliable_count": unreliable_count,
        "line_count": len(reports),
        "lines": reports,
    }


def export_quality(project: dict[str, Any]) -> dict[str, Any]:
    """Return the single, conservative quality decision used by every export path.

    This deliberately measures whether an export is safe, not whether the project
    is editable.  A project with uncertain timings remains usable in the editor,
    but must never become an automatic MP4 silently.
    """
    lines = list(project.get("lyrics") or [])
    timing = analyze_alignment_quality(lines)
    blockers: list[str] = []
    manual_validation = (project.get("timing_validation") or {}).get("status") == "validated"

    if not lines:
        blockers.append("Aucune parole n’est disponible.")

    # These structural errors cannot be waived: they make the subtitle sequence
    # objectively inconsistent even if somebody has listened to the song.
    previous_end = 0.0
    invalid_count = 0
    overlap_count = 0
    for index, line in enumerate(lines):
        start = float(line.get("start") or 0)
        end = float(line.get("end") or start)
        if start < 0 or end <= start:
            invalid_count += 1
        if index and start < previous_end - 0.03:
            overlap_count += 1
        previous_end = max(previous_end, end)
    if invalid_count:
        blockers.append(f"{invalid_count} ligne(s) ont une durée invalide.")
    if overlap_count:
        blockers.append(f"{overlap_count} ligne(s) chevauchent la précédente.")

    match = project.get("lyrics_match") or {}
    match_status = str(match.get("status") or "")
    if match_status in {"version_mismatch", "alignment_failed", "low_confidence", "not_found", "error"}:
        blockers.append("Les paroles n’ont pas été synchronisées de façon fiable avec cet audio.")
    elif match_status not in {"matched", "manual_validated"} and not manual_validation:
        blockers.append("Les paroles et leurs timings n’ont pas encore été validés.")

    if not manual_validation:
        if timing["unreliable_count"]:
            blockers.append(
                f"{timing['unreliable_count']} ligne(s) ont un timing non fiable."
            )
        if timing["review_count"]:
            blockers.append(
                f"{timing['review_count']} ligne(s) demandent encore une vérification."
            )

    if project.get("separation_engine") == "ffmpeg-preview":
        blockers.append("L’instrumental provient du mode de secours et non de la séparation IA haute qualité.")

    # Keep the payload concise and deterministic for the API and the interface.
    blockers = list(dict.fromkeys(blockers))
    word_lines = sum(bool(line.get("words")) for line in lines)
    review_items: list[dict[str, Any]] = []
    for report in timing["lines"]:
        if report["status"] == "reliable":
            continue
        line_index = int(report["index"])
        line = lines[line_index]
        reason, action = _review_guidance(list(report["issues"]), str(report["status"]))
        review_items.append({
            "index": line_index,
            "line_number": line_index + 1,
            "text": report["text"],
            "status": report["status"],
            "reason": reason,
            "action": action,
            "issues": report["issues"],
            "section": line.get("section"),
            "section_repeat": line.get("section_repeat"),
            "section_repeat_count": line.get("section_repeat_count"),
        })
    return {
        "ready": not blockers,
        "blockers": blockers,
        "timing": {key: value for key, value in timing.items() if key != "lines"},
        "word_timing_coverage": round(word_lines / len(lines), 3) if lines else 0.0,
        "manual_validation": manual_validation,
        "manual_validation_allowed": bool(lines) and not invalid_count and not overlap_count,
        "review_items": review_items,
    }
