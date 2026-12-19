"""Agent 0 - Market researcher.

Studies what people are watching right now, before a topic is chosen:
1. Rising Shorts: the last week's Shorts in our niches plus the Education / Science & Tech
   "most popular" charts, ranked by views per hour since upload (what is taking off now) and by
   views per subscriber (small channels breaking out = the format works, not the fame).
2. A playbook, refreshed weekly: which formats win, the hook patterns in their titles and
   descriptions, typical length, title patterns, recurring subjects and what to avoid.
The trend agent picks the topic from the rising list; the script agent writes to the playbook.
"""
import json
import re
from datetime import datetime, timedelta, timezone

import requests

from .common import ROOT, ask_llm_json, log

YT = "https://www.googleapis.com/youtube/v3"
PLAYBOOK_FILE = ROOT / "data" / "playbook.json"
CHART_CATEGORIES = {"27": "Education", "28": "Science & Technology"}


def iso_seconds(duration: str) -> int:
    """ISO 8601 duration (PT1M5S) to seconds."""
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", duration or "")
    if not m:
        return 0
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def yt_get(path: str, **params) -> dict:
    r = requests.get(f"{YT}/{path}", params=params, timeout=30)
    r.raise_for_status()
    return r.json()


def collect_ids(t: dict, key: str) -> list[str]:
    since = (datetime.now(timezone.utc) - timedelta(days=t.get("days", 7))).strftime("%Y-%m-%dT%H:%M:%SZ")
    ids = []
    for q in t["queries"]:  # 100 quota units each (10,000 a day are free)
        ids += [i["id"]["videoId"] for i in yt_get(
            "search", key=key, part="id", q=q, type="video", videoDuration="short", order="viewCount",
            publishedAfter=since, regionCode=t.get("region", "IN"), relevanceLanguage=t.get("language", "en"),
            maxResults=25).get("items", [])]
    for region in t.get("chart_regions", ["IN", "US"]):  # 1 unit each
        for cat in CHART_CATEGORIES:
            try:
                ids += [v["id"] for v in yt_get("videos", key=key, part="id", chart="mostPopular", regionCode=region,
                                                videoCategoryId=cat, maxResults=50).get("items", [])]
            except requests.HTTPError:  # some regions have no chart for a category
                pass
    return list(dict.fromkeys(ids))


def fetch_rising(cfg: dict) -> list[dict]:
    t = cfg["trend"]
    key = t.get("youtube_api_key")
    if not key:
        log("market", "No youtube_api_key set; skipping YouTube market research.")
        return []
    ids = collect_ids(t, key)
    now = datetime.now(timezone.utc)
    videos, channels = [], set()
    for i in range(0, len(ids), 50):
        for v in yt_get("videos", key=key, part="snippet,statistics,contentDetails", id=",".join(ids[i:i + 50])).get("items", []):
            seconds = iso_seconds(v["contentDetails"].get("duration", ""))
            if not 0 < seconds <= t.get("max_short_seconds", 180):
                continue  # charts include long videos; we only learn from Shorts
            sn, st = v["snippet"], v.get("statistics", {})
            hours = max(1.0, (now - datetime.fromisoformat(sn["publishedAt"].replace("Z", "+00:00"))).total_seconds() / 3600)
            views = int(st.get("viewCount", 0))
            videos.append({
                "platform": "youtube", "title": sn["title"], "description": (sn.get("description") or "")[:200].replace("\n", " "),
                "tags": sn.get("tags", [])[:8], "channel_id": sn["channelId"], "channel": sn.get("channelTitle", ""),
                "seconds": seconds, "views": views, "likes": int(st.get("likeCount", 0)),
                "comments": int(st.get("commentCount", 0)), "hours_live": round(hours),
                "views_per_hour": round(views / hours), "url": f"https://www.youtube.com/shorts/{v['id']}",
            })
            channels.add(sn["channelId"])
    subs = {}
    channels = list(channels)
    for i in range(0, len(channels), 50):
        for c in yt_get("channels", key=key, part="statistics", id=",".join(channels[i:i + 50])).get("items", []):
            subs[c["id"]] = int(c.get("statistics", {}).get("subscriberCount", 0) or 0)
    for v in videos:
        v["subscribers"] = subs.get(v["channel_id"], 0)
        v["views_per_sub"] = round(v["views"] / max(subs.get(v["channel_id"], 0), 1000), 1)
    videos.sort(key=lambda v: v["views_per_hour"], reverse=True)
    log("market", f"{len(videos)} recent Shorts; fastest: {videos[0]['views_per_hour'] if videos else 0} views/hour.")
    return videos


PLAYBOOK_SYSTEM = """You are a YouTube Shorts strategist studying what educational/explainer Shorts win right now.
Look at patterns across many videos, not single hits. Fast views per hour = rising now; high views per
subscriber = the format works even for small channels. Be concrete. Reply in JSON."""


def make_playbook(cfg: dict, videos: list[dict]) -> dict:
    top = sorted(videos, key=lambda v: (v["views_per_hour"], v["views_per_sub"]), reverse=True)[:50]
    lines = [f"- {v['views_per_hour']}/h, {v['views_per_sub']}x subs, {v['seconds']}s | {v['title']} | {v['description'][:120]}"
             for v in top]
    out = ask_llm_json(cfg, PLAYBOOK_SYSTEM, (
        "Rising Shorts this week (views per hour, views per subscriber, length | title | description start):\n"
        + "\n".join(lines) + "\n\n"
        'Return JSON: {"formats": [{"name": "e.g. myth-buster, why-does, what-if, countdown, how-it-works", '
        '"why_it_works": "...", "example_titles": ["..."]}], '
        '"hook_patterns": [{"pattern": "e.g. contradiction of a common belief", "example": "a hook in that pattern"}], '
        '"ideal_seconds": 45, "title_patterns": ["..."], "recurring_subjects": ["subjects people keep watching"], '
        '"pacing": "how fast the winners move and cut", "avoid": ["what flops or is overdone"]}\n'
        "Give 3-6 formats and 5-8 hook patterns."), ["formats", "hook_patterns"])
    out["ideal_seconds"] = int(min(max(int(out.get("ideal_seconds") or 45), 30), 58))
    out["updated"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    out["based_on"] = len(top)
    return out


def load_playbook() -> dict:
    return json.loads(PLAYBOOK_FILE.read_text(encoding="utf-8")) if PLAYBOOK_FILE.exists() else {}


def run(cfg: dict, state: dict, run_dir) -> dict:
    videos = fetch_rising(cfg)
    playbook = load_playbook()
    age = (datetime.now(timezone.utc).date() - datetime.fromisoformat(playbook["updated"]).date()).days if playbook else 999
    if videos and age >= cfg.get("market", {}).get("playbook_days", 7):
        playbook = make_playbook(cfg, videos)
        PLAYBOOK_FILE.parent.mkdir(parents=True, exist_ok=True)
        PLAYBOOK_FILE.write_text(json.dumps(playbook, indent=2, ensure_ascii=False), encoding="utf-8")
        log("market", f"New playbook: formats {[f['name'] for f in playbook['formats']]}, ~{playbook['ideal_seconds']}s.")
    elif playbook:
        log("market", f"Using this week's playbook ({playbook['updated']}).")
    return {"rising": videos[:80], "playbook": playbook}
