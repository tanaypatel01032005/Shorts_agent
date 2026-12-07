"""Agent 4 - Sound.

Chooses the narration voice and background music, and checks the narration
will fit the Shorts length before we spend minutes rendering.
"""
from .common import WORDS_PER_SECOND, log


def run(cfg: dict, state: dict, run_dir) -> dict:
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
