"""Agent 6 - Visuals.

Builds one moving clip per script line, in order of preference:
  1. the animate agent's clip: the line's real photo brought to life, or its 3D scene;
  2. for a photo line without a clip: the real photo with a slow zoom (blurred fill);
  3. stock video, if a Pixabay or Pexels key is set;
  4. the animate agent's 3D still with a slow zoom (local GPUs only);
  5. the previous line's footage.
Every clip is cut to exactly its line's recorded narration and to 1080x1920, so the picture
follows the voice. Each segment's on-screen label (key number or term) is burned in near
the top, so the video still teaches on mute.
"""
import json
import os
import re
import shutil
import subprocess
import textwrap
import time
from pathlib import Path

import requests

from .common import ROOT, USER_AGENT, ask_vision_json, fetch, log, segment_seconds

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


def pixabay_candidates(term: str, key: str, n: int = 5) -> list[dict]:
    """Top HD clips for a term: {id, url, thumb, portrait, height}. Sharpest usable file per clip:
    vertical >=1920 tall, else 4K landscape (crops to a sharp 9:16), else 1080p landscape."""
    out = []
    for hit in pixabay_search(term, key):
        files = [f for f in hit.get("videos", {}).values() if f.get("url")]
        portrait = [f for f in files if f["height"] > f["width"] and f["height"] >= 1280]
        land4k = [f for f in files if f["height"] >= 2160]
        land = [f for f in files if f["height"] >= 1080]
        pick = (max(portrait, key=lambda f: f["height"]) if portrait else
                min(land4k, key=lambda f: f["height"]) if land4k else
                min(land, key=lambda f: f["height"]) if land else None)
        if pick:
            thumb = pick.get("thumbnail") or next((f.get("thumbnail") for f in files if f.get("thumbnail")), "")
            out.append({"id": f"pixabay-{hit.get('id')}", "url": pick["url"], "thumb": thumb,
                        "portrait": pick["height"] > pick["width"], "height": pick["height"]})
    out.sort(key=lambda c: (not c["portrait"], -c["height"]))  # vertical HD first
    return out[:n]


def pexels_candidates(term: str, key: str, n: int = 5) -> list[dict]:
    r = requests.get(PEXELS, params={"query": term, "orientation": "portrait", "per_page": 10, "size": "medium"},
                     headers={"Authorization": key}, timeout=30)
    r.raise_for_status()
    out = []
    for v in r.json().get("videos", []):
        files = [f for f in v.get("video_files", []) if f.get("file_type") == "video/mp4"
                 and f.get("height", 0) > f.get("width", 1) and f.get("height", 0) >= 1280]
        if files:
            best = min(files, key=lambda f: abs(f["height"] - 1920))
            out.append({"id": f"pexels-{v.get('id')}", "url": best["link"], "thumb": v.get("image", ""),
                        "portrait": True, "height": best["height"]})
    return out[:n]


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


def fit_clip(src: Path, seconds: float, dst: Path, max_slow: float = 1.35) -> Path:
    """A moving clip made to fill exactly `seconds` at 1080x1920, 30 fps: cropped to fill the frame, slowed a
    little (up to max_slow) if it is short, and holding its last frame only if it is shorter still."""
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(src)],
                         capture_output=True, text=True).stdout.strip()
    length = float(out or 0) or seconds
    slow = min(max_slow, max(1.0, seconds / length))
    hold = max(0.0, seconds - length * slow)
    vf = (f"setpts={slow:.4f}*PTS,scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
          f"fps=30,tpad=stop_mode=clone:stop_duration={hold + 0.1:.3f},format=yuv420p,setsar=1")
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(src), "-vf", vf, "-t", f"{seconds:.3f}", "-an",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", str(dst)], check=True)
    return dst


def ken_burns(image, seconds: float, dst: Path, zoom_in: bool = True, move: str = "") -> Path:
    """Turn a still into a moving 1080x1920 clip with a slow, smooth camera move, eased in and out:
    move = in / out (zoom) or up / down / left / right (pan across a slightly enlarged picture)."""
    move = move or ("in" if zoom_in else "out")
    frames = max(1, round(seconds * 30))
    ease = f"(3*pow(on/{frames},2)-2*pow(on/{frames},3))"  # smoothstep 0..1: starts and stops gently
    z, x, y = "1.12", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    if move == "in":
        z = f"1+0.15*{ease}"
    elif move == "out":
        z = f"1.15-0.15*{ease}"
    elif move in ("left", "right"):
        x = f"(iw-iw/zoom)*{ease if move == 'right' else '(1-' + ease + ')'}"
    elif move in ("up", "down"):
        y = f"(ih-ih/zoom)*{ease if move == 'down' else '(1-' + ease + ')'}"
    subprocess.run([
        "ffmpeg", "-loglevel", "error", "-y", "-loop", "1", "-i", str(image), "-t", f"{seconds:.2f}", "-vf",
        # upscale first so the move is smooth instead of in 1-pixel jumps
        "scale=2160:3840:force_original_aspect_ratio=increase:flags=lanczos,crop=2160:3840,"
        f"zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s=1080x1920:fps=30",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", str(dst),
    ], check=True)
    return dst


MATCH_SYSTEM = """You check whether a frame from a short educational video shows what the narrator is
saying at that moment. Viewers get confused when the picture does not match the words. Be strict about
the subject (the object, place, animal or person named) but not about style. Reply in JSON."""


def middle_frame(video: Path) -> bytes:
    """A JPEG of the clip's middle frame, small enough for a quick check."""
    out = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", f"{max(0.1, duration(video) / 2):.2f}", "-i", str(video),
                          "-frames:v", "1", "-vf", "scale=360:-2", "-f", "image2", "-c:v", "mjpeg", "-"],
                         capture_output=True, check=True).stdout
    return out


def match_score(cfg: dict, video: Path, line: str, scene: str = "") -> float:
    """0-10: how well the clip shows what this line says (10 when checking is off or unavailable)."""
    if not cfg.get("visuals", {}).get("check_match", True):
        return 10.0
    try:
        frame = middle_frame(video)
    except subprocess.CalledProcessError:
        return 0.0
    answer = ask_vision_json(cfg, MATCH_SYSTEM, (
        f'Narration at this moment: "{line}"\n' + (f"Intended picture: {scene}\n" if scene else "") +
        'Return JSON: {"shows": "what the frame actually shows, in a few words", '
        '"score": 0-10 (10 = clearly shows what is said, 5 = loosely related, 0 = unrelated or broken)}'), frame)
    if not answer:
        return 10.0
    try:
        score = float(answer.get("score", 10))
    except (TypeError, ValueError):
        score = 10.0
    log("visuals", f"  match {score:g}/10: shows {str(answer.get('shows', '?'))[:60]}")
    return score


PICK_SYSTEM = """You pick background footage for a short educational video. The picture must show what the
narrator is saying at that moment, clearly and in good quality, so viewers instantly see the connection.
Reject footage that only matches a word loosely, shows a different subject, or looks low quality.
Score 2 or less if a brand name or logo is clearly readable. Reply in JSON."""


def thumb_bytes(url: str) -> bytes | None:
    try:
        r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=30)
        r.raise_for_status()
        return r.content
    except requests.RequestException:
        return None


def pick_footage(cfg: dict, line: str, scene: str, candidates: list[dict]) -> tuple[dict | None, float]:
    """One vision request for all candidates' preview frames: the best match and its 0-10 score."""
    from .common import gemini_chat
    llm = cfg["llm"]
    thumbs = [(c, t) for c in candidates if c.get("thumb") and (t := thumb_bytes(c["thumb"]))]
    if not thumbs:
        return (candidates[0], 6.0) if candidates else (None, 0.0)
    if llm.get("provider") != "gemini" or not llm.get("api_key") or not cfg.get("visuals", {}).get("check_match", True):
        return thumbs[0][0], 6.0
    import base64
    parts = [{"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(t).decode()}} for _, t in thumbs]
    prompt = (f'Narration: "{line}"\nWanted on screen: {scene or "what the narration says"}\n'
              f"These are {len(thumbs)} candidate clips, images 1 to {len(thumbs)} in order.\n"
              'Return JSON: {"scores": [one 0-10 score per image, in order], "best": 1-based number of the best image}')
    try:
        body_text = gemini_chat({**llm, "_parts": parts}, PICK_SYSTEM, prompt)
        from .common import gemini_model
        if "lite" in gemini_model(llm):  # too weak a judge (it once passed raw meat as onions): don't trust it
            log("visuals", "  only a lite model is left today; not using stock footage it picked.")
            return None, 0.0
        answer = json.loads(body_text)
        scores = [float(x) for x in answer.get("scores", [])][: len(thumbs)]
    except (requests.RequestException, ValueError, TypeError, KeyError, IndexError) as e:
        log("visuals", f"  footage check unavailable ({e}); not using unchecked footage.")
        return None, 0.0
    if not scores:
        return thumbs[0][0], 6.0
    best = max(range(len(scores)), key=lambda k: scores[k])
    log("visuals", f"  footage scores {scores} -> #{best + 1}")
    return thumbs[best][0], scores[best]


USED_FOOTAGE: set = set()  # one video shouldn't show the same stock clip twice


def find_stock(cfg: dict, seg: dict, out_dir: Path, i: int, min_score: float = 6) -> Path | None:
    """The real HD stock clip that best shows what this line says, if one scores at least min_score."""
    v = cfg.get("visuals", {})
    if not (v.get("pixabay_api_key") or v.get("pexels_api_key")):
        return None
    candidates = []
    for term in seg.get("search_terms", [])[:2]:
        try:
            if v.get("pexels_api_key"):
                candidates += pexels_candidates(term, v["pexels_api_key"], 3)
            if v.get("pixabay_api_key"):
                candidates += pixabay_candidates(term, v["pixabay_api_key"], 4)
        except requests.RequestException as e:
            log("visuals", f"segment {i}: stock search for '{term}' failed ({e}).")
    candidates = [c for c in {c["id"]: c for c in candidates}.values() if c["id"] not in USED_FOOTAGE][:8]
    if not candidates:
        return None
    best, score = pick_footage(cfg, seg["text"], seg.get("scene", ""), candidates)
    if not best or score < min_score:
        log("visuals", f"segment {i}: no stock clip shows this line well enough ({score:g}/10).")
        return None
    USED_FOOTAGE.add(best["id"])
    try:
        return download(best["url"], out_dir / f"stock{i:02d}.mp4")
    except requests.RequestException as e:
        log("visuals", f"segment {i}: download failed ({e}).")
        return None


def poster(image, dst: Path) -> Path:
    """Fit a photo/diagram on a 2160x3840 canvas over a blurred copy of itself (nothing gets cropped off)."""
    subprocess.run([
        "ffmpeg", "-loglevel", "error", "-y", "-i", str(image), "-filter_complex",
        "[0:v]scale=2160:3840:force_original_aspect_ratio=increase,crop=2160:3840,boxblur=40:5,eq=brightness=-0.12[bg];"
        "[0:v]scale=2040:3400:force_original_aspect_ratio=decrease:flags=lanczos[fg];"
        "[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p",
        "-frames:v", "1", str(dst),
    ], check=True)
    return dst


def image_clip(img: dict, seconds: float, out_dir: Path, i: int) -> Path:
    raw = out_dir / f"img{i:02d}{Path(img['url']).suffix.split('?')[0] or '.jpg'}"
    raw.write_bytes(fetch(img["url"]).content)
    framed = poster(raw, out_dir / f"img{i:02d}_framed.png")
    return ken_burns(framed, seconds, out_dir / f"seg{i:02d}.mp4", zoom_in=i % 2 == 0)


def add_label(clip: Path, text: str, font_file: str) -> Path:
    """Burn the segment's key number/term near the top of its clip."""
    work = clip.parent
    shutil.copy(font_file, work / "labelfont.ttf")
    text = re.sub(r"~\s*", "about ", text)  # the caption font has no tilde: "~4x" would read as "-4x"
    (work / "label.txt").write_text("\n".join(textwrap.wrap(text.upper(), 18)), encoding="utf-8")
    out = work / f"labelled_{clip.name}"
    subprocess.run([
        "ffmpeg", "-loglevel", "error", "-y", "-i", clip.name, "-vf",
        "drawtext=fontfile=labelfont.ttf:textfile=label.txt:expansion=none:fontsize=72:fontcolor=white:line_spacing=10:"
        "box=1:boxcolor=0x1a1a2e@0.72:boxborderw=24:x=(w-text_w)/2:y=h*0.13",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", out.name,
    ], check=True, cwd=work)  # relative names avoid ffmpeg path escaping (e.g. "C:" on Windows)
    out.replace(clip)
    return clip


def run(cfg: dict, state: dict, run_dir) -> dict:
    v = cfg.get("visuals", {})
    images = state.get("research", {}).get("images", [])
    font = cfg.get("render", {}).get("hook_font_file") or os.environ.get("SHORTS_HOOK_FONT", "")
    font = font if font and Path(font).exists() else ""
    ai_stills = state.get("animate", {}).get("stills", {})
    has_stock = v.get("stock", True) and bool(v.get("pixabay_api_key") or v.get("pexels_api_key"))
    ai_clips = state.get("animate", {}).get("clips", {})
    rate = state["sound"]["voice_rate"]
    out_dir = Path(run_dir) / "clips"
    out_dir.mkdir(exist_ok=True)
    animated_photos = set(state.get("animate", {}).get("animated_photos", []))
    timed = state["sound"].get("segments") or []
    materials, previous = [], None

    stock_found = state.get("animate", {}).get("stock", {})
    min_score = v.get("min_match_score", 6)

    used_photos = {s["image"] for s in state["script"]["segments"] if isinstance(s.get("image"), int)}
    spare_photos = [k for k in range(len(images)) if k not in used_photos]

    start = 0.0
    for i, seg in enumerate(state["script"]["segments"]):
        seconds = timed[i]["seconds"] if i < len(timed) else segment_seconds(seg["text"], rate)
        # the hook text sits at the top for the first 3 s, so labels only start after it
        label = (seg.get("on_screen") or "").strip() if font and start >= 3.0 else ""
        start += seconds
        dst = out_dir / f"seg{i:02d}.mp4"
        has_photo = isinstance(seg.get("image"), int) and seg["image"] < len(images)

        # Candidates in order of preference; each is tried, checked against the words, and the first good
        # match wins (else the best-scoring one). Real photos are trusted: they were chosen for this line.
        def ai_clip():
            if ai_clips.get(str(i)):
                kind = "photo-motion" if str(i) in animated_photos else "3d"
                return fit_clip(ai_clips[str(i)], seconds, dst), kind
        def stock_clip():
            src = stock_found.get(str(i)) or (find_stock(cfg, seg, out_dir, i, min_score) if has_stock else None)
            if src:
                return fit_clip(src, seconds, out_dir / f"seg{i:02d}_stock.mp4"), "stock"
        def photo_clip():
            if has_photo:
                return image_clip(images[seg["image"]], seconds, out_dir, i), "image"
        def topic_stock():  # broader real footage of the video's subject, e.g. "Image stabilization"
            if not has_stock:
                return None
            terms = [t for t in [state.get("trend", {}).get("main_subject")] + state.get("trend", {}).get("search_keywords", [])[:2] if t]
            src = find_stock(cfg, {**seg, "search_terms": list(dict.fromkeys(terms))}, out_dir, 100 + i, min_score)
            if src:
                return fit_clip(src, seconds, out_dir / f"seg{i:02d}_topic.mp4"), "stock"
        def still_clip():
            if ai_stills.get(str(i)):
                return ken_burns(ai_stills[str(i)], seconds, out_dir / f"seg{i:02d}_still.mp4", zoom_in=i % 2 == 0), "3d-still"

        # moving video of the topic first; a still photo (slow zoom) only when no video shows this line
        order = [ai_clip, stock_clip, photo_clip, topic_stock, still_clip] if str(i) in animated_photos else \
                [stock_clip, ai_clip, topic_stock, photo_clip, still_clip]
        best, best_score = None, -1.0
        for make in order:
            try:
                made = make()
            except (requests.RequestException, subprocess.CalledProcessError) as e:
                log("visuals", f"segment {i}: {make.__name__} failed ({e}).")
                continue
            if not made:
                continue
            clip, kind = made
            score = 10.0 if kind in ("image", "photo-motion", "stock") else match_score(cfg, clip, seg["text"], seg.get("scene", ""))
            if score > best_score:
                best, best_score = made, score
            if score >= min_score:
                break
        if (not best or best_score < 4) and spare_photos:  # an unused photo of the topic beats repeating a shot
            k = spare_photos.pop(0)
            try:
                best, best_score = (image_clip(images[k], seconds, out_dir, i), "image"), 5.0
            except (requests.RequestException, subprocess.CalledProcessError) as e:
                log("visuals", f"segment {i}: spare photo failed ({e}).")
        if previous and (not best or best_score < 4):  # never show clearly unrelated footage
            best, best_score = (fit_clip(previous, seconds, dst), "reused"), 5.0
        if not best:
            log("visuals", f"segment {i}: no footage found, skipping.")
            continue
        clip, kind = best
        if clip != dst:
            shutil.move(str(clip), dst)
            clip = dst
        previous = clip
        if label:  # keep an unlabelled copy, in case the next line has to reuse this footage
            previous = out_dir / f"plain{i:02d}.mp4"
            shutil.copy(clip, previous)
            add_label(clip, label, font)
        materials.append({"segment": i, "file": str(clip), "seconds": round(seconds, 3), "kind": kind,
                          "match": best_score})
        log("visuals", f"segment {i}: {kind}, {seconds:.1f}s")

    if not materials:
        raise RuntimeError("No footage at all. Enable the animate agent on a GPU (or set a stock-footage key).")
    return {"materials": materials}
