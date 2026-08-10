from __future__ import annotations

import sys
from types import SimpleNamespace

import app.url_import as url_import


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
    assert pipeline_calls == ["project-id"]
