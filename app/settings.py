from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path


SETTINGS_DIR = Path(os.getenv("LOCALAPPDATA", Path.home() / ".karaoke-studio")) / "KaraokeStudio"
SETTINGS_FILE = SETTINGS_DIR / "settings.json"


def read_settings() -> dict[str, str]:
    if not SETTINGS_FILE.exists():
        return {}
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return {str(key): str(value) for key, value in data.items() if value}


def musixmatch_api_key() -> str:
    return os.getenv("MUSIXMATCH_API_KEY", "").strip() or read_settings().get("musixmatch_api_key", "").strip()


def save_musixmatch_api_key(api_key: str) -> None:
    SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
    settings = read_settings()
    if api_key.strip():
        settings["musixmatch_api_key"] = api_key.strip()
    else:
        settings.pop("musixmatch_api_key", None)
    descriptor, temporary = tempfile.mkstemp(prefix="settings-", suffix=".json", dir=SETTINGS_DIR)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(settings, handle, ensure_ascii=False, indent=2)
        os.replace(temporary, SETTINGS_FILE)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
