"""Agent 4 - Voice.

Records the narration, one audio file per script segment, so every clip can be cut to exactly
the length of its line. Engines (sound.engine):
  "chatterbox"  expressive open-source voice (Resemble AI Chatterbox) on a Modal GPU;
  "elevenlabs"  paid, the most natural voice (needs sound.elevenlabs_api_key);
  "edge"        free Microsoft Edge voice, also the automatic fallback if another engine fails.
If the narration runs past the Shorts limit it is sped up slightly (max 1.2x, pitch kept).
With render.engine = "mpt" (the old MoneyPrinterTurbo renderer) the voice is made there instead.
"""
import base64
import json
import re
import subprocess
from pathlib import Path

import requests

from .common import WORDS_PER_SECOND, log

GAP = 0.35  # a breath after each line, so it sounds like someone telling a story, not reading a list
# Voice polish for phone speakers: cut rumble, slightly less boxiness, more presence and air, even level.
POLISH = ("highpass=f=80,equalizer=f=250:t=q:w=1.2:g=-2,equalizer=f=3500:t=q:w=1:g=3,"
          "equalizer=f=9000:t=h:w=1:g=2,acompressor=threshold=-20dB:ratio=3:attack=5:release=90:makeup=2,"
          "alimiter=limit=0.95")


def legacy_settings(cfg: dict, state: dict) -> dict:
    """render.engine = "mpt": MoneyPrinterTurbo makes the Edge voice itself; only check the length here."""
    s = cfg.get("sound", {})
    max_seconds = cfg["render"].get("max_seconds", 60)
    rate = float(s.get("rate", 1.0))
    words = len(state["script"]["script"].split())
    estimate = words / (WORDS_PER_SECOND * rate)
    if estimate > max_seconds:
        needed = words / (WORDS_PER_SECOND * max_seconds)
        if needed > 1.2:
            raise RuntimeError(f"Script (~{estimate:.0f}s) is too long for {max_seconds}s; lower script.target_words.")
        log("sound", f"Speeding voice from {rate} to {needed:.2f} to fit {max_seconds}s.")
        rate = round(needed + 0.01, 2)
    bgm_file = s.get("bgm_file", "")
    out = {
        "voice_name": s.get("voice", "en-US-AndrewMultilingualNeural-Male"),
        "voice_rate": rate,
        "bgm_type": "custom" if bgm_file else "random",
        "bgm_file": bgm_file,
        "bgm_volume": s.get("bgm_volume", 0.15),
        "estimated_seconds": round(words / (WORDS_PER_SECOND * rate), 1),
    }
    log("sound", f"Voice {out['voice_name']} @ {rate}x, ~{out['estimated_seconds']}s, music: {bgm_file or 'random'}")
    return out


def duration(path) -> float:
    """Seconds of audio actually in the file (decoded, so a wrong header can't throw the timing off)."""
    pcm = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(path), "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
                         capture_output=True, check=True).stdout
    return len(pcm) / 32000


def said_right(path, text: str) -> bool | None:
    """Listen to a recorded line: does it say (nearly) all the script's words? None if no listener is available."""
    from .compile import whisper_words
    heard = whisper_words(str(path))
    if heard is None:
        return None
    norm = lambda t: re.findall(r"[a-z0-9]+", t.lower())
    wanted, got = norm(text), norm(" ".join(w["word"] for w in heard))
    found = sum(1 for w in wanted if w in got)
    return found >= 0.8 * len(wanted)


# ---- engines: each returns [(audio bytes, file suffix, words or None)] in segment order ----------------

def edge_voice(texts: list[str], s: dict) -> list:
    import edge_tts

    voice = s.get("voice", "en-US-AndrewMultilingualNeural")
    voice = voice.removesuffix("-Male").removesuffix("-Female")  # MoneyPrinterTurbo-style names
    rate = f"{round((float(s.get('rate', 1.0)) - 1) * 100):+d}%"
    out = []
    for text in texts:
        audio, words = b"", []
        for chunk in edge_tts.Communicate(text, voice, rate=rate, boundary="WordBoundary").stream_sync():
            if chunk["type"] == "audio":
                audio += chunk["data"]
            elif chunk["type"] == "WordBoundary":
                start = chunk["offset"] / 1e7
                words.append({"word": chunk["text"], "start": round(start, 3),
                              "end": round(start + chunk["duration"] / 1e7, 3)})
        if not audio:
            raise RuntimeError("Edge returned no audio")
        out.append((audio, ".mp3", words or None))
    return out


ELEVEN = "https://api.elevenlabs.io/v1"


def elevenlabs_voice_id(s: dict) -> str:
    """The configured voice if this account has it, else a narration-style premade voice."""
    headers = {"xi-api-key": s["elevenlabs_api_key"]}
    voices = requests.get(f"{ELEVEN}/voices", headers=headers, timeout=60).json().get("voices", [])
    ids = {v["voice_id"] for v in voices}
    wanted = s.get("elevenlabs_voice_id", "")
    if wanted in ids:
        return wanted
    by_use = [v for v in voices if "narrat" in json.dumps(v.get("labels", {})).lower()] or voices
    if not by_use:
        raise RuntimeError("This ElevenLabs account has no voices available")
    log("sound", f"Using ElevenLabs voice {by_use[0].get('name')}")
    return by_use[0]["voice_id"]


def elevenlabs_voice(texts: list[str], s: dict) -> list:
    out, voice = [], elevenlabs_voice_id(s)
    for text in texts:
        r = requests.post(
            f"{ELEVEN}/text-to-speech/{voice}/with-timestamps",
            headers={"xi-api-key": s["elevenlabs_api_key"]}, timeout=120,
            params={"output_format": s.get("elevenlabs_format", "mp3_44100_128")},  # 192k needs the Creator plan
            json={"text": text, "model_id": s.get("elevenlabs_model", "eleven_multilingual_v2"),
                  "voice_settings": {"stability": 0.4, "similarity_boost": 0.75, "style": 0.35,
                                     "speed": s.get("elevenlabs_speed", 1.0)}})  # 0.7-1.2; 1.0 = the voice's own pace
        r.raise_for_status()
        data = r.json()
        a = data.get("alignment") or {}
        words, current = [], None
        for ch, start, end in zip(a.get("characters", []), a.get("character_start_times_seconds", []),
                                  a.get("character_end_times_seconds", [])):
            if ch.isspace():
                current = None
                continue
            if current is None:
                current = {"word": "", "start": start, "end": end}
                words.append(current)
            current["word"] += ch
            current["end"] = end
        out.append((base64.b64decode(data["audio_base64"]), ".mp3", words or None))
    return out


def chatterbox_voice(cfg: dict, texts: list[str], s: dict) -> list:
    from . import gpu

    if not gpu.use_modal(cfg):
        raise RuntimeError("the Chatterbox voice needs Modal (modal.enabled = true)")
    if gpu.todays_gpu_seconds(cfg, 300) < 120:
        raise RuntimeError("no GPU budget left this month")
    sample = Path(s["voice_sample"]).read_bytes() if s.get("voice_sample") else None
    # calm, even delivery (cfg 0.5 is the most stable); the pace is set afterwards by retiming
    settings = {"exaggeration": s.get("exaggeration", 0.5), "cfg_weight": s.get("cfg_weight", 0.5),
                "temperature": s.get("temperature", 0.7), "seed": s.get("seed", 0)}
    wavs = gpu.on_modal_metered(cfg, "make_voice", texts, settings, sample)
    return [(w, ".wav", None) for w in wavs]


# ---- post-processing -----------------------------------------------------------------------------

def finish(raw: Path, dst: Path, trim: bool) -> Path:
    """48 kHz mono wav; silence trimmed at both ends (engines without word timings); a short gap after."""
    filters = []
    if trim:
        filters += ["silenceremove=start_periods=1:start_threshold=-45dB",
                    "areverse", "silenceremove=start_periods=1:start_threshold=-45dB", "areverse"]
    filters += [POLISH, f"apad=pad_dur={GAP}"]
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(raw), "-af", ",".join(filters),
                    "-ar", "48000", "-ac", "1", str(dst)], check=True)
    return dst


def record(cfg: dict, texts: list[str], engine: str) -> list:
    s = cfg.get("sound", {})
    if engine == "chatterbox":
        return chatterbox_voice(cfg, texts, s)
    if engine == "elevenlabs":
        return elevenlabs_voice(texts, s)
    return edge_voice(texts, s)


def save(takes: list, out_dir: Path, first: int = 0) -> list[dict]:
    segments = []
    for i, (audio, suffix, words) in enumerate(takes, start=first):
        raw = out_dir / f"raw{i:02d}{suffix}"
        raw.write_bytes(audio)
        wav = finish(raw, out_dir / f"seg{i:02d}.wav", trim=words is None)
        raw.unlink()
        segments.append({"file": str(wav), "seconds": duration(wav), "words": words})
    return segments


def take_all(cfg: dict, texts: list[str], engine: str, out_dir: Path) -> list[dict]:
    """Record every line, then listen to each one: a garbled or cut-off line is recorded again once."""
    segments = save(record(cfg, texts, engine), out_dir)
    if engine == "edge":  # the Edge voice reads text exactly (and gives word timings)
        return segments
    for attempt in range(2):
        bad = [i for i, seg in enumerate(segments) if said_right(seg["file"], texts[i]) is False]
        if not bad:
            return segments
        if attempt == 1:
            raise RuntimeError(f"lines {bad} still don't say their script after a retake")
        log("sound", f"Lines {bad} don't say what the script says; recording them again.")
        retry = {**cfg, "sound": {**cfg.get("sound", {}), "seed": cfg.get("sound", {}).get("seed", 0) + 1}}
        for i, take in zip(bad, record(retry, [texts[i] for i in bad], engine)):
            segments[i] = save([take], out_dir, first=i)[0]
    return segments


def run(cfg: dict, state: dict, run_dir) -> dict:
    if cfg.get("render", {}).get("engine", "ffmpeg") == "mpt":
        return legacy_settings(cfg, state)
    s = cfg.get("sound", {})
    engine = s.get("engine", "edge")
    texts = [seg["text"] for seg in state["script"]["segments"]]
    out_dir = Path(run_dir) / "audio"
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        segments = take_all(cfg, texts, engine, out_dir)
    except Exception as e:  # never lose the day's video over the voice: fall back to the free Edge voice
        if engine == "edge":
            raise
        log("sound", f"{engine} voice failed ({e}); using the free Edge voice instead.")
        engine, segments = "edge", take_all(cfg, texts, "edge", out_dir)
    max_seconds = cfg["render"].get("max_seconds", 60) - 1.0
    total = sum(seg["seconds"] for seg in segments)
    # a medium, storytelling pace (~160 words a minute): slow a rushed voice down, but never past what fits
    words = sum(len(t.split()) for t in texts)
    wpm = words / max(total - GAP * len(segments), 1.0) * 60
    tempo = max(s.get("words_per_minute", 160) / wpm, 0.85) if wpm > s.get("words_per_minute", 160) * 1.05 else 1.0
    if total / tempo > max_seconds:
        tempo = total / max_seconds
    if tempo > 1.2:
        raise RuntimeError(f"Narration is {total:.0f}s, too long for a Short; lower script.target_words.")
    if abs(tempo - 1.0) > 0.02:
        log("sound", f"Voice was {wpm:.0f} words/min; retiming it {tempo:.2f}x.")
        for seg in segments:
            fast = Path(seg["file"]).with_suffix(".fast.wav")
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", seg["file"], "-af", f"atempo={tempo:.4f}",
                            str(fast)], check=True)
            fast.replace(seg["file"])
            seg["seconds"] = duration(seg["file"])
            if seg["words"]:
                seg["words"] = [{**w, "start": round(w["start"] / tempo, 3), "end": round(w["end"] / tempo, 3)}
                                for w in seg["words"]]
    for seg in segments:
        seg["seconds"] = round(seg["seconds"], 3)
    total = sum(seg["seconds"] for seg in segments)
    bgm_file = s.get("bgm_file", "")
    log("sound", f"{engine} voice: {len(segments)} lines, {total:.1f}s.")
    return {"engine": engine, "segments": segments, "total_seconds": round(total, 2),
            "voice_name": s.get("voice", "en-US-AndrewMultilingualNeural-Male"), "voice_rate": 1.0,
            "bgm_type": "custom" if bgm_file else "random", "bgm_file": bgm_file,
            "bgm_volume": s.get("bgm_volume", 0.15)}
