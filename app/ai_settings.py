from __future__ import annotations

import base64
import ctypes
import json
import os
import tempfile
import threading
from ctypes import wintypes
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .store import PROJECTS_DIR


SETTINGS_DIR = Path(os.getenv("KARAOKE_SETTINGS_DIR", PROJECTS_DIR.parent / "settings"))
SETTINGS_FILE = SETTINGS_DIR / "ai.json"
SECRETS_FILE = SETTINGS_DIR / "ai-secrets.json"
USAGE_FILE = SETTINGS_DIR / "ai-usage.json"

DEFAULT_SETTINGS: dict[str, Any] = {
    "enabled": False,
    "automatic": True,
    "speech_provider": "openai",
    "speech_model": "gpt-4o-mini-transcribe",
    "analysis_provider": "local",
    "analysis_model": "claude-haiku-4-5",
    "compatible_base_url": "",
    "compatible_model": "",
    "monthly_budget_usd": 5.0,
}

_LOCK = threading.RLock()
_SECRET_ENV = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "compatible": "KARAOKE_COMPATIBLE_API_KEY",
}


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f"{path.stem}-", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _protect_secret(value: str) -> str:
    if os.name != "nt":
        raise RuntimeError("Le stockage sécurisé des clés est disponible uniquement sous Windows.")
    source = value.encode("utf-8")
    source_buffer = ctypes.create_string_buffer(source)
    source_blob = _DataBlob(len(source), ctypes.cast(source_buffer, ctypes.POINTER(ctypes.c_ubyte)))
    protected_blob = _DataBlob()
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    if not crypt32.CryptProtectData(
        ctypes.byref(source_blob),
        ctypes.c_wchar_p("Karaoke Studio"),
        None,
        None,
        None,
        0x1,
        ctypes.byref(protected_blob),
    ):
        raise ctypes.WinError()
    try:
        protected = ctypes.string_at(protected_blob.pbData, protected_blob.cbData)
        return base64.b64encode(protected).decode("ascii")
    finally:
        kernel32.LocalFree(protected_blob.pbData)


def _unprotect_secret(value: str) -> str:
    if os.name != "nt":
        return ""
    try:
        protected = base64.b64decode(value)
    except (ValueError, TypeError):
        return ""
    protected_buffer = ctypes.create_string_buffer(protected)
    protected_blob = _DataBlob(
        len(protected), ctypes.cast(protected_buffer, ctypes.POINTER(ctypes.c_ubyte))
    )
    clear_blob = _DataBlob()
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    if not crypt32.CryptUnprotectData(
        ctypes.byref(protected_blob), None, None, None, None, 0x1, ctypes.byref(clear_blob)
    ):
        return ""
    try:
        return ctypes.string_at(clear_blob.pbData, clear_blob.cbData).decode("utf-8")
    finally:
        kernel32.LocalFree(clear_blob.pbData)


def load_settings() -> dict[str, Any]:
    with _LOCK:
        stored = _read_json(SETTINGS_FILE)
    settings = dict(DEFAULT_SETTINGS)
    settings.update({key: value for key, value in stored.items() if key in DEFAULT_SETTINGS})
    return validate_settings(settings)


def validate_settings(value: dict[str, Any]) -> dict[str, Any]:
    settings = dict(DEFAULT_SETTINGS)
    settings.update({key: item for key, item in value.items() if key in DEFAULT_SETTINGS})
    settings["enabled"] = bool(settings["enabled"])
    settings["automatic"] = bool(settings["automatic"])

    if settings["speech_provider"] not in {"local", "openai", "compatible"}:
        raise ValueError("Fournisseur de transcription non pris en charge.")
    if settings["analysis_provider"] not in {"local", "anthropic"}:
        raise ValueError("Fournisseur d’analyse non pris en charge.")
    if settings["speech_provider"] == "openai" and settings["speech_model"] not in {
        "gpt-4o-mini-transcribe",
        "gpt-4o-transcribe",
    }:
        raise ValueError("Modèle OpenAI de transcription non pris en charge.")

    settings["speech_model"] = str(settings["speech_model"] or "")[:100]
    settings["analysis_model"] = str(settings["analysis_model"] or "")[:100]
    settings["compatible_model"] = str(settings["compatible_model"] or "")[:100]
    settings["compatible_base_url"] = str(settings["compatible_base_url"] or "").strip().rstrip("/")[:500]
    if settings["speech_provider"] == "compatible":
        parsed = urlparse(settings["compatible_base_url"])
        local_endpoint = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
        if parsed.scheme != "https" and not (parsed.scheme == "http" and local_endpoint):
            raise ValueError("L’adresse de l’API compatible doit utiliser HTTPS (HTTP local est accepté).")
        if not settings["compatible_model"]:
            raise ValueError("Indiquez le modèle de l’API compatible.")

    try:
        budget = float(settings["monthly_budget_usd"])
    except (TypeError, ValueError):
        budget = 5.0
    settings["monthly_budget_usd"] = round(min(1000.0, max(0.1, budget)), 2)
    return settings


def save_settings(value: dict[str, Any]) -> dict[str, Any]:
    settings = validate_settings(value)
    with _LOCK:
        _atomic_write(SETTINGS_FILE, settings)
    return settings


def get_secret(provider: str) -> str:
    environment = os.getenv(_SECRET_ENV.get(provider, ""), "").strip()
    if environment:
        return environment
    with _LOCK:
        protected = str(_read_json(SECRETS_FILE).get(provider) or "")
    return _unprotect_secret(protected) if protected else ""


def set_secret(provider: str, value: str) -> None:
    if provider not in _SECRET_ENV:
        raise ValueError("Fournisseur de clé inconnu.")
    with _LOCK:
        secrets = _read_json(SECRETS_FILE)
        if value.strip():
            secrets[provider] = _protect_secret(value.strip())
        else:
            secrets.pop(provider, None)
        _atomic_write(SECRETS_FILE, secrets)


def _usage_month() -> str:
    return datetime.now(UTC).strftime("%Y-%m")


def current_usage() -> dict[str, Any]:
    with _LOCK:
        usage = _read_json(USAGE_FILE)
    if usage.get("month") != _usage_month():
        return {"month": _usage_month(), "estimated_cost_usd": 0.0, "audio_seconds": 0.0, "requests": 0}
    return {
        "month": usage["month"],
        "estimated_cost_usd": round(float(usage.get("estimated_cost_usd") or 0), 4),
        "audio_seconds": round(float(usage.get("audio_seconds") or 0), 1),
        "requests": int(usage.get("requests") or 0),
    }


def ensure_budget(projected_cost_usd: float) -> None:
    settings = load_settings()
    usage = current_usage()
    if usage["estimated_cost_usd"] + projected_cost_usd > settings["monthly_budget_usd"] + 1e-9:
        raise RuntimeError(
            "Le plafond mensuel du contrôle IA est atteint. Augmentez-le dans les réglages pour continuer."
        )


def record_usage(*, cost_usd: float, audio_seconds: float, requests: int = 1) -> None:
    with _LOCK:
        usage = current_usage()
        usage["estimated_cost_usd"] = round(usage["estimated_cost_usd"] + max(0.0, cost_usd), 6)
        usage["audio_seconds"] = round(usage["audio_seconds"] + max(0.0, audio_seconds), 3)
        usage["requests"] += max(0, int(requests))
        _atomic_write(USAGE_FILE, usage)


def public_settings() -> dict[str, Any]:
    settings = load_settings()
    usage = current_usage()
    return {
        **settings,
        "keys": {
            "openai": bool(get_secret("openai")),
            "anthropic": bool(get_secret("anthropic")),
            "compatible": bool(get_secret("compatible")),
        },
        "usage": usage,
        "capabilities": {
            "openai": {
                "audio": True,
                "timed_support": True,
                "description": "Écoute la voix isolée et fournit une seconde piste de synchronisation.",
            },
            "anthropic": {
                "audio": False,
                "timed_support": False,
                "description": "Analyse les divergences de texte ; Claude n’écoute pas directement l’audio.",
            },
            "compatible": {
                "audio": True,
                "timed_support": False,
                "description": "Transcription de texte si l’API expose un endpoint compatible OpenAI.",
            },
        },
    }
