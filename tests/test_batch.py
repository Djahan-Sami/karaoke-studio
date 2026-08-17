from __future__ import annotations

import app.batch as batch


def test_batch_continues_after_one_song_fails_and_exports_the_next(monkeypatch) -> None:
    projects = {
        "first": {"id": "first", "status": "queued", "message": "", "batch_status": "queued"},
        "second": {
            "id": "second",
            "status": "queued",
            "message": "",
            "batch_status": "queued",
            "lyrics_match": {"status": "matched"},
            "lyrics": [{
                "text": "ligne fiable", "start": 1.0, "end": 2.0,
                "words": [{"text": "ligne", "start": 1.0, "end": 1.5, "score": 0.8}],
            }],
        },
    }
    events: list[str] = []

    monkeypatch.setattr(batch, "read_project", lambda project_id: projects[project_id])
    monkeypatch.setattr(batch, "write_project", lambda project: projects[project["id"]].update(project))

    def fake_import(project_id: str, _url: str) -> None:
        events.append(f"import:{project_id}")
        projects[project_id]["status"] = "error" if project_id == "first" else "ready"

    def fake_render(project_id: str, _variant: str) -> None:
        events.append(f"render:{project_id}")
        projects[project_id]["output_url"] = f"/outputs/{project_id}.mp4"
        projects[project_id]["status"] = "ready"

    monkeypatch.setattr(batch, "import_youtube_source", fake_import)
    monkeypatch.setattr(batch, "render_project", fake_render)

    batch.process_youtube_batch([
        {"project_id": "first", "url": "https://youtu.be/first"},
        {"project_id": "second", "url": "https://youtu.be/second"},
    ])

    assert events == ["import:first", "import:second", "render:second"]
    assert projects["first"]["batch_status"] == "error"
    assert projects["second"]["batch_status"] == "completed"


def test_persisted_batch_only_resumes_unfinished_projects(monkeypatch) -> None:
    projects = {
        "done": {"id": "done", "output_url": "/outputs/done.mp4", "batch_status": "completed"},
        "waiting": {"id": "waiting", "batch_status": "queued"},
    }
    resumed: list[list[dict[str, str]]] = []
    monkeypatch.setattr(batch, "read_batch", lambda _batch_id: {
        "id": "saved-batch",
        "jobs": [
            {"project_id": "done", "url": "https://youtu.be/done"},
            {"project_id": "waiting", "url": "https://youtu.be/waiting"},
        ],
    })
    monkeypatch.setattr(batch, "read_project", lambda project_id: projects[project_id])
    monkeypatch.setattr(batch, "process_youtube_batch", resumed.append)

    batch.process_persisted_batch("saved-batch")

    assert resumed == [[{"project_id": "waiting", "url": "https://youtu.be/waiting"}]]
