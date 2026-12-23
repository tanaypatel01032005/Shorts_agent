"""Agent 3 - Scriptwriter.

Writes a 40-55 second mini-explainer that answers ONE question:
hook question -> quick setup -> the "why", step by step -> surprising payoff -> loop line.
Each segment gets an on-screen label (a number or key term, readable on mute) and a visual:
a real image from the research (when it shows the actual thing) or a 3D scene to generate.
A second pass grades the script and rewrites it once if it is a list of facts instead of an explanation.
"""
from .common import ask_llm_json, log

SYSTEM = """You write YouTube Shorts that teach one thing clearly, like the best science explainer channels.
Rules:
- HOOK: write 5 candidate hooks with DIFFERENT mechanisms (curiosity gap, surprising number, contrarian,
  stakes, myth). Each true to the facts, under 15 words. The narration starts with the strongest one.
  No "hey guys", no intro, no "in this video".
- STRUCTURE: hook (the question) -> setup (what you need to know, 1-2 lines) -> the WHY, step by step,
  each line building on the previous with words like "because", "so", "which means", "but" -> a
  surprising payoff that fully answers the hook -> a last line that leads back into the first line (loop).
- NEVER a list of disconnected facts or dates. Every line must help answer the hook question.
- Use ONLY the given facts and steps. No invented numbers.
- WRITE FOR THE EAR: short punchy sentences, one breath each; vary rhythm; use "you"; put the key
  word at the END of the sentence; use a dash or "..." where a dramatic pause helps; questions that
  make the viewer guess. Simple words a 14-year-old understands. No emojis, hashtags or stage directions.
- Do not say "like and subscribe".
Reply in JSON."""

CRITIC = """You are a strict YouTube Shorts editor. Judge whether a script teaches one clear idea.
Reply in JSON."""


def count_words(segments: list[dict]) -> int:
    return sum(len(seg["text"].split()) for seg in segments)


def trim_to_length(segments: list[dict], max_words: int) -> list[dict]:
    """Last resort: drop middle segments (never the hook or the looping last line) until it fits."""
    segments = list(segments)
    while count_words(segments) > max_words and len(segments) > 4:
        del segments[-2]
    return segments


def image_menu(images: list[dict]) -> str:
    if not images:
        return "(no images available: use scenes only)"
    return "\n".join(f"[{i}] {img['description']}" for i, img in enumerate(images))


def write(cfg: dict, user: str, lines: int, lo: int, hi: int, target: int, extra: str = "") -> dict:
    feedback, best, best_key = extra, None, None
    for _ in range(3):
        out = ask_llm_json(cfg, SYSTEM, user + feedback, ["title", "segments", "description", "chosen_hook"])
        out["segments"] = [seg for seg in out["segments"] if seg.get("text", "").strip()]
        words = count_words(out["segments"])
        last = out["segments"][-1]["text"].strip() if out["segments"] else ""
        finished = last.endswith((".", "!", "?")) and not last.endswith(("...", "\u2026"))
        key = (not finished, abs(words - target))  # a complete ending matters more than the word count
        if best is None or key < best_key:
            best, best_key = out, key
        if lo <= words <= hi and finished:
            break
        feedback = extra + (f"\n\nYour last answer had {len(out['segments'])} segments and {words} words. "
                            f"It MUST have about {lines} segments and {lo}-{hi} words in total.")
        if not finished:
            feedback += " The last line trailed off: end on a complete sentence that delivers the payoff."
        log("script", f"Narration was {words} words; asking for a rewrite.")
    return best


def critique(cfg: dict, question: str, script_text: str) -> dict:
    return ask_llm_json(cfg, CRITIC, (
        f"Question the video must answer: {question}\nScript:\n{script_text}\n\n"
        "Score 1-10: does a viewer clearly learn the answer and WHY? Is every line connected to the last "
        "(not a list of facts or dates)? Is the hook gripping and paid off?\n"
        'Return JSON: {"score": 0, "is_a_list_of_facts": false, "problems": ["..."], "fix": "how to rewrite it"}'),
        ["score"])


def run(cfg: dict, state: dict, run_dir) -> dict:
    s = cfg.get("script", {})
    target = s.get("target_words", 120)
    lo, hi = int(target * 0.8), int(target * 1.2)
    lines = max(4, round(target / 13))
    research = state["research"]
    question = state["trend"]["topic"]
    playbook = state.get("market", {}).get("playbook") or {}
    if playbook.get("ideal_seconds") and not s.get("fixed_length"):  # match what's winning this week
        target = int(min(max(round(playbook["ideal_seconds"] * 2.5), 80), 130))
        lo, hi = int(target * 0.8), int(target * 1.2)
        lines = max(4, round(target / 13))
    steps = "\n".join(f"{i + 1}. {st['step']}" for i, st in enumerate(research.get("explanation_steps", [])))
    facts = "\n".join(f"- {f['fact']}" for f in research["facts"])
    images = research.get("images", [])
    fmt = state["trend"].get("format", "")
    shape = {  # how each content type is told (the hook -> payoff -> loop rules still apply)
        "unknown_facts": "Open with the surprising fact as a challenge to what viewers believe; then explain WHY it "
                         "is true step by step; end on what it means for them.",
        "explained_simply": "Open with the everyday mystery; explain it through ONE everyday analogy that you build "
                            "on line by line; no jargon without a plain-words explanation.",
        "history_lesson": "Tell it as a story: the setting in one line, the problem, the turning point, the "
                          "surprising consequence, and how it still affects us today.",
    }.get(state["trend"].get("content_type", ""), "")
    hooks = "\n".join(f"- {h['pattern']}: {h.get('example', '')}" for h in playbook.get("hook_patterns", []))
    market_notes = (f"Format to use (winning this week): {fmt}\nHook patterns working right now:\n{hooks}\n"
                    f"Pacing of the winners: {playbook.get('pacing', 'n/a')}\nAvoid: {', '.join(playbook.get('avoid', [])) or 'n/a'}\n\n"
                    ) if playbook else ""
    if shape:
        market_notes = f"How to tell this one: {shape}\n" + market_notes
    user = (
        market_notes +
        f"Question to answer: {question}\nAnswer in one sentence: {research.get('answer', '')}\n"
        f"Angle: {research.get('angle', '')}\nMost surprising fact: {research['best_hook_fact']}\n"
        f"Explanation steps (in order):\n{steps or '(none)'}\nFacts:\n{facts}\n\n"
        f"Real images you may show (index: what it shows):\n{image_menu(images)}\n\n"
        f"Language: {s.get('language', 'English')}. Write about {lines} segments, each 1-2 short spoken "
        f"sentences ({lo}-{hi} words in total, about 45 seconds).\n"
        "For each segment give:\n"
        "- text: the narration;\n"
        "- on_screen: 2-6 words shown big on screen: the key number, name or term of that line "
        "(e.g. \"1801: Ceres found\", \"Only 3 sightings\"); empty for the hook;\n"
        "- image: the index of a real image whenever it shows the thing this line is about (the object, place, "
        "animal or person named), else null. Prefer real images: viewers trust real pictures. The photo will be "
        "brought to life as a moving video clip;\n"
        "- scene: ONE sentence. If you chose an image: how it should come alive (camera move plus natural "
        "motion, e.g. \"slow push-in as the planet rotates and sunlight sweeps across its craters\"). If not: a "
        "simple, concrete 3D animated shot of a physical subject (a planet, a ship, a telescope, a scientist "
        "at a desk) with clear motion and a camera move. Never abstract things like equations, forces or data. "
        "No text, no logos. Consecutive scenes should feel like one film: same style and lighting;\n"
        "- scenes: when no image is used, TWO such shot sentences that together show this line (a new shot "
        "every ~2 seconds keeps viewers watching), e.g. [\"a hand snaps a dry spaghetti strand\", \"close-up: "
        "three pieces land on a tray\"];\n"
        "- search_terms: 1-2 short, literal stock-footage searches for what the viewer should SEE during this line, "
        "naming the concrete subject (e.g. \"phone camera recording\", \"hand holding smartphone\"), never abstract "
        "words (\"stability\", \"technology\");\n"
        "THE PICTURE MUST MATCH THE WORDS: in every line, what is on screen is the exact thing being said.\n"
        "Also give: primary_keyword (2-4 words people search), title (keyword in the first 40 characters, "
        "40-60 characters, clear, no hashtags), hook_text (max 6 words, on screen during the hook), "
        "description (first line states what viewers learn; keyword in the first two lines; 2-4 sentences), "
        "tags (5-10, first = primary_keyword).\n"
        'Return JSON: {"hook_candidates": [{"hook": "...", "mechanism": "..."}], "chosen_hook": "...", '
        '"primary_keyword": "...", "title": "...", "hook_text": "...", '
        '"segments": [{"text": "...", "on_screen": "...", "image": null, "scene": "...", "scenes": ["...", "..."], "search_terms": ["..."]}], '
        '"description": "...", "tags": ["..."]}'
    )
    out = write(cfg, user, lines, lo, hi, target)
    review = critique(cfg, question, " ".join(seg["text"] for seg in out["segments"]))
    log("script", f"Editor score {review.get('score')}/10. {'; '.join(review.get('problems', []))[:200]}")
    if review.get("score", 10) < s.get("min_score", 7) or review.get("is_a_list_of_facts"):
        out = write(cfg, user, lines, lo, hi, target, extra=(
            "\n\nAn editor rejected your previous draft:\n- " + "\n- ".join(review.get("problems", []))
            + f"\nFix: {review.get('fix', 'make it one connected explanation')}\nRewrite it."))
        log("script", "Rewrote the script after the editor's notes.")

    segments = trim_to_length(out["segments"], hi)
    words = count_words(segments)
    if words < lo * 0.7 or len(segments) < 4:
        raise RuntimeError(f"Script too short ({words} words) even after retries.")
    for seg in segments:  # keep image choices valid
        if not isinstance(seg.get("image"), int) or not 0 <= seg["image"] < len(images):
            seg["image"] = None
        seg["on_screen"] = " ".join(str(seg.get("on_screen") or "").split()[:6])
    out["segments"] = segments
    out["script"] = " ".join(seg["text"].strip() for seg in segments)
    out["title"] = out["title"].strip()[:90]
    out["hook_text"] = " ".join((out.get("hook_text") or out["chosen_hook"]).split()[:6])
    used = sorted({seg["image"] for seg in segments if seg["image"] is not None})
    out["image_credits"] = [f"{images[i]['file'][5:]} by {images[i]['artist']} ({images[i]['license']}), "
                            f"Wikimedia Commons" for i in used]
    out["description"] = (out["description"].strip() + "\n\nSources:\n" + "\n".join(research.get("sources", []))
                          + ("\n\nImages:\n" + "\n".join(out["image_credits"]) if used else ""))
    tags = [t.strip("# ") for t in out.get("tags", []) if t.strip("# ")]
    keyword = (out.get("primary_keyword") or "").strip()
    if keyword:
        tags = [keyword] + [t for t in tags if t.lower() != keyword.lower()]
    out["tags"] = tags[:15]
    out["editor_review"] = review
    log("script", f"\"{out['title']}\" - {words} words, {len(segments)} segments, {len(used)} real images, "
                  f"hook: {out['chosen_hook']}")
    return out
