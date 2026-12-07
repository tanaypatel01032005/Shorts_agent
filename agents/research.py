"""Agent 2 - Researcher.

Pulls source text from Wikipedia for the topic and has the LLM extract facts
ONLY from that text, so the script is grounded instead of invented.
"""
import time

import requests

from .common import USER_AGENT, ask_llm_json, log

WIKI = "https://en.wikipedia.org/w/api.php"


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


def find_articles(queries: list[str], limit: int) -> list[str]:
    titles = []
    for q in queries:
        hits = wiki_get({"action": "query", "list": "search", "srsearch": q, "srlimit": 2})["query"]["search"]
        titles += [h["title"] for h in hits]
    return list(dict.fromkeys(titles))[:limit]


def article_text(title: str, max_chars: int = 5000) -> str:
    pages = wiki_get({"action": "query", "prop": "extracts", "explaintext": 1, "titles": title, "redirects": 1})["query"]["pages"]
    return next(iter(pages.values())).get("extract", "")[:max_chars]


SYSTEM = """You are a careful fact researcher. Use ONLY the provided source text.
Never add facts that are not in the sources. Prefer surprising, concrete, checkable facts
(numbers, dates, names, comparisons). Reply in JSON."""


def run(cfg: dict, state: dict, run_dir) -> dict:
    trend = state["trend"]
    queries = [trend["topic"]] + list(trend.get("search_keywords", []))
    titles = find_articles(queries, cfg.get("research", {}).get("max_articles", 3))
    if not titles:
        raise RuntimeError(f"No Wikipedia articles found for {queries}")
    sources = {t: article_text(t) for t in titles}
    sources = {t: s for t, s in sources.items() if s}
    log("research", f"Sources: {list(sources)}")
    source_block = "\n\n".join(f"### SOURCE: {t}\n{s}" for t, s in sources.items())
    user = (
        f"Topic: {trend['topic']}\nSuggested angle: {trend.get('original_angle', '')}\n\n{source_block}\n\n"
        'Return JSON: {"facts": [{"fact": "...", "source": "exact source title"}], '
        '"best_hook_fact": "the single most surprising fact", '
        '"angle": "the angle the video should take, based on these facts"}\n'
        "Give 8-12 facts."
    )
    result = ask_llm_json(cfg, SYSTEM, user, ["facts", "best_hook_fact"])
    result["facts"] = [f for f in result["facts"] if f.get("source") in sources]  # drop unsourced facts
    if len(result["facts"]) < 3:
        raise RuntimeError("Research found fewer than 3 sourced facts; try another topic.")
    result["sources"] = [f"https://en.wikipedia.org/wiki/{t.replace(' ', '_')}" for t in sources]
    log("research", f"{len(result['facts'])} sourced facts.")
    return result
