import app.settings as settings


def test_musixmatch_key_is_saved_outside_the_project(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "SETTINGS_DIR", tmp_path)
    monkeypatch.setattr(settings, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.delenv("MUSIXMATCH_API_KEY", raising=False)

    settings.save_musixmatch_api_key("secret-test-key")

    assert settings.musixmatch_api_key() == "secret-test-key"
    assert "secret-test-key" in (tmp_path / "settings.json").read_text(encoding="utf-8")


def test_environment_key_has_priority(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "SETTINGS_DIR", tmp_path)
    monkeypatch.setattr(settings, "SETTINGS_FILE", tmp_path / "settings.json")
    settings.save_musixmatch_api_key("saved-key")
    monkeypatch.setenv("MUSIXMATCH_API_KEY", "environment-key")

    assert settings.musixmatch_api_key() == "environment-key"
