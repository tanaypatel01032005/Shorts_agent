"""Agent 3 - Scriptwriter.

Writes the Short "backwards from the swipe": several hook candidates using
different mechanisms, the strongest true one first, one idea per segment so the
picture changes every few seconds, and an ending that loops back to the start.
Also writes search-friendly title, description and tags.
"""
from .common import ask_llm_json, log

SYSTEM = """You write YouTube Shorts narration that viewers don't swipe away, and you never lie.
Rules:
- HOOK: write 5 candidate hooks using DIFFERENT mechanisms (curiosity gap, surprising specific number,
  contrarian, stakes, mistake/myth). Each must be true to the facts and under 15 words. Pick the one a
  stranger would most need to resolve; the narration starts with it. No "hey guys", no intro, no "in this video".
- Use ONLY the facts given. No made-up numbers.
- One idea per segment, one short spoken sentence each, so the picture can change every 2-4 seconds.
- Open a question early and pay it off before the end (the payoff must deliver what the hook promised).
- LOOP: the last sentence must lead naturally back into the first sentence, so the video replays smoothly.
- No "like and subscribe". No emojis, hashtags or stage directions in the narration.
Reply in JSON."""


def run(cfg: dict, state: dict, run_dir) -> dict:
    s = cfg.get("script", {})
    target = s.get("target_words", 75)
    lo, hi = int(target * 0.75), int(target * 1.25)
    research = state["research"]
    facts = "\n".join(f"- {f['fact']}" for f in research["facts"])
    user = (
        f"Topic: {state['trend']['topic']}\nAngle: {research.get('angle', '')}\n"
        f"Most surprising fact: {research['best_hook_fact']}\nFacts:\n{facts}\n\n"
        f"Language: {s.get('language', 'English')}. Total narration: about {target} words.\n"
        "Split the narration into 8-14 segments (one short sentence each). For each segment give:\n"
        "- search_terms: 1-2 short ENGLISH stock-footage search terms showing generic visuals "
        "(e.g. 'ocean waves', 'city night'), never people's names or brands;\n"
        "- scene: ONE English sentence describing a 3D animated shot that illustrates the line, built to stop "
        "the scroll: a vivid main subject DOING something with big visible motion (bursting, flying, spinning, "
        "transforming, zooming through), the setting, and a dynamic camera move. Make the first scene the most "
        "striking. No on-screen text, no real people, no logos.\n"
        "Also give:\n"
        "- primary_keyword: the 2-4 word phrase people would search for this topic;\n"
        "- title: starts with or contains the primary keyword in the first 40 characters, 40-60 characters, "
        "clear rather than clever, no hashtags, no clickbait the video doesn't pay off;\n"
        "- hook_text: the hook as big on-screen text, max 6 words, readable on mute;\n"
        "- description: first line states the value, primary keyword in the first two lines, 2-4 sentences;\n"
        "- tags: 5-10, the first one exactly the primary keyword.\n"
        'Return JSON: {"hook_candidates": [{"hook": "...", "mechanism": "..."}], "chosen_hook": "...", '
        '"primary_keyword": "...", "title": "...", "hook_text": "...", '
        '"segments": [{"text": "...", "search_terms": ["..."], "scene": "..."}], '
        '"description": "...", "tags": ["..."]}'
    )
    feedback = ""
    for _ in range(3):
        out = ask_llm_json(cfg, SYSTEM, user + feedback, ["title", "segments", "description", "chosen_hook"])
        segments = [seg for seg in out["segments"] if seg.get("text", "").strip()]
        script = " ".join(seg["text"].strip() for seg in segments)
        words = len(script.split())
        if lo <= words <= hi and segments:
            break
        feedback = f"\n\nYour last narration had {words} words. It MUST be between {lo} and {hi} words."
        log("script", f"Narration was {words} words; asking for a rewrite.")
    else:
        raise RuntimeError(f"Could not get a script between {lo} and {hi} words.")
    out["segments"] = segments
    out["script"] = script
    out["title"] = out["title"].strip()[:90]
    out["hook_text"] = " ".join((out.get("hook_text") or out["chosen_hook"]).split()[:6])
    out["description"] = out["description"].strip() + "\n\nSources:\n" + "\n".join(research.get("sources", []))
    tags = [t.strip("# ") for t in out.get("tags", []) if t.strip("# ")]
    keyword = (out.get("primary_keyword") or "").strip()
    if keyword:
        tags = [keyword] + [t for t in tags if t.lower() != keyword.lower()]
    out["tags"] = tags[:15]
    log("script", f"\"{out['title']}\" - {words} words, {len(segments)} segments, hook: {out['chosen_hook']}")
    return out
