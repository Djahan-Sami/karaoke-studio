from __future__ import annotations

import app.store as store


def test_batch_is_persisted_and_can_be_reloaded(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(store, "BATCHES_DIR", tmp_path)
    batch = {
        "id": "batch-id",
        "project_ids": ["one", "two"],
        "jobs": [
            {"project_id": "one", "url": "https://youtu.be/one"},
            {"project_id": "two", "url": "https://youtu.be/two"},
        ],
        "created_at": store.now_iso(),
    }

    store.write_batch(batch)

    reloaded = store.read_batch("batch-id")
    assert reloaded["project_ids"] == ["one", "two"]
    assert reloaded["jobs"][1]["url"] == "https://youtu.be/two"
    assert reloaded["updated_at"]
    assert [item["id"] for item in store.list_batches()] == ["batch-id"]


def test_project_write_retries_transient_windows_lock(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path)
    real_replace = store.os.replace
    attempts = 0

    def flaky_replace(source, target):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise PermissionError("temporarily locked")
        real_replace(source, target)

    monkeypatch.setattr(store.os, "replace", flaky_replace)
    monkeypatch.setattr(store.time, "sleep", lambda _seconds: None)
    project = {"id": "song-id", "title": "Titre"}

    store.write_project(project)

    assert attempts == 3
    assert store.read_project("song-id")["title"] == "Titre"
    assert not list((tmp_path / "song-id").glob("project-*.json"))
