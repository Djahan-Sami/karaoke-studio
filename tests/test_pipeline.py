import json
import subprocess
from pathlib import Path

import pytest
from fastapi import BackgroundTasks, HTTPException
from fastapi.testclient import TestClient

from app.main import (
    LyricsPayload,
    UrlBatchPayload,
    UrlImportPayload,
    UrlSongPayload,
    app,
    create_project_from_url,
    create_projects_from_urls,
    get_batches,
    render,
    retry_batch_errors,
    update_lyrics,
)
from app.pipeline import process_project, render_project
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


def test_url_import_saves_manual_title_and_artist_as_lyrics_identity(tmp_path, monkeypatch) -> None:
    saved: dict = {}
    monkeypatch.setattr("app.main.project_dir", lambda _project_id: tmp_path / "project")
    monkeypatch.setattr("app.main.write_project", lambda project: saved.update(project))

    created = create_project_from_url(
        UrlImportPayload(
            url="https://youtu.be/example",
            title="La câge",
            artist="Huggo T.S.R",
            rights_confirmed=True,
        ),
        BackgroundTasks(),
    )

    assert created["lyrics_identity"] == {
        "track": "La câge",
        "artist": "Huggo T.S.R",
        "source": "manual",
    }
    assert created["source_url"] == "https://youtu.be/example"
    assert created["pending_action"] == "import"


def test_failed_demucs_never_falls_back_to_degraded_audio(tmp_path, monkeypatch) -> None:
    project = {
        "id": "quality-first",
        "language": "fr",
        "status": "queued",
        "files": {"source": "source.wav"},
    }
    (tmp_path / "source.wav").write_bytes(b"audio")
    monkeypatch.delenv("KARAOKE_ALLOW_PREVIEW_FALLBACK", raising=False)
    monkeypatch.setattr("app.pipeline.read_project", lambda _project_id: project)
    monkeypatch.setattr("app.pipeline.project_dir", lambda _project_id: tmp_path)
    monkeypatch.setattr("app.pipeline.write_project", lambda _project: None)
    monkeypatch.setattr("app.pipeline.probe_audio", lambda _source: {"duration": 10})
    monkeypatch.setattr("app.pipeline.importlib.util.find_spec", lambda _name: object())
    monkeypatch.setattr(
        "app.pipeline._separate_with_demucs",
        lambda *_args: (_ for _ in ()).throw(RuntimeError("model failure")),
    )
    monkeypatch.setattr(
        "app.pipeline._separate_preview",
        lambda *_args: (_ for _ in ()).throw(AssertionError("degraded fallback used")),
    )

    process_project(project["id"])

    assert project["status"] == "error"
    assert "éviter de produire un instrumental dégradé" in project["message"]


def test_online_lyrics_search_runs_even_when_transcription_is_empty(tmp_path, monkeypatch) -> None:
    project = {
        "id": "no-transcript",
        "title": "Titre",
        "language": "fr",
        "status": "queued",
        "files": {"source": "source.wav"},
    }
    source = tmp_path / "source.wav"
    vocals = tmp_path / "vocals.wav"
    instrumental = tmp_path / "instrumental.wav"
    source.write_bytes(b"audio")
    calls: list[str] = []
    monkeypatch.setattr("app.pipeline.read_project", lambda _project_id: project)
    monkeypatch.setattr("app.pipeline.project_dir", lambda _project_id: tmp_path)
    monkeypatch.setattr("app.pipeline.write_project", lambda _project: None)
    monkeypatch.setattr("app.pipeline.probe_audio", lambda _source: {"duration": 10})
    monkeypatch.setattr("app.pipeline.importlib.util.find_spec", lambda _name: object())
    monkeypatch.setattr("app.pipeline._separate_with_demucs", lambda *_args: (vocals, instrumental))
    monkeypatch.setattr("app.pipeline._transcribe", lambda *_args: [])
    monkeypatch.setattr("app.pipeline.write_subtitles", lambda *_args: (tmp_path / "lyrics.srt", tmp_path / "lyrics.ass"))

    def fake_improve(current):
        calls.append(current["id"])
        current["lyrics_match"] = {"status": "not_found"}
        return current

    monkeypatch.setattr("app.lyrics_online.improve_lyrics", fake_improve)
    process_project(project["id"])

    assert calls == ["no-transcript"]
    assert project["status"] == "ready"


def test_batch_import_creates_one_queued_project_per_song(tmp_path, monkeypatch) -> None:
    saved: dict[str, dict] = {}
    saved_batch: dict = {}
    monkeypatch.setattr("app.main.project_dir", lambda project_id: tmp_path / project_id)
    monkeypatch.setattr("app.main.write_project", lambda project: saved.update({project["id"]: dict(project)}))
    monkeypatch.setattr("app.main.read_project", lambda project_id: saved[project_id])
    monkeypatch.setattr("app.main.write_batch", lambda batch: saved_batch.update(batch))
    background = BackgroundTasks()

    result = create_projects_from_urls(
        UrlBatchPayload(
            songs=[
                UrlSongPayload(url="https://youtu.be/first", title="Première", artist="Artiste A"),
                UrlSongPayload(url="https://youtu.be/second", title="Deuxième", artist="Artiste B"),
            ],
            language="fr",
            rights_confirmed=True,
        ),
        background,
    )

    assert len(result["projects"]) == 2
    assert [project["queue_position"] for project in result["projects"]] == [1, 2]
    assert all(project["auto_render"] for project in result["projects"])
    assert result["projects"][0]["lyrics_identity"]["artist"] == "Artiste A"
    assert result["id"] == saved_batch["id"]
    assert saved_batch["project_ids"] == [project["id"] for project in result["projects"]]
    assert len(background.tasks) == 1


def test_batch_import_rejects_duplicate_links() -> None:
    with pytest.raises(HTTPException) as error:
        create_projects_from_urls(
            UrlBatchPayload(
                songs=[
                    UrlSongPayload(url="https://youtu.be/same"),
                    UrlSongPayload(url="https://youtu.be/same"),
                ],
                rights_confirmed=True,
            ),
            BackgroundTasks(),
        )
    assert error.value.status_code == 422


def test_home_lists_active_batches_with_progress(monkeypatch) -> None:
    monkeypatch.setattr("app.main.list_batches", lambda: [{
        "id": "active-batch",
        "project_ids": ["done", "working", "waiting"],
        "created_at": "2026-08-17T10:00:00+00:00",
    }])
    projects = {
        "done": {
            "id": "done", "title": "Terminée", "output_url": "/outputs/done.mp4",
            "batch_status": "completed", "files": {},
        },
        "working": {
            "id": "working", "title": "En cours", "progress": 42,
            "batch_status": "processing", "files": {},
        },
        "waiting": {
            "id": "waiting", "title": "En attente", "progress": 0,
            "batch_status": "queued", "files": {},
        },
    }
    monkeypatch.setattr("app.main.read_project", lambda project_id: projects[project_id])

    result = get_batches(active_only=True)

    assert len(result["batches"]) == 1
    batch = result["batches"][0]
    assert batch["status"] == "active"
    assert batch["completed"] == 1
    assert batch["active_title"] == "En cours"
    assert batch["active_progress"] == 42


def test_batch_with_only_errors_stays_visible(monkeypatch) -> None:
    monkeypatch.setattr("app.main.list_batches", lambda: [{
        "id": "failed-batch",
        "project_ids": ["failed"],
        "created_at": "2026-08-17T10:00:00+00:00",
    }])
    monkeypatch.setattr("app.main.read_project", lambda _project_id: {
        "id": "failed", "title": "Échec", "batch_status": "error", "files": {},
    })

    result = get_batches(active_only=True)

    assert result["batches"][0]["status"] == "attention"
    assert result["batches"][0]["errors"] == 1


def test_failed_batch_projects_can_be_retried(monkeypatch) -> None:
    project = {
        "id": "failed",
        "title": "Échec",
        "batch_status": "error",
        "status": "error",
        "source_url": "https://youtu.be/example",
        "files": {},
        "error": "DownloadError",
    }
    monkeypatch.setattr("app.main.read_batch", lambda _batch_id: {
        "id": "failed-batch", "project_ids": ["failed"],
    })
    monkeypatch.setattr("app.main.read_project", lambda _project_id: project)
    monkeypatch.setattr("app.main.write_project", lambda value: project.update(value))
    background_tasks = BackgroundTasks()

    result = retry_batch_errors("failed-batch", background_tasks)

    assert result["retried"] == 1
    assert project["batch_status"] == "queued"
    assert project["pending_action"] == "import"
    assert "error" not in project
    assert len(background_tasks.tasks) == 1


def test_batch_retry_waits_for_current_song(monkeypatch) -> None:
    projects = {
        "failed": {"id": "failed", "batch_status": "error", "source_url": "https://youtu.be/failed"},
        "working": {"id": "working", "batch_status": "processing"},
    }
    monkeypatch.setattr("app.main.read_batch", lambda _batch_id: {
        "id": "batch", "project_ids": ["failed", "working"],
    })
    monkeypatch.setattr("app.main.read_project", lambda project_id: projects[project_id])

    with pytest.raises(HTTPException) as error:
        retry_batch_errors("batch", BackgroundTasks())

    assert error.value.status_code == 409
    assert projects["failed"]["batch_status"] == "error"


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


def test_saving_does_not_silently_validate_blocked_timing(monkeypatch) -> None:
    project = {
        "id": "live",
        "lyrics": [{"text": "ancienne", "start": 1.0, "end": 2.0}],
        "lyrics_match": {"status": "version_mismatch", "applied": False},
        "lyrics_alignment_review": {"unmatched_lines": ["ligne"]},
    }
    monkeypatch.setattr("app.main.read_project", lambda _project_id: project)
    monkeypatch.setattr("app.main.write_project", lambda _project: None)
    monkeypatch.setattr("app.main.refresh_subtitles", lambda _project_id: project)
    result = update_lyrics("live", LyricsPayload(lines=[{"text": "corrigée", "start": 2.0, "end": 3.0}]))
    assert result["lyrics_match"]["status"] == "manual_review"
    assert "lyrics_alignment_review" in result


def test_explicit_manual_validation_unlocks_timing(monkeypatch) -> None:
    project = {
        "id": "live",
        "lyrics": [{"text": "ligne", "start": 1.0, "end": 2.0}],
        "lyrics_match": {"status": "version_mismatch", "applied": False},
        "lyrics_alignment_review": {"unmatched_lines": ["ligne"]},
    }
    monkeypatch.setattr("app.main.read_project", lambda _project_id: project)
    monkeypatch.setattr("app.main.write_project", lambda _project: None)
    monkeypatch.setattr("app.main.refresh_subtitles", lambda _project_id: project)
    result = update_lyrics(
        "live",
        LyricsPayload(lines=project["lyrics"], validate_timing=True),
    )
    assert result["lyrics_match"]["status"] == "manual_validated"
    assert result["lyrics_match"]["applied"] is True
    assert "lyrics_alignment_review" not in result


def test_video_is_published_only_after_complete_validation(tmp_path, monkeypatch) -> None:
    output_folder = tmp_path / "outputs"
    output_folder.mkdir()
    project = {
        "id": "project123456",
        "title": "Titre test",
        "status": "ready",
        "lyrics_match": {"status": "matched"},
        "lyrics": [{
            "text": "ligne fiable", "start": 1.0, "end": 2.0,
            "words": [{"text": "ligne", "start": 1.0, "end": 1.5, "score": 0.8}],
        }],
        "files": {
            "instrumental": "instrumental.wav",
            "video": "ancien.mp4",
        },
        "output_url": "/outputs/ancien.mp4",
    }
    ffmpeg_commands: list[list[str]] = []

    def fake_run(command: list[str], cwd=None):
        if command[0] == "ffmpeg":
            ffmpeg_commands.append(command)
            assert "output_url" not in project
            assert "video" not in project["files"]
            Path(command[-1]).write_bytes(b"complete mp4")
            return subprocess.CompletedProcess(command, 0, "", "")
        return subprocess.CompletedProcess(command, 0, json.dumps({
            "format": {"duration": "10.0"},
            "streams": [
                {"codec_type": "video", "codec_name": "h264"},
                {"codec_type": "audio", "codec_name": "aac"},
            ],
        }), "")

    monkeypatch.setattr("app.pipeline.OUTPUTS_DIR", output_folder)
    monkeypatch.setattr("app.pipeline.read_project", lambda _project_id: project)
    monkeypatch.setattr("app.pipeline.refresh_subtitles", lambda _project_id: project)
    monkeypatch.setattr("app.pipeline.project_dir", lambda _project_id: tmp_path)
    monkeypatch.setattr("app.pipeline.write_project", lambda _project: None)
    monkeypatch.setattr("app.pipeline._run", fake_run)

    render_project(project["id"])

    final = output_folder / "Titre test" / "Titre test - Karaoké.mp4"
    assert final.read_bytes() == b"complete mp4"
    assert not list(output_folder.rglob("*.partial.mp4"))
    assert project["output_url"] == "/outputs/Titre%20test/Titre%20test%20-%20Karaok%C3%A9.mp4"
    assert project["exports"]["clean"] == "Titre test/Titre test - Karaoké.mp4"
    assert "+faststart" in ffmpeg_commands[0]
