# ============================================================
# JobScoutAI — Unified AI Client
#
# Routes all AI calls to either Claude (Anthropic API) or a
# locally-running Ollama instance depending on the AI_PROVIDER
# setting in config/settings.py.
#
# Entry point:  get_ai_response(prompt, max_tokens, system)
# ============================================================

import os

import requests
from dotenv import load_dotenv

load_dotenv()

_CLAUDE_MODEL = "claude-haiku-4-5-20251001"


def _load_ai_settings():
    """Read AI_PROVIDER, OLLAMA_MODEL, and OLLAMA_URL from settings.py.

    Uses importlib so a cached module from startup does not shadow edits
    made through the Settings UI. Falls back to Claude defaults on any error.
    Returns a dict with keys: provider, ollama_model, ollama_url.
    """
    import importlib.util
    try:
        spec = importlib.util.spec_from_file_location(
            "_rtf_ai_settings", os.path.join("config", "settings.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return {
            "provider":     getattr(mod, "AI_PROVIDER",   "claude").lower(),
            "ollama_model": getattr(mod, "OLLAMA_MODEL",  "llama3"),
            "ollama_url":   getattr(mod, "OLLAMA_URL",    "http://localhost:11434"),
        }
    except Exception:
        return {"provider": "claude", "ollama_model": "llama3", "ollama_url": "http://localhost:11434"}


def get_provider_label():
    """Return a short human-readable label for the active AI provider.

    Used in scraper print output so the user can see which backend is active.
    Examples: "claude-haiku-4-5" or "ollama:llama3".
    """
    cfg = _load_ai_settings()
    if cfg["provider"] == "ollama":
        return f"ollama:{cfg['ollama_model']}"
    return _CLAUDE_MODEL


def get_ai_response(prompt, max_tokens=400, system=None):
    """Send a prompt to the configured AI provider and return the text response.

    Reads AI_PROVIDER from settings.py on every call so provider switches take
    effect immediately without restarting the app.
    Returns the raw text string from the model.
    Raises Exception on connectivity or API errors.
    """
    cfg = _load_ai_settings()
    if cfg["provider"] == "ollama":
        return _ollama_request(prompt, max_tokens, system, cfg)
    return _claude_request(prompt, max_tokens, system)


def _claude_request(prompt, max_tokens, system):
    """Call the Claude API via the anthropic library."""
    import anthropic
    client = anthropic.Anthropic()
    kwargs = {
        "model":      _CLAUDE_MODEL,
        "max_tokens": max_tokens,
        "messages":   [{"role": "user", "content": prompt}],
        "timeout":    30.0,
    }
    if system:
        kwargs["system"] = system
    response = client.messages.create(**kwargs)
    return response.content[0].text.strip()


def _ollama_request(prompt, max_tokens, system, cfg):
    """Call Ollama's local REST API (OpenAI-compatible chat endpoint).

    Uses a generous 120-second timeout because local models on older hardware
    can be slow to generate structured JSON responses.
    """
    url = f"{cfg['ollama_url']}/api/chat"
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    payload = {
        "model":   cfg["ollama_model"],
        "messages": messages,
        "stream":  False,
        "options": {"num_predict": max_tokens},
    }

    try:
        resp = requests.post(url, json=payload, timeout=120)
        resp.raise_for_status()
        return resp.json()["message"]["content"].strip()
    except requests.ConnectionError:
        raise Exception(
            f"Cannot connect to Ollama at {cfg['ollama_url']}. "
            "Is Ollama running? Start it with: ollama serve"
        )
    except requests.RequestException as exc:
        raise Exception(f"Ollama API error: {exc}")


def check_ollama_status():
    """Check if Ollama is running and list available models.

    Returns {"available": True/False, "models": [list of model name strings]}.
    Never raises — returns available=False on any error.
    """
    cfg = _load_ai_settings()
    try:
        resp = requests.get(f"{cfg['ollama_url']}/api/tags", timeout=5)
        if resp.status_code == 200:
            models = [m["name"] for m in resp.json().get("models", [])]
            return {"available": True, "models": models, "url": cfg["ollama_url"]}
    except Exception:
        pass
    return {"available": False, "models": [], "url": cfg["ollama_url"]}
