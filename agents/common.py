"""Shared helpers: config loading, local LLM calls (Ollama), logging."""
import json
import os
import tomllib
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
HISTORY_FILE = ROOT / "data" / "history.json"
USER_AGENT = "shorts-agent/1.0 (personal YouTube Shorts pipeline)"
WORDS_PER_SECOND = 2.5  # typical neural TTS pace at rate 1.0


def segment_seconds(text: str, voice_rate: float) -> float:
    """Estimated narration time of one script segment."""
    return max(2.0, len(text.split()) / (WORDS_PER_SECOND * voice_rate))


def deep_merge(base: dict, extra: dict) -> dict:
    out = dict(base)
    for key, value in extra.items():
        out[key] = deep_merge(out.get(key, {}), value) if isinstance(value, dict) else value
    return out


def load_config(path=ROOT / "config.toml") -> dict:
    """config.toml, plus any settings in the SHORTS_OVERRIDES environment variable (JSON), e.g. on Colab."""
    path = Path(path)
    if not path.exists():
        raise SystemExit(f"Missing {path.name}. Copy config.example.toml to config.toml and fill it in.")
    with open(path, "rb") as f:
        cfg = tomllib.load(f)
    overrides = os.environ.get("SHORTS_OVERRIDES")
    return deep_merge(cfg, json.loads(overrides)) if overrides else cfg


def log(agent: str, msg: str):
    print(f"[{agent}] {msg}", flush=True)


def ask_llm_json(cfg: dict, system: str, user: str, required_keys: list[str], retries: int = 2) -> dict:
    """Ask the local Ollama model for a JSON object containing required_keys."""
    llm = cfg["llm"]
    last_error = ""
    for _ in range(retries + 1):
        prompt = user if not last_error else f"{user}\n\nYour previous answer was invalid: {last_error}. Reply with valid JSON only."
        resp = requests.post(
            f"{llm['ollama_url'].rstrip('/')}/api/chat",
            json={
                "model": llm["model"],
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                "format": "json",
                "stream": False,
                "options": {"temperature": llm.get("temperature", 0.7)},
            },
            timeout=llm.get("timeout_seconds", 600),
        )
        resp.raise_for_status()
        content = resp.json()["message"]["content"]
        try:
            data = json.loads(content)
        except json.JSONDecodeError as e:
            last_error = f"not JSON ({e})"
            continue
        missing = [k for k in required_keys if not data.get(k)]
        if missing:
            last_error = f"missing or empty keys: {missing}"
            continue
        return data
    raise RuntimeError(f"LLM did not return valid JSON after {retries + 1} tries: {last_error}")


def load_history() -> list[dict]:
    if HISTORY_FILE.exists():
        return json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
    return []


def append_history(entry: dict):
    history = load_history()
    history.append(entry)
    HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    HISTORY_FILE.write_text(json.dumps(history, indent=2, ensure_ascii=False), encoding="utf-8")
