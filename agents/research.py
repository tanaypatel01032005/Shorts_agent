"""Agent 2 - Researcher.

1. Searches Wikipedia, then has the LLM throw out articles that aren't about the question
   (e.g. a film that happens to share a word with the topic).
2. Extracts the answer as a chain of cause-and-effect steps, plus surprising facts, ONLY from the
   source text, so the script explains instead of listing trivia.
3. Collects freely licensed photos/diagrams from those articles (Wikimedia Commons) with their
   credit lines, so the video can show the real thing where it informs.
"""
import html
import re
import time

import requests

from .common import USER_AGENT, ask_llm_json, log

WIKI = "https://en.wikipedia.org/w/api.php"
FREE_LICENSES = ("public domain", "pd", "cc0", "cc by", "cc-by", "attribution")
SKIP_IMAGE_WORDS = ("logo", "icon", "flag", "symbol", "commons-", "wiki", "edit-", "question_book", "padlock",
                    "ambox", "disambig", "stub", "signature", "coat_of_arms", "locator", "map",
                    "diagram", "chart", "graph", "schematic", "table", "plot", "flowchart", "infographic")


def wiki_get(params: dict, attempts: int = 5) -> dict:
    for i in range(attempts):
        r = requests.get(WIKI, params={**params, "format": "json"}, headers={"User-Agent": USER_AGENT}, timeout=30)
        if r.status_code != 429 or i == attempts - 1:
            break
        wait = int(r.headers.get("Retry-After", 0)) or 2 ** (i + 1)
        log("research", f"Wikipedia rate limit, waiting {wait}s")
        time.sleep(wait)
    r.raise_for_status()
    return r.json()


def search(queries: list[str], per_query: int = 4) -> dict:
    """Candidate article titles with their search snippets."""
    found = {}
    for q in queries:
        hits = wiki_get({"action": "query", "list": "search", "srsearch": q, "srlimit": per_query})["query"]["search"]
        for h in hits:
            found.setdefault(h["title"], re.sub(r"<[^>]+>", "", h.get("snippet", "")))
    return found


def article_text(title: str, max_chars: int = 8000) -> str:
    pages = wiki_get({"action": "query", "prop": "extracts", "explaintext": 1, "titles": title, "redirects": 1})["query"]["pages"]
    return next(iter(pages.values())).get("extract", "")[:max_chars]


def clean(text: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", text or "")).strip()


def article_images(titles: list[str], limit: int = 12) -> list[dict]:
    """Freely licensed, reasonably large photos/diagrams used in these articles, with credits."""
    files = []
    for t in titles:
        pages = wiki_get({"action": "query", "prop": "images", "titles": t, "imlimit": 50, "redirects": 1})["query"]["pages"]
        for page in pages.values():
            files += [img["title"] for img in page.get("images", [])
                      if img["title"].lower().endswith((".jpg", ".jpeg", ".png"))
                      and not any(w in img["title"].lower() for w in SKIP_IMAGE_WORDS)]
    files = list(dict.fromkeys(files))[:40]
    images = []
    for i in range(0, len(files), 20):
        pages = wiki_get({"action": "query", "prop": "imageinfo", "titles": "|".join(files[i:i + 20]),
                          "iiprop": "url|size|extmetadata", "iiurlwidth": 1280})["query"]["pages"]
        for page in pages.values():
            info = (page.get("imageinfo") or [{}])[0]
            meta = info.get("extmetadata", {})
            license_name = clean(meta.get("LicenseShortName", {}).get("value", ""))
            if not any(l in license_name.lower() for l in FREE_LICENSES):
                continue
            if info.get("width", 0) < 800 or not info.get("thumburl"):
                continue
            images.append({
                "file": page["title"],
                "url": info["thumburl"],
                "description": clean(meta.get("ImageDescription", {}).get("value", ""))[:200] or page["title"][5:],
                "artist": clean(meta.get("Artist", {}).get("value", ""))[:80] or "Unknown",
                "license": license_name,
                "page": info.get("descriptionurl", ""),
            })
    return images[:limit]


RELEVANCE = """You pick encyclopedia articles that directly help answer a question. Reject articles
about films, TV series, anime, games, songs, books, companies or people that merely share a word
with the topic. Reply in JSON."""

SYSTEM = """You are a careful science and history researcher. Use ONLY the provided source text.
Never add facts that are not in the sources. Your job is to EXPLAIN, not to collect trivia:
find the cause-and-effect chain that answers the question, plus the most surprising concrete facts
(numbers, comparisons, names, dates) that support it. Reply in JSON."""


def run(cfg: dict, state: dict, run_dir) -> dict:
    trend = state["trend"]
    question = trend["topic"]
    queries = list(dict.fromkeys(list(trend.get("search_keywords", [])) + [question]))
    candidates = search(queries)
    if not candidates:
        raise RuntimeError(f"No Wikipedia articles found for {queries}")
    listing = "\n".join(f"- {t}: {s[:160]}" for t, s in candidates.items())
    picked = ask_llm_json(cfg, RELEVANCE, (
        f"Question: {question}\nCandidate articles:\n{listing}\n\n"
        'Return JSON: {"relevant": ["up to 3 exact titles from the list, most useful first"]}'), ["relevant"])
    titles = [t for t in picked["relevant"] if t in candidates][: cfg.get("research", {}).get("max_articles", 3)]
    if not titles:
        raise RuntimeError(f"None of the Wikipedia articles were relevant to: {question}")
    sources = {t: article_text(t) for t in titles}
    sources = {t: s for t, s in sources.items() if s}
    log("research", f"Relevant sources: {list(sources)} (skipped {len(candidates) - len(titles)} off-topic)")
    source_block = "\n\n".join(f"### SOURCE: {t}\n{s}" for t, s in sources.items())
    result = ask_llm_json(cfg, SYSTEM, (
        f"Question: {question}\nSuggested angle: {trend.get('original_angle', '')}\n\n{source_block}\n\n"
        'Return JSON: {"answer": "the answer in one plain sentence", '
        '"explanation_steps": [{"step": "one cause-and-effect step, in order", "source": "exact source title"}], '
        '"facts": [{"fact": "surprising concrete fact", "source": "exact source title"}], '
        '"best_hook_fact": "the single most surprising fact", '
        '"angle": "the angle the video should take"}\n'
        "Give 3-6 explanation steps that together answer the question, and 5-8 facts."), ["facts", "best_hook_fact"])
    result["facts"] = [f for f in result["facts"] if f.get("source") in sources]  # drop unsourced facts
    result["explanation_steps"] = [s for s in result.get("explanation_steps", []) if s.get("source") in sources]
    if len(result["facts"]) + len(result["explanation_steps"]) < 4:
        raise RuntimeError("Research found too few sourced facts; try another topic.")
    result["sources"] = [f"https://en.wikipedia.org/wiki/{t.replace(' ', '_')}" for t in sources]
    try:
        result["images"] = article_images(list(sources))
    except requests.RequestException as e:
        log("research", f"Could not fetch images ({e}); the video will use 3D visuals only.")
        result["images"] = []
    log("research", f"{len(result['explanation_steps'])} explanation steps, {len(result['facts'])} facts, "
                    f"{len(result['images'])} free images.")
    return result
