"""Saved AI settings for the downloaded expenses app.

The daemon keeps AI help off unless a provider is configured in AI settings or
through the YORAITO_EXPENSES_AI* environment variables. Saving validates the
choice with the same rules the daemon uses at startup, stores the key in the
app data folder (write-only: status never returns it), and rebuilds the
assistant for subsequent requests.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from . import ai_assist
from .paths import data_root

PREFIX = "YORAITO_EXPENSES"
CHOICES = ("off", "ollama", "openai_local", "openai_cloud", "anthropic_cloud")
_DEFAULT_BASE = {
    "ollama": "http://localhost:11434/v1",
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com",
}
_DEFAULT_MODEL = {
    "ollama": "",
    "openai": "gpt-4o-mini",
    "anthropic": "claude-sonnet-5-5",
}


def settings_path() -> Path:
    override = os.environ.get("YORAITO_AI_SETTINGS_FILE", "").strip()
    if override:
        return Path(override).expanduser()
    return data_root() / "ai-settings.json"


def _read_raw() -> dict | None:
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {"choice": "off"}
    return data if isinstance(data, dict) else {"choice": "off"}


def _read_saved() -> dict | None:
    raw = _read_raw()
    if raw is None:
        return None
    choice = str(raw.get("choice") or "off").strip().lower()
    if choice == "openai" or choice == "cloud":
        choice = "openai_cloud"
    if choice == "local":
        choice = "ollama"
    if choice not in CHOICES:
        choice = "off"
    return {
        "choice": choice,
        "model": str(raw.get("model") or "").strip(),
        "base_url": str(raw.get("base_url") or "").strip(),
        "api_key": str(raw.get("api_key") or "").strip(),
        "max_usd": str(raw.get("max_usd") or "").strip(),
    }


def _choice_fields(choice: str) -> dict | None:
    if choice == "off":
        return None
    if choice == "ollama":
        return {"mode": "local", "provider": "ollama"}
    if choice == "openai_local":
        return {"mode": "local", "provider": "openai"}
    if choice == "openai_cloud":
        return {"mode": "cloud", "provider": "openai"}
    if choice == "anthropic_cloud":
        return {"mode": "cloud", "provider": "anthropic"}
    return None


def _to_env(saved: dict) -> dict:
    env = dict(os.environ)
    fields = _choice_fields(saved["choice"])
    if fields is None:
        env[f"{PREFIX}_AI"] = "off"
        return env
    env[f"{PREFIX}_AI"] = fields["mode"]
    env[f"{PREFIX}_LLM_PROVIDER"] = fields["provider"]
    env[f"{PREFIX}_LLM_MODEL"] = saved["model"]
    env[f"{PREFIX}_LLM_BASE_URL"] = saved["base_url"]
    env[f"{PREFIX}_LLM_API_KEY"] = saved["api_key"]
    env[f"{PREFIX}_AI_MAX_USD"] = saved["max_usd"]
    return env


def effective_env() -> dict:
    saved = _read_saved()
    return _to_env(saved) if saved is not None else dict(os.environ)


def build_assistant() -> ai_assist.Assistant | None:
    """The assistant for the saved settings (or environment), or None when AI is off."""
    settings = ai_assist.settings_from_env(effective_env())
    return ai_assist.Assistant(ai_assist.build_llm(settings, effective_env()), settings) if settings else None


def public_status() -> dict:
    try:
        assistant = build_assistant()
        configured = assistant is not None
        described = assistant.describe() if assistant else None
    except ai_assist.AiConfigError:
        configured = False
        described = None
    saved = _read_saved()
    raw = _read_raw()
    choice = (str(raw.get("choice") or "").strip().lower() if raw is not None else "")
    if choice == "openai" or choice == "cloud":
        choice = "openai_cloud"
    if choice == "local":
        choice = "ollama"
    if choice not in CHOICES:
        if described:
            choice = "ollama" if described.get("local") else "openai_cloud"
        else:
            choice = "off"
    env = effective_env()
    return {
        "configured": configured,
        "choice": choice,
        "mode": described.get("mode") if described else None,
        "provider": described.get("provider") if described else None,
        "model": described.get("model") if described else "",
        "local": described.get("local") if described else None,
        "base_url": env.get(f"{PREFIX}_LLM_BASE_URL", "") if choice in ("openai_local", "openai_cloud", "ollama") else "",
        "max_usd": env.get(f"{PREFIX}_AI_MAX_USD", "") if choice != "off" else "",
        "api_key_saved": bool(env.get(f"{PREFIX}_LLM_API_KEY", "")),
        "saved": saved is not None,
        "hint": None if configured else "AI help is off. Open AI settings to choose a local or cloud model.",
        "choices": list(CHOICES),
    }


def _validate(choice: str, model: str, base_url: str, api_key: str, max_usd: str) -> dict:
    fields = _choice_fields(choice)
    if fields is None:
        return {"choice": "off"}
    if not model.strip():
        raise ValueError("A model name is required for this provider.")
    if fields["mode"] == "local" and fields["provider"] == "openai" and not base_url.strip():
        raise ValueError("A local OpenAI-compatible server needs its base URL (for example http://localhost:1234/v1).")
    if base_url.strip():
        parts = urlsplit(base_url.strip())
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError("Base URL must start with http:// or https:// and include a host.")
    env = dict(os.environ)
    env[f"{PREFIX}_AI"] = fields["mode"]
    env[f"{PREFIX}_LLM_PROVIDER"] = fields["provider"]
    env[f"{PREFIX}_LLM_MODEL"] = model.strip()
    env[f"{PREFIX}_LLM_BASE_URL"] = base_url.strip()
    env[f"{PREFIX}_LLM_API_KEY"] = api_key.strip()
    env[f"{PREFIX}_AI_MAX_USD"] = max_usd.strip()
    ai_assist.settings_from_env(env)  # same validation as daemon startup
    return {"choice": choice, "model": model.strip(), "base_url": base_url.strip(),
            "api_key": api_key.strip(), "max_usd": max_usd.strip()}


def save_settings(choice: str, model: str = "", base_url: str = "", api_key: str = "",
                  max_usd: str = "", clear_api_key: bool = False) -> dict:
    choice = (choice or "off").strip().lower()
    if choice == "openai" or choice == "cloud":
        choice = "openai_cloud"
    if choice == "local":
        choice = "ollama"
    if choice not in CHOICES:
        raise ValueError("Choose off, Ollama, or an OpenAI-compatible or Anthropic provider.")
    if choice == "off":
        _write({"choice": "off"})
        return public_status()
    existing = _read_saved() or {}
    if clear_api_key:
        key = ""
    elif (api_key or "").strip():
        key = api_key.strip()
    elif existing.get("choice") == choice:
        key = existing.get("api_key", "")
    else:
        key = ""
    fields = _choice_fields(choice) or {}
    if fields.get("mode") == "local":
        key = "" if fields.get("provider") == "ollama" else key
    payload = _validate(choice, model, base_url, key, max_usd)
    payload["api_key"] = key
    payload["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    _write(payload)
    return public_status()


def _write(payload: dict) -> None:
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
