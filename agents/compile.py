"""Agent 7 - Compiler and verifier.

Sends the script, the ordered clips from the visuals agent and the sound
settings to a local MoneyPrinterTurbo server, which generates the voiceover and
subtitles, adds music and renders the 9:16 video. Then checks the finished file
with ffprobe/ffmpeg.
"""
import json
import math
import os
import re
import shutil
import subprocess
import textwrap
import time
from pathlib import Path

import requests

from .common import log

STATE_DONE, STATE_FAILED = 1, -1


def mpt_request(cfg, method, path, **kw):
    r = cfg["render"]
    headers = {"x-api-key": r["mpt_api_key"]} if r.get("mpt_api_key") else {}
    resp = requests.request(method, f"{r['mpt_url'].rstrip('/')}{path}", headers=headers, timeout=60, **kw)
    resp.raise_for_status()
    return resp


def upload_materials(cfg: dict, materials: list[dict]) -> list[dict]:
    """Send our fitted clips to MoneyPrinterTurbo as local materials, in script order."""
    uploaded = []
    for m in materials:
        with open(m["file"], "rb") as f:
            stored = mpt_request(cfg, "POST", "/api/v1/video_materials",
                                 files={"file": (Path(m["file"]).name, f, "video/mp4")}).json()["data"]["file"]
        uploaded.append({"provider": "local", "url": stored, "duration": math.ceil(m["seconds"])})
    return uploaded


def render(cfg: dict, state: dict, out_path: Path) -> Path:
    r, script, sound = cfg["render"], state["script"], state["sound"]
    materials = state["visuals"]["materials"]
    params = {
        "video_subject": state["trend"]["topic"],
        "video_script": script["script"],
        "video_source": "local",
        "video_materials": upload_materials(cfg, materials),
        "video_concat_mode": "sequential",
        "video_aspect": "9:16",
        # longer than any clip, so each clip plays once, whole, in order
        "video_clip_duration": math.ceil(max(m["seconds"] for m in materials)) + 1,
        "video_count": 1,
        "voice_name": sound["voice_name"],
        "voice_rate": sound["voice_rate"],
        "bgm_type": sound["bgm_type"],
        "bgm_file": sound["bgm_file"],
        "bgm_volume": sound["bgm_volume"],
        "subtitle_enabled": True,
        "subtitle_display_mode": r.get("caption_mode", "word_by_word"),
        "subtitle_animation": r.get("caption_animation", "pop_spring"),
        "subtitle_position": "custom",
        "custom_position": r.get("subtitle_height_percent", 70),
        "font_name": r.get("font", "BeVietnamPro-Bold.ttf"),
        "font_size": r.get("font_size", 64),
        "stroke_width": 2.0,
    }
    task_id = mpt_request(cfg, "POST", "/api/v1/videos", json=params).json()["data"]["task_id"]
    log("compile", f"MoneyPrinterTurbo task {task_id} started.")
    deadline = time.time() + r.get("timeout_minutes", 30) * 60
    last = -1
    while time.time() < deadline:
        task = mpt_request(cfg, "GET", f"/api/v1/tasks/{task_id}").json()["data"]
        if task["state"] == STATE_FAILED:
            raise RuntimeError(f"Render failed at {task.get('failed_stage')}: {task.get('error')}")
        if task["state"] == STATE_DONE and task.get("videos"):
            url = task["videos"][0]
            if url.startswith("/"):
                url = r["mpt_url"].rstrip("/") + url
            with requests.get(url, stream=True, timeout=120,
                              headers={"x-api-key": r["mpt_api_key"]} if r.get("mpt_api_key") else {}) as resp:
                resp.raise_for_status()
                with open(out_path, "wb") as f:
                    for chunk in resp.iter_content(1 << 20):
                        f.write(chunk)
            return out_path
        if task.get("progress", 0) != last:
            last = task.get("progress", 0)
            log("compile", f"progress {last}%")
        time.sleep(5)
    raise TimeoutError("Render took too long.")


def add_hook_text(video: Path, text: str, font_file: str, seconds: float = 3.0) -> Path:
    """Burn the hook as big text over the first seconds (most viewers start on mute)."""
    work = video.parent
    shutil.copy(font_file, work / "hookfont.ttf")
    (work / "hook.txt").write_text("\n".join(textwrap.wrap(text.upper(), 16)), encoding="utf-8")
    out = work / "with_hook.mp4"
    # relative file names (cwd=work) avoid ffmpeg's path escaping problems, e.g. "C:" on Windows
    subprocess.run([
        "ffmpeg", "-loglevel", "error", "-y", "-i", video.name, "-vf",
        "drawtext=fontfile=hookfont.ttf:textfile=hook.txt:fontsize=86:fontcolor=white:line_spacing=12:"
        "box=1:boxcolor=black@0.55:boxborderw=28:x=(w-text_w)/2:y=h*0.16:"
        f"enable='lt(t,{seconds})'",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "copy", out.name,
    ], check=True, cwd=work)
    out.replace(video)
    for f in ("hookfont.ttf", "hook.txt"):
        (work / f).unlink()
    return video


def verify(path: Path, max_seconds: float) -> dict:
    probe = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True, text=True, check=True).stdout)
    video = next((s for s in probe["streams"] if s["codec_type"] == "video"), None)
    has_audio = any(s["codec_type"] == "audio" for s in probe["streams"])
    duration = float(probe["format"]["duration"])
    vol = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(path), "-vn", "-af", "volumedetect", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    m = re.search(r"mean_volume:\s*(-?[\d.]+) dB", vol)
    mean_db = float(m.group(1)) if m else -99.0
    checks = {
        "vertical_1080x1920": bool(video) and (video["width"], video["height"]) == (1080, 1920),
        f"duration_under_{max_seconds:g}s": 5 <= duration <= max_seconds,
        "has_audio": has_audio,
        "audio_not_silent": mean_db > -35,
    }
    return {"checks": checks, "duration": round(duration, 1), "mean_volume_db": mean_db,
            "passed": all(checks.values())}


def run(cfg: dict, state: dict, run_dir) -> dict:
    out_path = Path(run_dir) / "final.mp4"
    if not out_path.exists():
        render(cfg, state, out_path)
        font = cfg["render"].get("hook_font_file") or os.environ.get("SHORTS_HOOK_FONT", "")
        if font and Path(font).exists() and state["script"].get("hook_text"):
            add_hook_text(out_path, state["script"]["hook_text"], font)
            log("compile", f"Added on-screen hook: {state['script']['hook_text']}")
        else:
            log("compile", "No hook_font_file set; skipping the on-screen hook text.")
    result = verify(out_path, cfg["render"].get("max_seconds", 60))
    for name, ok in result["checks"].items():
        log("compile", f"{'PASS' if ok else 'FAIL'}  {name}")
    if not result["passed"]:
        raise RuntimeError(f"Verification failed: {result}. Video kept at {out_path} for inspection.")
    result["video"] = out_path.name  # relative to the run folder
    return result
