from pathlib import Path

import pytest
from fastapi import BackgroundTasks, HTTPException
from fastapi.testclient import TestClient

from app.main import app, render
from app.url_import import validate_youtube_url


def test_health() -> None:
    response = TestClient(app).get("/api/health")
    assert response.status_code == 200
    assert response.json()["ffmpeg"] is True


def test_rejects_non_audio_upload() -> None:
    response = TestClient(app).post(
        "/api/projects",
        files={"audio": ("notes.txt", b"not audio", "text/plain")},
        data={"title": "Invalid", "language": "fr"},
    )
    assert response.status_code == 415


def test_homepage_is_available() -> None:
    response = TestClient(app).get("/")
    assert response.status_code == 200
    assert "Karaoké Studio" in response.text


def test_url_import_requires_rights_confirmation() -> None:
    response = TestClient(app).post(
        "/api/projects/from-url",
        json={"url": "https://youtu.be/example", "rights_confirmed": False},
    )
    assert response.status_code == 400


def test_url_import_rejects_non_youtube_hosts() -> None:
    response = TestClient(app).post(
        "/api/projects/from-url",
        json={"url": "https://example.com/song", "rights_confirmed": True},
    )
    assert response.status_code == 422


def test_youtube_url_validation() -> None:
    assert validate_youtube_url("https://www.youtube.com/watch?v=example") == (
        "https://www.youtube.com/watch?v=example"
    )


def test_render_is_blocked_when_lyrics_do_not_match_version(monkeypatch) -> None:
    monkeypatch.setattr("app.main.read_project", lambda _project_id: {
        "id": "live",
        "files": {"instrumental": "instrumental.wav"},
        "lyrics_match": {"status": "version_mismatch"},
    })
    with pytest.raises(HTTPException) as error:
        render("live", BackgroundTasks())
    assert error.value.status_code == 409
