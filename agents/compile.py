"""Agent 7 - Compiler and verifier.

render.engine = "ffmpeg" (default): joins the clips, lays the recorded narration over them, adds
big word-by-word captions that light up as each word is spoken (timed from the voice engine, or
by Whisper, or by word length), background music that ducks under the voice, the on-screen hook,
and loudness normalisation for phones.
render.engine = "mpt": the older MoneyPrinterTurbo server makes voice, captions and music.
Then the finished file is checked with ffprobe/ffmpeg.
"""
import difflib
import json
import math
import os
import random
import re
import shutil
import subprocess
import textwrap
import time
from pathlib import Path

import requests

from .common import dissolve_join, log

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


# ---- ffmpeg renderer -------------------------------------------------------------------------------

def norm(word: str) -> str:
    return re.sub(r"[^a-z0-9]", "", word.lower())


def spread(words: list[str], start: float, end: float) -> list[tuple]:
    """Times by word length (pauses after punctuation) when nothing better is known."""
    weights = [len(norm(w)) + 2 + (3 if re.search(r"[.,!?;:\u2014-]$", w) else 0) for w in words]
    total, t, out = sum(weights) or 1, start, []
    for w, wt in zip(words, weights):
        d = (end - start) * wt / total
        out.append((w, t, t + d))
        t += d
    return out


def assign_times(words: list[str], timed: list[dict] | None, length: float) -> list[tuple]:
    """Match the script's words (with punctuation) to timed words from the voice engine or Whisper."""
    if not timed:
        return spread(words, 0.0, length)
    known = {}
    sm = difflib.SequenceMatcher(None, [norm(w) for w in words], [norm(t["word"]) for t in timed], autojunk=False)
    for a, b, size in sm.get_matching_blocks():
        for k in range(size):
            known[a + k] = (timed[b + k]["start"], timed[b + k]["end"])
    out, i = [], 0
    while i < len(words):
        if i in known:
            out.append((words[i], *known[i]))
            i += 1
            continue
        j = i
        while j < len(words) and j not in known:
            j += 1
        start = out[-1][2] if out else 0.0
        end = known[j][0] if j in known else length
        out += spread(words[i:j], start, max(end, start + 0.05 * (j - i)))
        i = j
    return out


_whisper = {}


def whisper_words(path: str) -> list[dict] | None:
    """Word timings by listening to the audio (faster-whisper, small English model on CPU); None if unavailable."""
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return None
    try:
        if "model" not in _whisper:
            _whisper["model"] = WhisperModel(os.environ.get("SHORTS_WHISPER_MODEL", "base.en"), device="cpu", compute_type="int8")
        import numpy as np  # decode with ffmpeg ourselves: avoids PyAV version clashes
        pcm = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(path), "-f", "f32le", "-ac", "1", "-ar", "16000", "-"],
                             capture_output=True, check=True).stdout
        parts, _ = _whisper["model"].transcribe(np.frombuffer(pcm, np.float32), word_timestamps=True, language="en")
        return [{"word": w.word.strip(), "start": float(w.start), "end": float(w.end)} for p in parts for w in (p.words or [])] or None
    except Exception as e:  # e.g. the model can't be downloaded: fall back to word-length timing
        log("compile", f"Whisper timing unavailable ({e}); timing captions by word length.")
        return None


def timed_words(state: dict) -> list[tuple]:
    """(word, start, end) for the whole narration, in seconds from the start of the video."""
    out, offset = [], 0.0
    for seg, audio in zip(state["script"]["segments"], state["sound"]["segments"]):
        words = seg["text"].split()
        timed = audio.get("words") or whisper_words(audio["file"])
        speech_end = max(0.1, audio["seconds"] - 0.15)
        out += [(w, offset + s, offset + min(e, speech_end)) for w, s, e in assign_times(words, timed, speech_end)]
        offset += audio["seconds"]
    return out


def ass_time(t: float) -> str:
    cs = max(0, round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def captions_ass(words: list[tuple], font_family: str, r: dict) -> str:
    """Big 1-3 word captions; each word turns yellow as it is spoken, each chunk pops in."""
    size, per = r.get("font_size", 84), r.get("caption_words", 3)
    margin_v = round(1920 * (1 - r.get("subtitle_height_percent", 70) / 100))
    # Break at punctuation, or after `per` words, but never right after a little word like "the" or "your"
    # ("THE LENS THE" reads badly); a chunk may then grow by one word.
    small = {"a", "an", "the", "of", "to", "in", "on", "at", "and", "or", "but", "your", "my", "its", "their",
             "his", "her", "this", "that", "with", "for", "from", "by", "like", "when", "as", "is", "are", "so"}
    chunks, cur = [], []
    for w in words:
        cur.append(w)
        ends_phrase = re.search(r"[.,!?;:\u2014]$", w[0])
        dangling = norm(w[0]) in small and len(cur) <= per
        if ends_phrase or (len(cur) >= per and not dangling) or len(cur) > per:
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    lines = []
    for n, chunk in enumerate(chunks):
        start = chunk[0][1]
        end = chunks[n + 1][0][1] if n + 1 < len(chunks) else chunk[-1][2] + 0.4
        end = min(end, chunk[-1][2] + 0.6)
        text = ""
        for k, (word, ws, we) in enumerate(chunk):
            nxt = chunk[k + 1][1] if k + 1 < len(chunk) else we
            clean = re.sub(r"[{}\\]", "", word).upper()
            text += f"{{\\k{max(1, round((nxt - ws) * 100))}}}{clean} "
        lines.append(f"Dialogue: 0,{ass_time(start)},{ass_time(end)},Cap,,0,0,0,,"
                     f"{{\\fscx75\\fscy75\\t(0,90,\\fscx105\\fscy105)\\t(90,150,\\fscx100\\fscy100)}}{text.strip()}")
    return "\n".join([
        "[Script Info]", "ScriptType: v4.00+", "PlayResX: 1080", "PlayResY: 1920", "WrapStyle: 0",
        "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding",
        f"Style: Cap,{font_family},{size},&H0000E5FF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,1,0,1,7,3,2,"
        f"70,70,{margin_v},1", "",
        "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        *lines, ""])


def font_family(font_file: str) -> str:
    try:
        name = subprocess.run(["fc-scan", "--format", "%{family[0]}", font_file], capture_output=True, text=True).stdout.strip()
        return name or Path(font_file).stem
    except FileNotFoundError:
        return Path(font_file).stem


def pick_music(cfg: dict) -> str:
    s = cfg.get("sound", {})
    if s.get("bgm_file") and Path(s["bgm_file"]).exists():
        return s["bgm_file"]
    folder = s.get("music_dir") or os.environ.get("SHORTS_MUSIC_DIR", "")
    songs = sorted(Path(folder).glob("*.mp3")) if folder else []
    return str(random.choice(songs)) if songs else ""


SFX_DIR = Path(__file__).resolve().parent.parent / "assets" / "sfx"
BRAND_LOGO = Path(__file__).resolve().parent.parent / "assets" / "brand" / "logo.png"


def end_card(path: Path, font: str, r: dict) -> Path:
    """The last seconds: the picture dims and the channel's logo and name appear."""
    from PIL import Image, ImageDraw, ImageFilter, ImageFont

    card = Image.new("RGBA", (1080, 1920), (14, 22, 46, 205))
    size = 520
    logo = Image.open(BRAND_LOGO).convert("RGB").resize((size, size), Image.LANCZOS)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, size, size], fill=255)
    card.paste(logo, ((1080 - size) // 2, 560), mask.filter(ImageFilter.GaussianBlur(2)))
    d = ImageDraw.Draw(card)
    face = font if font and Path(font).exists() else "DejaVuSans-Bold.ttf"
    try:
        big, small = ImageFont.truetype(face, 104), ImageFont.truetype(face, 56)
    except OSError:
        big = small = ImageFont.load_default()
    name, tagline = r.get("channel_name", "Tiny LightBulb"), r.get("end_line", "Follow for more aha moments")
    w = d.textlength(name, font=big)
    d.text(((1080 - w) / 2, 1130), name, font=big, fill=(255, 255, 255), stroke_width=4, stroke_fill=(10, 15, 35))
    w = d.textlength(tagline, font=small)
    d.text(((1080 - w) / 2, 1270), tagline, font=small, fill=(255, 205, 64), stroke_width=3, stroke_fill=(10, 15, 35))
    card.save(path)
    return path


def cut_times(state: dict, materials: list[dict]) -> list[float]:
    """Seconds at which the picture cuts: between lines, and between the shots inside a line."""
    cuts, start = [], 0.0
    segments = state["script"]["segments"]
    for m in materials:
        if start > 0:
            cuts.append(start)
        shots = len([x for x in segments[m["segment"]].get("scenes") or [] if x])
        if shots > 1 and m.get("kind") == "3d":
            cuts += [start + m["seconds"] * k / shots for k in range(1, shots)]
        start += m["seconds"]
    return [round(t, 3) for t in cuts]


def render_ffmpeg(cfg: dict, state: dict, out_path: Path) -> Path:
    r, s = cfg["render"], cfg.get("sound", {})
    work = out_path.parent / "render"
    shutil.rmtree(work, ignore_errors=True)
    (work / "fonts").mkdir(parents=True)
    materials = state["visuals"]["materials"]
    used = {m["segment"] for m in materials}
    audio = [a for i, a in enumerate(state["sound"]["segments"]) if i in used]  # lines without footage are dropped
    (work / "clips.txt").write_text("".join(f"file '{Path(m['file']).resolve().as_posix()}'\n" for m in materials))
    (work / "voice.txt").write_text("".join(f"file '{Path(a['file']).resolve().as_posix()}'\n" for a in audio))
    run = lambda *args: subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *args], check=True, cwd=work)
    if r.get("transition", "dissolve") == "dissolve":  # soft cross-dissolves between lines, not hard cuts
        dissolve_join([m["file"] for m in materials], work / "video.mp4", r.get("dissolve_seconds", 0.4))
    else:
        run("-f", "concat", "-safe", "0", "-i", "clips.txt", "-c", "copy", "video.mp4")
    run("-f", "concat", "-safe", "0", "-i", "voice.txt", "-c:a", "pcm_s16le", "voice.wav")
    speech = sum(a["seconds"] for a in audio)
    font = r.get("hook_font_file") or os.environ.get("SHORTS_HOOK_FONT", "")
    # A proper ending: after the last word the picture holds, dims, and the channel's end card fades in
    # while the music finishes, instead of the video stopping dead on the last syllable.
    outro = r.get("outro_seconds", 2.5) if BRAND_LOGO.exists() else 0.0
    total = speech + outro

    filters = []
    vin = "[0:v]"
    if outro:
        filters.append(f"[0:v]tpad=stop_mode=clone:stop_duration={outro:.2f}[vx]")
        vin = "[vx]"
    if r.get("captions", True):
        if font and Path(font).exists():
            shutil.copy(font, work / "fonts" / Path(font).name)
            family = font_family(font)
        else:
            family = "DejaVu Sans"
        sub_state = {"script": {"segments": [state["script"]["segments"][i] for i in sorted(used)]},
                     "sound": {"segments": audio}}
        (work / "captions.ass").write_text(captions_ass(timed_words(sub_state), family, r), encoding="utf-8")
        filters.append(f"{vin}subtitles=captions.ass:fontsdir=fonts[vc]")
        vin = "[vc]"
    music = pick_music(cfg)
    inputs = ["-i", "video.mp4", "-i", "voice.wav"]
    if outro:
        end_card(work / "endcard.png", font, r)
        k = inputs.count("-i")
        inputs += ["-loop", "1", "-t", f"{outro:.2f}", "-i", "endcard.png"]
        filters += [f"[{k}:v]format=rgba,fade=in:st=0:d=0.6:alpha=1,setpts=PTS+{speech:.3f}/TB[ec]",
                    f"{vin}[ec]overlay=eof_action=pass:enable='gte(t,{speech:.3f})'[vo]"]
        vin = "[vo]"
    filters.append(f"{vin}null[v]")
    loud = "loudnorm=I=-14:TP=-1.5:LRA=11"
    beds = []  # extra sound under the voice: ducked music, then sound effects on the cuts
    if music:
        inputs += ["-stream_loop", "-1", "-i", music]
        m = inputs.count("-i") - 1
        filters += [f"[1:a]aresample=48000,apad=pad_dur={outro:.2f},asplit=2[voice][key]",
                    f"[{m}:a]aresample=48000,volume={s.get('bgm_volume', 0.08):.3f},"
                    f"afade=t=out:st={max(0, total - 2.0):.2f}:d=2.0[m]",
                    "[m][key]sidechaincompress=threshold=0.015:ratio=10:attack=15:release=350[duck]"]
        beds.append("[duck]")
    else:
        filters.append(f"[1:a]aresample=48000,apad=pad_dur={outro:.2f}[voice]")
    # a whoosh on each cut only if asked for (cut_sounds); the default is quiet, smooth transitions
    cuts = (cut_times(state, materials) + ([round(speech, 3)] if outro else [])) if r.get("cut_sounds", False) else []
    if r.get("sfx", True) and SFX_DIR.joinpath("whoosh.mp3").exists() and cuts:
        n = inputs.count("-i")  # index of the whoosh input
        inputs += ["-i", str(SFX_DIR / "whoosh.mp3"), "-i", str(SFX_DIR / "pop.mp3")]
        vol = s.get("sfx_volume", 0.35)
        filters.append(f"[{n}:a]aresample=48000,volume={vol:.2f},asplit={len(cuts)}" + "".join(f"[w{k}]" for k in range(len(cuts))))
        # the whoosh peaks ~0.3 s in, so it starts just before each cut
        filters += [f"[w{k}]adelay={max(0, round((t - 0.3) * 1000))}:all=1[d{k}]" for k, t in enumerate(cuts)]
        filters.append(f"[{n + 1}:a]aresample=48000,volume={vol * 0.8:.2f}[pop]")
        filters.append("[pop]" + "".join(f"[d{k}]" for k in range(len(cuts))) +
                       f"amix=inputs={len(cuts) + 1}:duration=longest:normalize=0[fx]")
        beds.append("[fx]")
    if beds:
        filters.append(f"[voice]{''.join(beds)}amix=inputs={len(beds) + 1}:duration=first:normalize=0,{loud}[a]")
    else:
        filters.append(f"[voice]{loud}[a]")
    vmap = "[v]"
    run(*inputs, "-filter_complex", ";".join(filters), "-map", vmap, "-map", "[a]", "-t", f"{total:.3f}",
        "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p", "-r", "30",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", "final.mp4")
    shutil.move(str(work / "final.mp4"), out_path)
    shutil.rmtree(work, ignore_errors=True)
    log("compile", f"Rendered {total:.1f}s with {'music' if music else 'no music'}, {len(cuts)} cut sounds "
                       "and word-by-word captions.")
    return out_path


def add_hook_text(video: Path, text: str, font_file: str, seconds: float = 3.0) -> Path:
    """Burn the hook as big text over the first seconds (most viewers start on mute)."""
    work = video.parent
    shutil.copy(font_file, work / "hookfont.ttf")
    (work / "hook.txt").write_text("\n".join(textwrap.wrap(text.upper(), 16)), encoding="utf-8")
    out = work / "with_hook.mp4"
    # relative file names (cwd=work) avoid ffmpeg's path escaping problems, e.g. "C:" on Windows
    subprocess.run([
        "ffmpeg", "-loglevel", "error", "-y", "-i", video.name, "-vf",
        "drawtext=fontfile=hookfont.ttf:textfile=hook.txt:expansion=none:fontsize=86:fontcolor=white:line_spacing=12:"
        "box=1:boxcolor=black@0.55:boxborderw=28:x=(w-text_w)/2:y=h*0.16:"
        f"enable='lt(t,{seconds})'",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "copy", out.name,
    ], check=True, cwd=work)
    out.replace(video)
    for f in ("hookfont.ttf", "hook.txt"):
        (work / f).unlink()
    return video


def stream_seconds(probe: dict, kind: str) -> float:
    stream = next((s for s in probe["streams"] if s["codec_type"] == kind), {})
    return float(stream.get("duration") or probe["format"]["duration"])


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
        "voice_as_long_as_picture": abs(stream_seconds(probe, "audio") - stream_seconds(probe, "video")) < 0.5,
    }
    return {"checks": checks, "duration": round(duration, 1), "mean_volume_db": mean_db,
            "passed": all(checks.values())}


def run(cfg: dict, state: dict, run_dir) -> dict:
    out_path = Path(run_dir) / "final.mp4"
    if not out_path.exists():
        if cfg["render"].get("engine", "ffmpeg") == "mpt":
            render(cfg, state, out_path)
        else:
            render_ffmpeg(cfg, state, out_path)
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
