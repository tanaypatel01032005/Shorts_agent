"""Agent 6 - Visuals.

Builds one clip per script segment, in order of preference:
  1. the moving 3D clip from the animate agent,
  2. the animate agent's 3D still, brought to life with a slow zoom/pan,
  3. stock footage, only if a Pixabay or Pexels key is set (optional),
  4. the previous segment's footage.
Every clip is fitted to its segment's narration length and to 1080x1920, so the
picture follows the voice.
"""
import json
import subprocess
import time
from pathlib import Path

import requests

from .common import ROOT, log, segment_seconds

CACHE_FILE = ROOT / "data" / "pixabay_cache.json"
CACHE_HOURS = 24  # Pixabay asks API users to cache search results for 24 hours

PIXABAY = "https://pixabay.com/api/videos/"
PEXELS = "https://api.pexels.com/videos/search"
MAX_SLOWDOWN = 1.6


def pixabay_search(term: str, key: str, attempts: int = 4) -> list:
    """Pixabay video hits for a term: cached for 24 h, paced, and waiting out HTTP 429 rate limits."""
    cache = json.loads(CACHE_FILE.read_text(encoding="utf-8")) if CACHE_FILE.exists() else {}
    entry = cache.get(term.lower())
    if entry and time.time() - entry["time"] < CACHE_HOURS * 3600:
        return entry["hits"]
    for attempt in range(attempts):
        time.sleep(1)  # at most ~60 requests a minute; Pixabay allows 100
        r = requests.get(PIXABAY, params={"key": key, "q": term[:100], "safesearch": "true", "per_page": 20},
                         timeout=30)
        if r.status_code != 429:
            break
        wait = int(r.headers.get("X-RateLimit-Reset", 0) or 0) + 2 or 60
        log("visuals", f"Pixabay rate limit reached; waiting {wait}s (attempt {attempt + 1}/{attempts}).")
        time.sleep(wait)
    r.raise_for_status()
    hits = r.json().get("hits", [])
    cache[term.lower()] = {"time": time.time(), "hits": hits}
    CACHE_FILE.parent.mkdir(exist_ok=True)
    CACHE_FILE.write_text(json.dumps(cache), encoding="utf-8")
    return hits


def pixabay_file(term: str, key: str) -> str | None:
    """URL of the best file for a search term: vertical HD if any, else landscape >=1080p (cropped later)."""
    files = [f for hit in pixabay_search(term, key) for f in hit.get("videos", {}).values() if f.get("url")]
    portrait = [f for f in files if f["height"] > f["width"] and f["height"] >= 1280]
    if portrait:
        return min(portrait, key=lambda f: abs(f["height"] - 1920))["url"]
    landscape = [f for f in files if f["height"] >= 1080]  # center-cropped to 9:16 by fit_clip
    if landscape:
        return min(landscape, key=lambda f: f["height"])["url"]  # 1080p, not 4K: smaller download
    return None


def pexels_file(term: str, key: str) -> str | None:
    """URL of the best vertical HD file for a search term, or None."""
    r = requests.get(PEXELS, params={"query": term, "orientation": "portrait", "per_page": 10, "size": "medium"},
                     headers={"Authorization": key}, timeout=30)
    r.raise_for_status()
    files = [f for v in r.json().get("videos", []) for f in v.get("video_files", [])
             if f.get("file_type") == "video/mp4" and f.get("height", 0) > f.get("width", 1) and f.get("height", 0) >= 1280]
    if not files:
        return None
    return min(files, key=lambda f: abs(f["height"] - 1920))["link"]


def download(url: str, path: Path) -> Path:
    with requests.get(url, stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(path, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
    return path


def duration(path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return float(json.loads(out)["format"]["duration"])


def fit_clip(src, seconds: float, dst: Path) -> Path:
    """Trim, or slow down (max 1.6x) and loop, to exactly `seconds`; scale/crop to 1080x1920 at 30 fps."""
    stretch = min(max(seconds / duration(src), 1.0), MAX_SLOWDOWN)
    subprocess.run([
        "ffmpeg", "-loglevel", "error", "-y", "-stream_loop", "-1", "-i", str(src), "-t", f"{seconds:.2f}", "-an",
        "-vf", f"setpts={stretch:.3f}*PTS,scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:1920,fps=30",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", str(dst),
    ], check=True)
    return dst


def stock_url(term: str, v: dict) -> str | None:
    """Try Pixabay, then Pexels, with whichever keys are configured."""
    url = None
    if v.get("pixabay_api_key"):
        url = pixabay_file(term, v["pixabay_api_key"])
    if not url and v.get("pexels_api_key"):
        url = pexels_file(term, v["pexels_api_key"])
    return url


def ken_burns(image, seconds: float, dst: Path, zoom_in: bool = True) -> Path:
    """Turn a still into a moving 1080x1920 clip with a slow, smooth zoom."""
    frames = max(1, round(seconds * 30))
    step = 0.15 / frames  # 15% zoom over the clip
    zoom = f"1+{step}*on" if zoom_in else f"1.15-{step}*on"
    subprocess.run([
        "ffmpeg", "-loglevel", "error", "-y", "-loop", "1", "-i", str(image), "-t", f"{seconds:.2f}", "-vf",
        # upscale first so the zoom moves smoothly instead of in 1-pixel jumps
        "scale=2160:3840:force_original_aspect_ratio=increase:flags=lanczos,crop=2160:3840,"
        f"zoompan=z='{zoom}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=30",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", str(dst),
    ], check=True)
    return dst


def run(cfg: dict, state: dict, run_dir) -> dict:
    v = cfg.get("visuals", {})
    ai_stills = state.get("animate", {}).get("stills", {})
    has_stock = bool(v.get("pixabay_api_key") or v.get("pexels_api_key"))
    ai_clips = state.get("animate", {}).get("clips", {})
    rate = state["sound"]["voice_rate"]
    out_dir = Path(run_dir) / "clips"
    out_dir.mkdir(exist_ok=True)
    materials, previous = [], None
    for i, seg in enumerate(state["script"]["segments"]):
        seconds = segment_seconds(seg["text"], rate)
        src, kind = ai_clips.get(str(i)), "3d"
        if not src and ai_stills.get(str(i)):
            clip = ken_burns(ai_stills[str(i)], seconds, out_dir / f"seg{i:02d}.mp4", zoom_in=i % 2 == 0)
            materials.append({"segment": i, "file": str(clip), "seconds": round(seconds, 2), "kind": "3d-still"})
            log("visuals", f"segment {i}: 3d-still, {seconds:.1f}s")
            previous = clip
            continue
        if not src and has_stock:
            kind = "stock"
            for term in seg.get("search_terms", []):
                try:
                    url = stock_url(term, v)
                    if url:
                        src = download(url, out_dir / f"stock{i:02d}.mp4")
                        break
                except requests.RequestException as e:  # never let stock footage stop the video
                    log("visuals", f"segment {i}: stock search for '{term}' failed ({e}); trying the next option.")
        if not src:
            if not previous:
                log("visuals", f"segment {i}: no footage found, skipping.")
                continue
            src, kind = previous, "reused"
        previous = src
        clip = fit_clip(src, seconds, out_dir / f"seg{i:02d}.mp4")
        materials.append({"segment": i, "file": str(clip), "seconds": round(seconds, 2), "kind": kind})
        log("visuals", f"segment {i}: {kind}, {seconds:.1f}s")
    if not materials:
        raise RuntimeError("No footage at all. Enable the animate agent on a GPU (or set a stock-footage key).")
    return {"materials": materials}
