"""Agent 1 - Topic picker.

Takes the rising Shorts from the market agent (or searches YouTube itself) plus, if configured,
top Instagram hashtag posts, asks the LLM for several candidate questions scored for demand and
competition, checks how much solid encyclopedia material each has, and picks the best one.
"""
from datetime import datetime, timedelta, timezone

import requests

from .common import USER_AGENT, ask_llm_json, load_history, log

YT = "https://www.googleapis.com/youtube/v3"


def fetch_youtube(cfg: dict) -> list[dict]:
    t = cfg["trend"]
    key = t.get("youtube_api_key")
    if not key:
        log("trend", "No youtube_api_key set; skipping YouTube.")
        return []
    since = (datetime.now(timezone.utc) - timedelta(days=t.get("days", 7))).strftime("%Y-%m-%dT%H:%M:%SZ")
    ids = []
    for q in t["queries"]:
        r = requests.get(f"{YT}/search", params={
            "key": key, "part": "id", "q": q, "type": "video", "videoDuration": "short",
            "order": "viewCount", "publishedAfter": since, "regionCode": t.get("region", "IN"),
            "relevanceLanguage": t.get("language", "en"), "maxResults": 25,
        }, timeout=30)
        r.raise_for_status()
        ids += [item["id"]["videoId"] for item in r.json().get("items", [])]
    ids = list(dict.fromkeys(ids))
    videos = []
    for i in range(0, len(ids), 50):
        r = requests.get(f"{YT}/videos", params={
            "key": key, "part": "snippet,statistics", "id": ",".join(ids[i:i + 50]),
        }, timeout=30)
        r.raise_for_status()
        for v in r.json().get("items", []):
            s = v.get("statistics", {})
            videos.append({
                "platform": "youtube",
                "title": v["snippet"]["title"],
                "tags": v["snippet"].get("tags", [])[:8],
                "views": int(s.get("viewCount", 0)),
                "likes": int(s.get("likeCount", 0)),
                "url": f"https://www.youtube.com/shorts/{v['id']}",
            })
    log("trend", f"YouTube: {len(videos)} recent Shorts collected.")
    return videos


def fetch_instagram(cfg: dict) -> list[dict]:
    ig = cfg.get("instagram", {})
    token, user_id = ig.get("access_token"), ig.get("ig_user_id")
    if not (token and user_id):
        log("trend", "Instagram not configured; skipping.")
        return []
    base = f"https://graph.facebook.com/{ig.get('graph_version', 'v23.0')}"
    posts = []
    for tag in ig.get("hashtags", []):  # each unique hashtag counts toward Meta's 30-per-7-days limit
        r = requests.get(f"{base}/ig_hashtag_search", params={"user_id": user_id, "q": tag, "access_token": token}, timeout=30)
        r.raise_for_status()
        data = r.json().get("data", [])
        if not data:
            continue
        r = requests.get(f"{base}/{data[0]['id']}/top_media", params={
            "user_id": user_id, "access_token": token, "limit": 25,
            "fields": "caption,like_count,comments_count,media_type,permalink,timestamp",
        }, timeout=30)
        r.raise_for_status()
        for m in r.json().get("data", []):
            posts.append({
                "platform": "instagram",
                "title": (m.get("caption") or "")[:150].replace("\n", " "),
                "tags": [tag],
                "likes": m.get("like_count", 0),
                "comments": m.get("comments_count", 0),
                "url": m.get("permalink", ""),
            })
    log("trend", f"Instagram: {len(posts)} top posts collected.")
    return posts


SYSTEM = """You are a YouTube Shorts trend analyst for an educational explainer channel.
Find what kind of subject is rising, then propose SPECIFIC questions our video could answer.
Rules:
- Each topic must be a specific, curious QUESTION with a satisfying, factual answer, e.g.
  "Why does Saturn have rings but Earth doesn't?" or "How did Gauss find a lost planet with 3 sightings?".
  NEVER a broad category like "Space facts" or "Celestial events".
- The answer must be explainable in 45 seconds and well covered by encyclopedia articles.
- Prefer subjects close to the fastest-rising posts and to the formats in the playbook.
- Reject: specific songs, movies, TV shows, anime, games, celebrity gossip, breaking news about real
  people, tragedies, medical or financial advice, and anything in the "already covered" list.
- Our video must add an original angle, not copy the trending videos.
Reply in JSON."""


def wiki_depth(title: str) -> int:
    """Size in bytes of the best-matching Wikipedia article (0 if none): how much material there is."""
    try:
        r = requests.get("https://en.wikipedia.org/w/api.php", params={
            "action": "query", "list": "search", "srsearch": title, "srlimit": 1, "srprop": "size", "format": "json"},
            headers={"User-Agent": USER_AGENT}, timeout=30)
        r.raise_for_status()
        hits = r.json()["query"]["search"]
        return hits[0]["size"] if hits else 0
    except (requests.RequestException, KeyError, ValueError):
        return 0


def score(c: dict) -> float:
    """Demand counts double; crowded topics lose points; thin encyclopedia coverage loses most."""
    depth = c.get("wiki_bytes", 0)
    material = 0 if depth < 8000 else 2 if depth < 25000 else 4 if depth < 60000 else 5
    return 2 * float(c.get("demand", 5)) - 0.7 * float(c.get("competition", 5)) + material


# Content types the channel rotates through (topics.mix). Only "trending" needs a trending subject; the
# others are evergreen, using the rising posts just as a hint of what audiences like.
CONTENT_TYPES = {
    "trending": "A question about a subject that is rising right now (closest to the fastest-rising posts).",
    "unknown_facts": "A little-known, surprising fact about something everyone knows (an everyday object, an animal, "
                     "the human body, a famous place), and WHY it is true. One fact, fully explained, not a list.",
    "explained_simply": "How or why something works, explained so a 12-year-old gets it, with one everyday analogy "
                        "(e.g. how GPS knows where you are, why the sky is blue, how vaccines train the body).",
    "history_lesson": "A short, true story from history with a clear turning point and why it still matters today "
                      "(an invention, a discovery, a battle's twist, how a common thing got its name).",
}


def todays_type(cfg: dict) -> str:
    """Rotate through topics.mix day by day, so the channel mixes trending and evergreen videos."""
    import time
    mix = [t for t in cfg.get("topics", {}).get("mix", list(CONTENT_TYPES)) if t in CONTENT_TYPES] or ["trending"]
    return mix[time.localtime().tm_yday % len(mix)]


def run(cfg: dict, state: dict, run_dir) -> dict:
    market = state.get("market", {})
    content_type = todays_type(cfg)
    items = list(market.get("rising") or fetch_youtube(cfg)) + fetch_instagram(cfg)
    if not items and content_type == "trending":
        raise RuntimeError("No trend data. Set trend.youtube_api_key (or Instagram) in config.toml, or run with --topic.")
    items.sort(key=lambda x: (x.get("views_per_hour", 0), x.get("views", 0), x.get("likes", 0)), reverse=True)
    lines = [f"- [{i['platform']}] views={i.get('views', 'n/a')} views/hour={i.get('views_per_hour', 'n/a')} "
             f"views/sub={i.get('views_per_sub', 'n/a')} likes={i.get('likes', 0)} | {i['title']} | tags: {', '.join(i['tags'])}"
             for i in items[:60]]
    playbook = market.get("playbook") or {}
    formats = ", ".join(f["name"] for f in playbook.get("formats", [])) or "any"
    covered = [h["topic"] for h in load_history()]
    subjects = ", ".join(cfg.get("topics", {}).get("subjects", [])) or "any educational subject"
    user = (
        f"TODAY'S CONTENT TYPE: {content_type}: {CONTENT_TYPES[content_type]}\n"
        + ("" if content_type == "trending" else
           f"Pick from these subject areas: {subjects}. Rising posts below only show what audiences like now; "
           "the topic itself can be evergreen. Judge demand by how many people would be curious about it.\n")
        + "\nRising posts (fastest first):\n" + ("\n".join(lines) or "(none available)")
        + f"\n\nWinning formats this week: {formats}\nSubjects people keep watching: "
        + f"{', '.join(playbook.get('recurring_subjects', [])) or 'n/a'}\n"
        + f"Already covered (do not pick): {covered or 'none'}\n\n"
        'Return JSON: {"candidates": [{"topic": "the specific question", "answer_preview": "one-sentence answer", '
        '"format": "one of the winning formats", "why_trending": "...", '
        '"demand": "1-10: how many people want this, judged from the rising posts", '
        '"competition": "1-10: how many near-identical Shorts already exist (10 = flooded)", '
        '"original_angle": "how our video adds something new", '
        '"main_subject": "the exact Wikipedia article title that best covers the answer", '
        '"search_keywords": ["2-4 precise encyclopedia search terms, e.g. Ceres (dwarf planet), Kepler\'s laws"], '
        '"evidence_titles": ["titles of the posts that belong to this subject"]}]}\n'
        "Give 4 candidates on different subjects."
    )
    out = ask_llm_json(cfg, SYSTEM, user, ["candidates"])
    candidates = [c for c in out["candidates"] if isinstance(c, dict) and c.get("topic") and c.get("search_keywords")]
    if not candidates:
        raise RuntimeError("The LLM proposed no usable topics.")
    for c in candidates:
        for k in ("demand", "competition"):
            try:
                c[k] = float(c.get(k, 5))
            except (TypeError, ValueError):
                c[k] = 5.0
        c["wiki_bytes"] = wiki_depth(c.get("main_subject") or c["search_keywords"][0])
        c["score"] = round(score(c), 1)
        log("trend", f"candidate {c['score']:>5}: {c['topic']} (demand {c['demand']:g}, competition "
                     f"{c['competition']:g}, {c['wiki_bytes'] // 1000} KB of sources)")
    pick = max(candidates, key=lambda c: c["score"])
    if pick.get("main_subject"):
        pick["search_keywords"] = [pick["main_subject"]] + [k for k in pick["search_keywords"] if k != pick["main_subject"]]
    pick["evidence"] = [i for i in items if i["title"] in set(pick.get("evidence_titles", []))][:10]
    pick["other_candidates"] = [c["topic"] for c in candidates if c is not pick]
    pick["content_type"] = content_type
    log("trend", f"Picked {content_type} topic: {pick['topic']} ({pick.get('format', 'any format')})")
    return pick
