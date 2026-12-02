from __future__ import annotations

import sys
from types import SimpleNamespace

import app.url_import as url_import
from app import jobs


def test_youtube_json3_is_kept_as_timing_hints() -> None:
    lines = url_import.parse_youtube_json3({
        "events": [{
            "tStartMs": 1000,
            "dDurationMs": 2000,
            "segs": [
                {"utf8": "bonjour"},
                {"utf8": " le", "tOffsetMs": 500},
                {"utf8": " monde", "tOffsetMs": 900},
            ],
        }],
    })
    assert lines[0]["text"] == "bonjour le monde"
    assert [word["start"] for word in lines[0]["words"]] == [1.0, 1.5, 1.9]
    assert lines[0]["words"][-1]["end"] == 2.48


def test_import_downloads_one_source_then_starts_pipeline(tmp_path, monkeypatch) -> None:
    project = {
        "id": "project-id",
        "title": "Import YouTube",
        "title_is_custom": False,
        "status": "queued",
        "stage": "import",
        "progress": 0,
        "message": "En attente",
        "files": {},
    }
    pipeline_calls: list[str] = []

    class FakeYoutubeDL:
        def __init__(self, options) -> None:
            self.options = options

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        def extract_info(self, _url: str, download: bool) -> dict:
            assert download is True
            (tmp_path / "source.webm").write_bytes(b"fake audio")
            return {
                "id": "video-id",
                "title": "Titre détecté",
                "uploader": "Artiste",
                "duration": 180,
                "webpage_url": "https://youtu.be/video-id",
            }

    monkeypatch.setitem(sys.modules, "yt_dlp", SimpleNamespace(YoutubeDL=FakeYoutubeDL))
    monkeypatch.setattr(url_import, "project_dir", lambda _project_id: tmp_path)
    monkeypatch.setattr(url_import, "read_project", lambda _project_id: project)
    monkeypatch.setattr(url_import, "write_project", lambda updated: project.update(updated))
    monkeypatch.setattr(url_import, "process_project", pipeline_calls.append)

    url_import.import_youtube_source("project-id", "https://youtu.be/video-id")

    assert project["files"]["source"] == "source.webm"
    assert project["title"] == "Titre détecté"
    assert project["import_method"] == "yt-dlp"
    assert project["source_url"] == "https://youtu.be/video-id"
    assert project["youtube_download_strategy"] == "default"
    assert pipeline_calls == ["project-id"]


def test_cancelled_download_stops_without_retrying(tmp_path, monkeypatch) -> None:
    project = {"id": "project-id", "status": "importing", "files": {}}
    attempts: list[dict] = []

    class FakeYoutubeDL:
        def __init__(self, options) -> None:
            attempts.append(options)
            self.options = options

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        def extract_info(self, _url: str, download: bool) -> dict:
            self.options["progress_hooks"][0]({"status": "downloading"})
            raise AssertionError("the progress hook should have stopped the download")

    monkeypatch.setitem(sys.modules, "yt_dlp", SimpleNamespace(YoutubeDL=FakeYoutubeDL))
    monkeypatch.setattr(jobs, "_CANCEL_REQUESTED", {"project-id"})
    monkeypatch.setattr(url_import, "project_dir", lambda _project_id: tmp_path)
    monkeypatch.setattr(url_import, "read_project", lambda _project_id: project)
    monkeypatch.setattr(url_import, "write_project", lambda updated: project.update(updated))
    monkeypatch.setattr(url_import, "process_project", lambda _project_id: attempts.append({}))

    url_import.import_youtube_source("project-id", "https://youtu.be/video-id")

    assert len(attempts) == 1
    assert project["status"] == "error"
    assert project["error"] == "Cancelled"


def test_import_retries_a_403_with_an_alternate_youtube_client(tmp_path, monkeypatch) -> None:
    project = {
        "id": "project-id",
        "title": "Import YouTube",
        "title_is_custom": False,
        "status": "queued",
        "stage": "import",
        "progress": 0,
        "message": "En attente",
        "files": {},
    }
    attempts: list[dict] = []

    class FakeYoutubeDL:
        def __init__(self, options) -> None:
            self.options = options
            attempts.append(options)

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        def extract_info(self, _url: str, download: bool) -> dict:
            assert download is True
            if len(attempts) == 1:
                (tmp_path / "source.m4a.part").write_bytes(b"partial")
                raise RuntimeError("HTTP Error 403: Forbidden")
            (tmp_path / "source.m4a").write_bytes(b"fake audio")
            return {"id": "video-id", "title": "Titre", "duration": 180}

    monkeypatch.setitem(sys.modules, "yt_dlp", SimpleNamespace(YoutubeDL=FakeYoutubeDL))
    monkeypatch.setattr(url_import, "project_dir", lambda _project_id: tmp_path)
    monkeypatch.setattr(url_import, "read_project", lambda _project_id: project)
    monkeypatch.setattr(url_import, "write_project", lambda updated: project.update(updated))
    monkeypatch.setattr(url_import, "process_project", lambda _project_id: None)
    monkeypatch.setattr(url_import.shutil, "which", lambda name: "C:/node.exe" if name == "node" else None)

    url_import.import_youtube_source("project-id", "https://youtu.be/video-id")

    assert len(attempts) == 2
    assert attempts[0]["source_address"] == "0.0.0.0"
    assert attempts[0]["js_runtimes"] == {"node": {"path": "C:/node.exe"}}
    assert "extractor_args" not in attempts[0]
    assert attempts[1]["extractor_args"] == {
        "youtube": {"player_client": ["android_vr"]},
    }
    assert not (tmp_path / "source.m4a.part").exists()
    assert project["youtube_download_strategy"] == "android-vr"


def test_completed_download_is_preserved_when_later_processing_fails(tmp_path, monkeypatch) -> None:
    project = {
        "id": "project-id",
        "title": "Import YouTube",
        "title_is_custom": False,
        "status": "queued",
        "stage": "import",
        "progress": 0,
        "message": "En attente",
        "files": {},
    }

    class FakeYoutubeDL:
        def __init__(self, _options) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        def extract_info(self, _url: str, download: bool) -> dict:
            assert download is True
            (tmp_path / "source.m4a").write_bytes(b"complete audio")
            return {"id": "video-id", "title": "Titre", "duration": 180}

    monkeypatch.setitem(sys.modules, "yt_dlp", SimpleNamespace(YoutubeDL=FakeYoutubeDL))
    monkeypatch.setattr(url_import, "project_dir", lambda _project_id: tmp_path)
    monkeypatch.setattr(url_import, "read_project", lambda _project_id: project)
    monkeypatch.setattr(url_import, "write_project", lambda updated: project.update(updated))
    monkeypatch.setattr(
        url_import,
        "process_project",
        lambda _project_id: (_ for _ in ()).throw(PermissionError("save failed")),
    )

    url_import.import_youtube_source("project-id", "https://youtu.be/video-id")

    assert (tmp_path / "source.m4a").read_bytes() == b"complete audio"
    assert project["status"] == "error"
