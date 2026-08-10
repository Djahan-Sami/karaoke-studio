from __future__ import annotations

from statistics import mean
from typing import Any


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
