"""Shared helpers: config loading, LLM calls (Gemini API or a local Ollama model), logging."""
import json
import os
import re
import subprocess
import time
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
    """extra wins, except an empty string, which means "not set" (an unset GitHub secret) and keeps base."""
    out = dict(base)
    for key, value in extra.items():
        if isinstance(value, dict):
            out[key] = deep_merge(out.get(key, {}), value)
        elif value != "" or key not in out:
            out[key] = value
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


GEMINI = "https://generativelanguage.googleapis.com/v1beta"
_gemini_model = {}
_gemini_backups: dict = {}


def gemini_model(llm: dict) -> str:
    """The configured Gemini model if it exists, else the newest stable Flash model (names change often)."""
    key = llm["api_key"]
    if key in _gemini_model:
        return _gemini_model[key]
    r = requests.get(f"{GEMINI}/models", headers={"x-goog-api-key": key}, params={"pageSize": 1000}, timeout=30)
    r.raise_for_status()
    names = [m["name"].removeprefix("models/") for m in r.json().get("models", [])
             if "generateContent" in m.get("supportedGenerationMethods", [])]
    wanted = llm.get("model", "")
    if wanted not in names:
        skip = ("lite", "image", "tts", "live", "audio", "embedding", "exp", "preview", "thinking")
        flash = [n for n in names if "flash" in n and not any(w in n for w in skip)]
        flash = flash or [n for n in names if "flash" in n and "lite" not in n and "image" not in n and "tts" not in n]
        if not flash:
            raise RuntimeError(f"No Gemini Flash model available for this key; models: {names[:20]}")
        version = lambda n: [float(x) for x in re.findall(r"\d+(?:\.\d+)?", n)[:1]] or [0.0]
        wanted = max(flash, key=lambda n: (version(n), "latest" not in n, -len(n)))
        log("llm", f"Using Gemini model {wanted}")
    # each model has its own free daily quota: when one runs out, carry on with the next one
    version = lambda n: [float(x) for x in re.findall(r"\d+(?:\.\d+)?", n)[:1]] or [0.0]
    spare = [n for n in names if "flash" in n and n != wanted
             and not any(w in n for w in ("image", "tts", "live", "audio", "embedding", "exp", "preview", "thinking"))]
    _gemini_backups[key] = sorted(spare, key=lambda n: ("lite" in n, [-v for v in version(n)], "latest" in n, len(n)))
    _gemini_model[key] = wanted
    return wanted


def gemini_chat(llm: dict, system: str, prompt: str, image_jpeg: bytes | None = None) -> str:
    parts = list(llm.get("_parts", [])) + [{"text": prompt}]
    if image_jpeg:
        import base64
        parts.insert(0, {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(image_jpeg).decode()}})
    body = {"systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": llm.get("temperature", 0.7)}}
    for attempt in range(6):
        r = requests.post(f"{GEMINI}/models/{gemini_model(llm)}:generateContent", json=body,
                          headers={"x-goog-api-key": llm["api_key"]}, timeout=llm.get("timeout_seconds", 300))
        if r.status_code == 404 and _gemini_backups.get(llm["api_key"]):  # model listed but retired
            _gemini_model[llm["api_key"]] = _gemini_backups[llm["api_key"]].pop(0)
            continue
        if r.status_code not in (429, 500, 503) or attempt == 5:
            break
        if r.status_code == 429 and attempt >= 1 and _gemini_backups.get(llm["api_key"]):
            backup = _gemini_backups[llm["api_key"]].pop(0)  # this model's quota is used up for now
            log("llm", f"{gemini_model(llm)} is out of quota; switching to {backup}")
            _gemini_model[llm["api_key"]] = backup
            continue
        wait = int(r.headers.get("Retry-After", 0)) or 15 * (attempt + 1)  # free tier: a few requests a minute
        log("llm", f"Gemini busy or rate-limited ({r.status_code}); waiting {wait}s")
        time.sleep(wait)
    r.raise_for_status()
    parts = r.json()["candidates"][0]["content"]["parts"]
    return "".join(p.get("text", "") for p in parts if not p.get("thought"))


def ollama_chat(llm: dict, system: str, prompt: str) -> str:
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
    return resp.json()["message"]["content"]


def ask_llm_json(cfg: dict, system: str, user: str, required_keys: list[str], retries: int = 2) -> dict:
    """Ask the LLM (llm.provider: "gemini" or "ollama") for a JSON object containing required_keys."""
    llm = cfg["llm"]
    chat = gemini_chat if llm.get("provider", "ollama") == "gemini" else ollama_chat
    last_error = ""
    for _ in range(retries + 1):
        prompt = user if not last_error else f"{user}\n\nYour previous answer was invalid: {last_error}. Reply with valid JSON only."
        content = chat(llm, system, prompt)
        try:
            data = json.loads(content)
        except json.JSONDecodeError as e:
            last_error = f"not JSON ({e})"
            continue
        if not isinstance(data, dict):
            last_error = "the answer must be one JSON object"
            continue
        missing = [k for k in required_keys if not data.get(k)]
        if missing:
            last_error = f"missing or empty keys: {missing}"
            continue
        return data
    raise RuntimeError(f"LLM did not return valid JSON after {retries + 1} tries: {last_error}")


def fetch(url: str, attempts: int = 4, **kw) -> requests.Response:
    """GET with a polite User-Agent, waiting out rate limits (Wikimedia answers 429 when busy)."""
    for i in range(attempts):
        r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=kw.get("timeout", 60))
        if r.status_code not in (429, 503) or i == attempts - 1:
            break
        time.sleep(int(r.headers.get("Retry-After", 0) or 0) or 5 * (i + 1))
    r.raise_for_status()
    return r


def ask_vision_json(cfg: dict, system: str, prompt: str, image_jpeg: bytes) -> dict | None:
    """Ask Gemini about a picture; None when no vision model is configured or the answer is unusable."""
    llm = cfg["llm"]
    if llm.get("provider") != "gemini" or not llm.get("api_key"):
        return None
    try:
        data = json.loads(gemini_chat(llm, system, prompt, image_jpeg))
        return data if isinstance(data, dict) else None
    except (requests.RequestException, json.JSONDecodeError, KeyError, IndexError) as e:
        log("llm", f"Vision check unavailable ({e}).")
        return None


def load_history() -> list[dict]:
    if HISTORY_FILE.exists():
        return json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
    return []


def append_history(entry: dict):
    history = load_history()
    history.append(entry)
    HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    HISTORY_FILE.write_text(json.dumps(history, indent=2, ensure_ascii=False), encoding="utf-8")


def media_seconds(path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True).stdout.strip()
    return float(out or 0)


def dissolve_join(parts: list, dst, fade: float = 0.4) -> Path:
    """Join video clips with a soft cross-dissolve instead of a hard cut, keeping every clip's start time:
    each clip but the last holds its final frame for `fade` s, which melts into the next clip's first frames,
    so the total length (and the sync with the voice) stays exactly the same as a plain join."""
    parts, dst = [Path(p) for p in parts], Path(dst)
    if len(parts) == 1:
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(parts[0]), "-c", "copy", "-an", str(dst)],
                       check=True)
        return dst
    lengths = [media_seconds(p) for p in parts]
    norm = "fps=30,format=yuv420p,setsar=1,settb=AVTB"
    f, inputs = [], []
    for k, p in enumerate(parts):
        inputs += ["-i", str(p)]
        pad = f",tpad=stop_mode=clone:stop_duration={fade:.3f}" if k < len(parts) - 1 else ""
        f.append(f"[{k}:v]{norm}{pad}[p{k}]")
    last, offset = "[p0]", 0.0
    for k in range(1, len(parts)):
        offset += lengths[k - 1]
        out = "[v]" if k == len(parts) - 1 else f"[x{k}]"
        f.append(f"{last}[p{k}]xfade=transition=fade:duration={fade:.3f}:offset={offset:.3f}{out}")
        last = out
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *inputs, "-filter_complex", ";".join(f), "-map", "[v]",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-an", str(dst)],
                   check=True)
    return dst
