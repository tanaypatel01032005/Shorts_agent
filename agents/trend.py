"""Agent 1 - Trend finder.

Collects the most-viewed recent Shorts from YouTube (Data API search) and, if
configured, top posts for chosen hashtags from Instagram (official Graph API),
then asks the LLM to pick the single best topic we can legitimately cover.
"""
from datetime import datetime, timedelta, timezone

import requests

from .common import ask_llm_json, load_history, log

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
Find what kind of subject is trending, then choose ONE SPECIFIC question our video will answer.
Rules:
- The topic must be a specific, curious QUESTION with a satisfying, factual answer, e.g.
  "Why does Saturn have rings but Earth doesn't?" or "How did Gauss find a lost planet with 3 sightings?".
  NEVER a broad category like "Space facts" or "Celestial events".
- The answer must be explainable in 45 seconds and well covered by encyclopedia articles.
- Prefer subjects related to the most-viewed trending posts.
- Reject: specific songs, movies, TV shows, anime, games, celebrity gossip, breaking news about real
  people, tragedies, medical or financial advice, and anything in the "already covered" list.
- Our video must add an original angle, not copy the trending videos.
Reply in JSON."""


def run(cfg: dict, state: dict, run_dir) -> dict:
    items = fetch_youtube(cfg) + fetch_instagram(cfg)
    if not items:
        raise RuntimeError("No trend data. Set trend.youtube_api_key (or Instagram) in config.toml, or run with --topic.")
    items.sort(key=lambda x: (x.get("views", 0), x.get("likes", 0)), reverse=True)
    lines = [f"- [{i['platform']}] views={i.get('views', 'n/a')} likes={i.get('likes', 0)} | {i['title']} | tags: {', '.join(i['tags'])}"
             for i in items[:60]]
    covered = [h["topic"] for h in load_history()]
    user = (
        "Trending posts (most viewed first):\n" + "\n".join(lines)
        + f"\n\nAlready covered (do not pick): {covered or 'none'}\n\n"
        'Return JSON: {"topic": "the specific question", "answer_preview": "one-sentence answer", '
        '"why_trending": "...", "approx_total_views": 0, '
        '"original_angle": "how our video adds something new", '
        '"main_subject": "the exact Wikipedia article title that best covers the answer", '
        '"search_keywords": ["2-4 precise encyclopedia search terms, e.g. Ceres (dwarf planet), Kepler\'s laws"], '
        '"evidence_titles": ["titles of the posts that belong to this subject"]}'
    )
    pick = ask_llm_json(cfg, SYSTEM, user, ["topic", "search_keywords"])
    if pick.get("main_subject"):
        pick["search_keywords"] = [pick["main_subject"]] + [k for k in pick["search_keywords"] if k != pick["main_subject"]]
    pick["evidence"] = [i for i in items if i["title"] in set(pick.get("evidence_titles", []))][:10]
    log("trend", f"Picked topic: {pick['topic']}")
    return pick
