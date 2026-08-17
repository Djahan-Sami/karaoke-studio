from pathlib import Path

from app.export_paths import (
    copy_export_audio,
    export_destination,
    migrate_legacy_exports,
    output_url,
    safe_path_component,
    song_export_label,
)


def test_export_name_uses_artist_and_title(tmp_path: Path) -> None:
    project = {
        "title": "Titre YouTube",
        "lyrics_identity": {"track": "Gaëlle", "artist": "Stupeflip"},
    }

    target, relative = export_destination(project, "clean", tmp_path)

    assert song_export_label(project) == "Stupeflip - Gaëlle"
    assert target == tmp_path / "Stupeflip - Gaëlle" / "Stupeflip - Gaëlle - Karaoké.mp4"
    assert relative == "Stupeflip - Gaëlle/Stupeflip - Gaëlle - Karaoké.mp4"
    assert output_url(relative) == "/outputs/Stupeflip%20-%20Ga%C3%ABlle/Stupeflip%20-%20Ga%C3%ABlle%20-%20Karaok%C3%A9.mp4"


def test_export_name_removes_windows_forbidden_characters() -> None:
    assert safe_path_component('Artiste: Titre? <live> / 2026') == "Artiste Titre live 2026"


def test_second_project_with_same_song_gets_a_distinct_name(tmp_path: Path) -> None:
    project = {"title": "Même chanson"}
    first, _ = export_destination(project, "clean", tmp_path)
    first.write_bytes(b"first")

    second, relative = export_destination(project, "clean", tmp_path)

    assert second.name == "Même chanson - Karaoké (2).mp4"
    assert relative == "Même chanson/Même chanson - Karaoké (2).mp4"


def test_legacy_export_is_copied_and_project_url_is_updated(tmp_path: Path, monkeypatch) -> None:
    projects = tmp_path / "data" / "projects"
    legacy = tmp_path / "data" / "outputs"
    exports = tmp_path / "app" / "Exports"
    project_folder = projects / "abc123"
    project_folder.mkdir(parents=True)
    legacy.mkdir(parents=True)
    (project_folder / "project.json").write_text("{}", encoding="utf-8")
    (legacy / "ancien-propre-abc123.mp4").write_bytes(b"old video")
    project = {
        "id": "abc123",
        "title": "La chanson",
        "lyrics_identity": {"track": "La chanson", "artist": "Artiste"},
        "files": {"video": "ancien-propre-abc123.mp4"},
        "output_url": "/outputs/ancien-propre-abc123.mp4",
    }
    written: list[dict] = []

    monkeypatch.setattr("app.store.PROJECTS_DIR", projects)
    monkeypatch.setattr("app.store.OUTPUTS_DIR", exports)
    monkeypatch.setattr("app.store.ROOT", tmp_path / "app")
    monkeypatch.setattr("app.store.read_project", lambda _project_id: project)
    monkeypatch.setattr("app.store.write_project", lambda value: written.append(value.copy()))

    assert migrate_legacy_exports() == 1
    target = exports / "Artiste - La chanson" / "Artiste - La chanson - Karaoké.mp4"
    assert target.read_bytes() == b"old video"
    assert project["output_url"] == "/outputs/Artiste%20-%20La%20chanson/Artiste%20-%20La%20chanson%20-%20Karaok%C3%A9.mp4"
    assert written


def test_instrumental_and_vocals_are_copied_next_to_video(tmp_path: Path, monkeypatch) -> None:
    projects = tmp_path / "projects"
    project_folder = projects / "song123"
    project_folder.mkdir(parents=True)
    (project_folder / "instrumental.wav").write_bytes(b"instrumental audio")
    (project_folder / "vocals.wav").write_bytes(b"isolated voice")
    exports = tmp_path / "Exports"
    video_folder = exports / "Artiste - Titre"
    video_folder.mkdir(parents=True)
    project = {
        "id": "song123",
        "title": "Titre",
        "lyrics_identity": {"track": "Titre", "artist": "Artiste"},
        "files": {"instrumental": "instrumental.wav", "vocals": "vocals.wav"},
        "exports": {"clean": "Artiste - Titre/Artiste - Titre - Karaoké.mp4"},
    }
    monkeypatch.setattr("app.store.PROJECTS_DIR", projects)

    copied = copy_export_audio(project, exports)

    instrumental = video_folder / "Artiste - Titre - Instrumental.wav"
    vocals = video_folder / "Artiste - Titre - Voix isolée.wav"
    assert instrumental.read_bytes() == b"instrumental audio"
    assert vocals.read_bytes() == b"isolated voice"
    assert copied == {
        "clean_instrumental": "Artiste - Titre/Artiste - Titre - Instrumental.wav",
        "clean_vocals": "Artiste - Titre/Artiste - Titre - Voix isolée.wav",
    }


def test_duplicate_song_audio_uses_the_same_number_as_its_video(tmp_path: Path, monkeypatch) -> None:
    projects = tmp_path / "projects"
    project_folder = projects / "song456"
    project_folder.mkdir(parents=True)
    (project_folder / "instrumental.wav").write_bytes(b"second instrumental")
    exports = tmp_path / "Exports"
    (exports / "Artiste - Titre").mkdir(parents=True)
    project = {
        "id": "song456",
        "title": "Titre",
        "lyrics_identity": {"track": "Titre", "artist": "Artiste"},
        "files": {"instrumental": "instrumental.wav"},
        "exports": {"clean": "Artiste - Titre/Artiste - Titre - Karaoké (2).mp4"},
    }
    monkeypatch.setattr("app.store.PROJECTS_DIR", projects)

    copy_export_audio(project, exports)

    assert (exports / "Artiste - Titre" / "Artiste - Titre - Instrumental (2).wav").is_file()
