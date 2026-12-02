from fastapi.testclient import TestClient

from app import jobs, pipeline, store
from app.main import app


def _queued_project(monkeypatch, tmp_path, **fields) -> str:
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path)
    store.write_project({
        "id": "song-id",
        "title": "strip",
        "status": "queued",
        "stage": "import",
        "progress": 0,
        "pending_action": "import",
        "source_url": "https://www.youtube.com/watch?v=test",
        "files": {},
        **fields,
    })
    return "song-id"


def test_cancelled_waiting_job_never_runs(monkeypatch, tmp_path):
    project_id = _queued_project(monkeypatch, tmp_path)
    calls = []

    response = TestClient(app).post(f"/api/projects/{project_id}/cancel")
    jobs.run_project_job(project_id, "import", lambda: calls.append("ran"))

    assert response.json()["status"] == "cancelled"
    assert calls == []
    project = store.read_project(project_id)
    assert project["status"] == "error"
    assert project["error"] == "Cancelled"
    assert "pending_action" not in project


def test_running_song_stops_at_its_next_step(monkeypatch, tmp_path):
    project_id = _queued_project(
        monkeypatch, tmp_path, pending_action="process", files={"source": "source.m4a"},
    )
    client = TestClient(app)
    responses = []

    def probe_then_cancel(_path):
        responses.append(client.post(f"/api/projects/{project_id}/cancel").json()["status"])
        return {}

    monkeypatch.setattr(pipeline, "probe_audio", probe_then_cancel)
    jobs.run_project_job(project_id, "process", pipeline.process_project, project_id)

    assert responses == ["stopping"]
    project = store.read_project(project_id)
    assert project["status"] == "error"
    assert project["error"] == "Cancelled"
    assert "vocals" not in project["files"]
    assert project_id not in jobs._CANCEL_REQUESTED


def test_finished_song_cannot_be_cancelled(monkeypatch, tmp_path):
    project_id = _queued_project(monkeypatch, tmp_path, status="ready", pending_action=None)

    response = TestClient(app).post(f"/api/projects/{project_id}/cancel")

    assert response.status_code == 409
    assert store.read_project(project_id)["status"] == "ready"
