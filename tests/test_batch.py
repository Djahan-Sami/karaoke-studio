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
