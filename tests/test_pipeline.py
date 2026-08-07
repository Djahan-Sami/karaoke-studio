from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app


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
