from app.alignment_quality import analyze_alignment_quality, export_quality


def test_quality_preserves_an_existing_single_track_review() -> None:
    report = analyze_alignment_quality([{
        "text": "ligne trouvée",
        "start": 1.0,
        "end": 2.0,
        "words": [{"text": "ligne", "start": 1.0, "end": 1.4, "score": 0.8}],
        "timing_status": "review",
        "timing_issues": ["Une seule piste audio confirme ce passage"],
    }])
    assert report["status"] == "review"
    assert report["review_count"] == 1
    assert report["lines"][0]["issues"] == ["Une seule piste audio confirme ce passage"]


def test_quality_flags_stretched_lyrics() -> None:
    words = [
        {"text": f"mot{i}", "start": float(i), "end": float(i) + 0.2, "score": 0.7}
        for i in range(9)
    ]
    words[-1]["end"] = 24.0
    report = analyze_alignment_quality([{
        "text": "une ligne beaucoup trop étirée dans le temps",
        "start": 0.0,
        "end": 24.0,
        "words": words,
    }])
    assert report["status"] == "review"
    assert "Paroles anormalement étirées" in report["lines"][0]["issues"]
    assert "Un mot dépasse trois secondes" in report["lines"][0]["issues"]


def test_quality_rejects_overlap_and_missing_words() -> None:
    report = analyze_alignment_quality([
        {"text": "première", "start": 1.0, "end": 3.0, "words": []},
        {"text": "deuxième", "start": 2.5, "end": 4.0, "words": []},
    ])
    assert report["status"] == "unreliable"
    assert report["unreliable_count"] == 2
    assert "Chevauche la ligne précédente" in report["lines"][1]["issues"]


def test_quality_accepts_consistent_timing() -> None:
    report = analyze_alignment_quality([{
        "text": "bonjour le monde",
        "start": 1.0,
        "end": 2.5,
        "words": [
            {"text": "bonjour", "start": 1.0, "end": 1.5, "score": 0.8},
            {"text": "le", "start": 1.6, "end": 1.8, "score": 0.7},
            {"text": "monde", "start": 1.9, "end": 2.5, "score": 0.9},
        ],
    }])
    assert report["status"] == "reliable"


def test_export_is_blocked_when_even_one_line_needs_review() -> None:
    project = {
        "lyrics_match": {"status": "review"},
        "lyrics": [{
            "text": "ligne incertaine",
            "start": 1.0,
            "end": 2.0,
            "words": [{"text": "ligne", "start": 1.0, "end": 1.4, "score": 0.8}],
            "timing_status": "review",
        }],
        "separation_engine": "demucs-htdemucs",
    }
    quality = export_quality(project)
    assert quality["ready"] is False
    assert any("vérification" in blocker for blocker in quality["blockers"])


def test_manual_validation_never_allows_overlapping_lines() -> None:
    project = {
        "lyrics_match": {"status": "manual_validated"},
        "timing_validation": {"status": "validated"},
        "lyrics": [
            {"text": "une", "start": 1.0, "end": 3.0, "words": []},
            {"text": "deux", "start": 2.0, "end": 4.0, "words": []},
        ],
    }
    quality = export_quality(project)
    assert quality["ready"] is False
    assert any("chevauche" in blocker for blocker in quality["blockers"])


def test_preview_separation_can_never_be_exported() -> None:
    project = {
        "lyrics_match": {"status": "manual_validated"},
        "timing_validation": {"status": "validated"},
        "lyrics": [{"text": "ligne", "start": 1.0, "end": 2.0, "words": []}],
        "separation_engine": "ffmpeg-preview",
    }
    quality = export_quality(project)
    assert quality["ready"] is False
    assert any("mode de secours" in blocker for blocker in quality["blockers"])
