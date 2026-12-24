"""Unit tests for each agent. External APIs are faked; ffmpeg checks run for real."""
import subprocess
from pathlib import Path

import pytest

from agents import animate, compile, publish, research, script, sound, trend, visuals
from tests import fake_ollama


class Resp:
    def __init__(self, data, status_code=200, headers=None):
        self._data = data
        self.status_code = status_code
        self.headers = headers or {}

    def json(self):
        return self._data

    def raise_for_status(self):
        pass


@pytest.fixture
def cfg():
    return {
        "llm": {"ollama_url": fake_ollama.start(), "model": "test"},
        "trend": {"youtube_api_key": "k", "queries": ["facts"], "region": "IN"},
        "instagram": {},
        "script": {"target_words": 110},
        "visuals": {"pixabay_api_key": "p"},
        "sound": {"voice": "en-US-AndrewMultilingualNeural-Male", "rate": 1.0},
        "render": {"max_seconds": 60, "mpt_url": "http://x"},
        "youtube_upload": {"privacy": "private", "category_id": "27"},
    }


def test_trend_collects_youtube_and_picks_topic(cfg, monkeypatch, tmp_path):
    monkeypatch.setattr("agents.common.HISTORY_FILE", tmp_path / "h.json")
    calls = []

    def fake_get(url, params, timeout, headers=None):
        calls.append((url, params))
        if "wikipedia" in url:  # article size: the octopus has plenty of material, the cat topic almost none
            return Resp({"query": {"search": [{"size": 90000 if params["srsearch"] == "Octopus" else 3000}]}})
        if url.endswith("/search"):
            return Resp({"items": [{"id": {"videoId": "a"}}, {"id": {"videoId": "b"}}]})
        return Resp({"items": [
            {"id": "a", "snippet": {"title": "Octopus opens a jar #shorts"}, "statistics": {"viewCount": "900", "likeCount": "10"}},
            {"id": "b", "snippet": {"title": "Cat video"}, "statistics": {"viewCount": "100"}},
        ]})

    monkeypatch.setattr(trend.requests, "get", fake_get)
    out = trend.run(cfg, {}, tmp_path)
    # the cat question has more demand but is crowded and has little source material
    assert out["topic"] == "Octopus intelligence"
    assert out["search_keywords"][0] == "Octopus" and out["other_candidates"] == ["Why do cats purr?"]
    assert out["evidence"][0]["url"] == "https://www.youtube.com/shorts/a"
    search = calls[0][1]
    assert search["videoDuration"] == "short" and search["order"] == "viewCount" and search["regionCode"] == "IN"


def test_market_ranks_rising_shorts_and_refreshes_playbook_weekly(cfg, monkeypatch, tmp_path):
    from agents import market
    monkeypatch.setattr(market, "PLAYBOOK_FILE", tmp_path / "playbook.json")
    now = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
    ago = lambda h: (now - __import__("datetime").timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ")
    video = lambda vid, h, views, dur, ch: {"id": vid, "snippet": {"title": f"t{vid}", "publishedAt": ago(h), "channelId": ch},
                                           "statistics": {"viewCount": str(views)}, "contentDetails": {"duration": dur}}

    def fake_get(url, params, timeout):
        if url.endswith("/search"):
            return Resp({"items": [{"id": {"videoId": "old"}}, {"id": {"videoId": "new"}}]})
        if url.endswith("/channels"):
            return Resp({"items": [{"id": "small", "statistics": {"subscriberCount": "500"}},
                                   {"id": "big", "statistics": {"subscriberCount": "2000000"}}]})
        if params.get("chart"):
            return Resp({"items": [{"id": "long"}]})
        return Resp({"items": [video("old", 100, 100000, "PT50S", "big"), video("new", 2, 20000, "PT1M5S", "small"),
                               video("long", 5, 900000, "PT12M", "big")]})

    monkeypatch.setattr(market.requests, "get", fake_get)
    out = market.run(cfg, {}, tmp_path)
    assert [v["url"][-3:] for v in out["rising"]] == ["new", "old"]  # long video dropped; 10,000/h beats 1,000/h
    assert out["rising"][0]["views_per_sub"] == 20.0 and out["rising"][0]["seconds"] == 65
    assert out["playbook"]["ideal_seconds"] == 58  # clamped to a Short's length
    assert out["playbook"]["formats"][0]["name"] == "why-does"
    first = (tmp_path / "playbook.json").read_text()
    market.run(cfg, {}, tmp_path)  # same week: the saved playbook is reused, not rebuilt
    assert (tmp_path / "playbook.json").read_text() == first


def test_trend_fails_clearly_without_any_source(cfg, tmp_path):
    cfg["topics"] = {"mix": ["trending"]}
    cfg["trend"]["youtube_api_key"] = ""
    with pytest.raises(RuntimeError, match="--topic"):
        trend.run(cfg, {}, tmp_path)


def test_instagram_parsing(cfg, monkeypatch):
    cfg["instagram"] = {"access_token": "t", "ig_user_id": "u", "hashtags": ["science"]}

    def fake_get(url, params, timeout):
        if url.endswith("ig_hashtag_search"):
            assert params["q"] == "science" and params["user_id"] == "u"
            return Resp({"data": [{"id": "123"}]})
        assert url.endswith("/123/top_media")
        return Resp({"data": [{"caption": "Why the sky is blue\n#science", "like_count": 50, "permalink": "https://ig/p/1"}]})

    monkeypatch.setattr(trend.requests, "get", fake_get)
    posts = trend.fetch_instagram(cfg)
    assert posts == [{"platform": "instagram", "title": "Why the sky is blue #science", "tags": ["science"],
                      "likes": 50, "comments": 0, "url": "https://ig/p/1"}]


def test_research_drops_off_topic_articles_and_unsourced_facts(cfg, monkeypatch, tmp_path):
    monkeypatch.setattr(research, "search", lambda q: {"Octopus": "an animal", "Octopus (film)": "a 1983 film",
                                                       "Cephalopod": "a class of molluscs"})
    monkeypatch.setattr(research, "article_text", lambda t: f"Text about {t}")
    monkeypatch.setattr(research, "article_images", lambda titles: [{"file": "File:O.jpg", "url": "u"}] if titles else [])
    out = research.run(cfg, {"trend": {"topic": "Why do octopuses have blue blood?", "search_keywords": ["Octopus"]}}, tmp_path)
    assert all(f["source"] in ("Octopus", "Cephalopod") for f in out["facts"])
    assert [s["step"] for s in out["explanation_steps"]] == ["Step 0", "Step 1", "Step 2"]
    assert out["sources"] == ["https://en.wikipedia.org/wiki/Octopus", "https://en.wikipedia.org/wiki/Cephalopod"]
    assert out["images"] == [{"file": "File:O.jpg", "url": "u"}]


def test_article_images_keeps_only_free_large_photos(monkeypatch):
    def fake_get(params):
        if params["prop"] == "images":
            return {"query": {"pages": {"1": {"images": [{"title": "File:Octopus.jpg"}, {"title": "File:Logo.png"},
                                                         {"title": "File:Small.jpg"}, {"title": "File:Paid.jpg"}]}}}}
        info = {"File:Octopus.jpg": (2000, "CC BY-SA 4.0"), "File:Small.jpg": (300, "CC0"), "File:Paid.jpg": (3000, "All rights reserved")}
        return {"query": {"pages": {t: {"title": t, "imageinfo": [{
            "width": w, "thumburl": f"https://img/{t}", "descriptionurl": "d", "extmetadata": {
                "LicenseShortName": {"value": lic}, "Artist": {"value": "<a>Jane</a>"},
                "ImageDescription": {"value": "An octopus"}}}]} for t, (w, lic) in info.items()}}}
    monkeypatch.setattr(research, "wiki_get", fake_get)
    imgs = research.article_images(["Octopus"])
    assert [(i["file"], i["artist"], i["license"]) for i in imgs] == [("File:Octopus.jpg", "Jane", "CC BY-SA 4.0")]


def test_script_retries_until_length_is_right(cfg, tmp_path):
    image = {"file": "File:Octopus.jpg", "artist": "Jane", "license": "CC BY-SA 4.0", "description": "An octopus"}
    state = {"trend": {"topic": "Octopus"}, "research": {"facts": [{"fact": "f"}], "best_hook_fact": "h",
                                                         "sources": ["https://w/Octopus"], "images": [image]}}
    out = script.run(cfg, state, tmp_path)
    assert fake_ollama.State.script_calls == 2
    assert [seg["image"] for seg in out["segments"]][2:4] == [0, None]  # out-of-range image index dropped
    assert out["segments"][1]["on_screen"] == "Key point 1 of this explainer"  # max 6 words
    assert "Octopus.jpg by Jane (CC BY-SA 4.0), Wikimedia Commons" in out["description"]
    assert 82 <= len(out["script"].split()) <= 137
    assert out["tags"][:2] == ["octopus facts", "octopus"]  # primary keyword first, no duplicate
    assert out["hook_text"] == "Three hearts. Blue blood. Why?"
    assert all(seg["scene"] for seg in out["segments"])
    assert "https://w/Octopus" in out["description"]


def test_visuals_uses_3d_clips_first_then_stock_fitted_to_narration(cfg, monkeypatch, tmp_path):
    ai = make_video(tmp_path / "ai.mp4", size="480x832", seconds=5)
    stock = make_video(tmp_path / "stock.mp4", size="1080x1920", seconds=12)
    monkeypatch.setattr(visuals, "pixabay_candidates", lambda term, key, n=5: [] if term == "rare thing" else [
        {"id": "pixabay-1", "url": "https://x/v.mp4", "thumb": "", "portrait": True, "height": 1920}])
    monkeypatch.setattr(visuals, "download", lambda url, path: __import__("shutil").copy(stock, path) and path)
    visuals.USED_FOOTAGE.clear()
    seven_words, twenty_words = "one two three four five six seven", " ".join(["w"] * 20)
    state = {"sound": {"voice_rate": 1.0}, "animate": {"clips": {"0": str(ai)}},
             "script": {"segments": [{"text": twenty_words, "search_terms": ["rare thing"]},
                                     {"text": seven_words, "search_terms": ["rare thing", "ocean"]},
                                     {"text": seven_words, "search_terms": ["rare thing"]}]}}
    out = visuals.run(cfg, state, tmp_path)["materials"]
    assert [m["kind"] for m in out] == ["3d", "stock", "reused"]
    for m in out:  # every clip is vertical HD and as long as its narration
        probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=width,height",
                                "-of", "csv=p=0", m["file"]], capture_output=True, text=True).stdout.strip()
        assert probe == "1080,1920"
        assert abs(visuals.duration(m["file"]) - m["seconds"]) < 0.15
    assert out[0]["seconds"] == 8.0  # 20 words / 2.5 words per second; the 5 s AI clip was slowed down


def test_visuals_uses_3d_still_with_zoom_when_no_clip_and_needs_no_stock_key(cfg, tmp_path):
    from PIL import Image
    still = tmp_path / "still.png"
    Image.new("RGB", (704, 1280), (200, 80, 40)).save(still)
    cfg["visuals"] = {}
    state = {"sound": {"voice_rate": 1.0}, "animate": {"clips": {}, "stills": {"0": str(still), "1": str(still)}},
             "script": {"segments": [{"text": "one two three four five six seven"}, {"text": "a b c d e"}]}}
    out = visuals.run(cfg, state, tmp_path)["materials"]
    assert [m["kind"] for m in out] == ["3d-still", "3d-still"]
    assert abs(visuals.duration(out[0]["file"]) - out[0]["seconds"]) < 0.15
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=width,height",
                            "-of", "csv=p=0", out[0]["file"]], capture_output=True, text=True).stdout.strip()
    assert probe == "1080,1920"


def test_visuals_shows_real_image_with_label_and_frames_it_uncropped(cfg, monkeypatch, tmp_path):
    from io import BytesIO
    from PIL import Image
    font = next(iter(__import__("glob").glob("/usr/share/fonts/**/*.ttf", recursive=True)), None)
    if not font:
        pytest.skip("no font available")
    buf = BytesIO()
    Image.new("RGB", (1600, 900), (30, 120, 220)).save(buf, "JPEG")  # a landscape photo

    class Resp:
        content, status_code, headers = buf.getvalue(), 200, {}
        def raise_for_status(self): pass
    monkeypatch.setattr(visuals.requests, "get", lambda url, **kw: Resp())
    cfg["render"] = {"hook_font_file": font}
    still = tmp_path / "still.png"
    Image.new("RGB", (704, 1280), (200, 80, 40)).save(still)
    state = {"sound": {"voice_rate": 1.0}, "animate": {"clips": {}, "stills": {"1": str(still)}},
             "research": {"images": [{"url": "https://upload.wikimedia.org/x.jpg"}]},
             "script": {"segments": [{"text": "one two three four five", "image": 0, "on_screen": "1801: Ceres found"},
                                     {"text": "a b c d e", "image": None, "on_screen": "Only 3 sightings"}]}}
    out = visuals.run(cfg, state, tmp_path)["materials"]
    assert [m["kind"] for m in out] == ["image", "3d-still"]
    assert abs(visuals.duration(out[0]["file"]) - 2.0) < 0.15
    frame = tmp_path / "f.png"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", out[0]["file"], "-frames:v", "1", str(frame)], check=True)
    img = Image.open(frame).convert("RGB")
    assert img.size == (1080, 1920)
    assert img.getpixel((540, 960))[2] > 180  # the photo sits in the middle, whole
    assert img.getpixel((540, 260)) != img.getpixel((540, 960))  # label box drawn near the top


@pytest.fixture
def no_wait_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(visuals, "CACHE_FILE", tmp_path / "cache.json")
    monkeypatch.setattr(visuals.time, "sleep", lambda s: None)


def test_pixabay_waits_out_rate_limit_and_caches(monkeypatch, no_wait_cache):
    replies = [Resp({}, 429, {"X-RateLimit-Reset": "5"}), Resp({"hits": [{"videos": {}}]})]
    calls = []
    monkeypatch.setattr(visuals.requests, "get", lambda url, params, timeout: calls.append(1) or replies.pop(0))
    assert visuals.pixabay_search("waves", "k") == [{"videos": {}}]
    assert visuals.pixabay_search("Waves", "k") == [{"videos": {}}]  # second time from the 24 h cache
    assert len(calls) == 2


def test_pixabay_prefers_vertical_hd_then_1080p_landscape(monkeypatch, no_wait_cache):
    def hit(*files):
        return {"videos": {name: {"url": f"https://p/{w}x{h}", "width": w, "height": h}
                           for name, (w, h) in zip(["large", "medium", "small", "tiny"], files)}}

    calls = []

    def fake_get(url, params, timeout):
        calls.append(params)
        return Resp({"hits": [hit((3840, 2160), (1920, 1080), (1280, 720)), hit((1080, 1920), (720, 1280))]})

    monkeypatch.setattr(visuals.requests, "get", fake_get)
    assert visuals.pixabay_file("ocean", "k") == "https://p/1080x1920"
    assert calls[0]["key"] == "k" and calls[0]["safesearch"] == "true"

    monkeypatch.setattr(visuals.requests, "get", lambda url, params, timeout: Resp({"hits": [hit((3840, 2160), (1920, 1080), (640, 360))]}))
    assert visuals.pixabay_file("forest", "k") == "https://p/1920x1080"  # 1080p, not the 4K file
    monkeypatch.setattr(visuals.requests, "get", lambda url, params, timeout: Resp({"hits": [hit((640, 360))]}))
    assert visuals.pixabay_file("desert", "k") is None


def test_stock_falls_back_from_pixabay_to_pexels(monkeypatch):
    monkeypatch.setattr(visuals, "pixabay_file", lambda t, k: None)
    monkeypatch.setattr(visuals, "pexels_file", lambda t, k: "https://pexels/v.mp4")
    assert visuals.stock_url("x", {"pixabay_api_key": "a", "pexels_api_key": "b"}) == "https://pexels/v.mp4"
    assert visuals.stock_url("x", {"pixabay_api_key": "a"}) is None


def test_animate_generates_clips_with_wan_pipeline(cfg, tmp_path, tiny_wan):
    cfg["animate"] = {"enabled": True, "allow_cpu": True, "model": tiny_wan, "height": 32, "width": 32,
                      "frames": 5, "steps": 2, "fps": 8, "budget_minutes": 10, "max_clips": 2}
    state = {"script": {"segments": [{"text": "a", "scene": "a glowing octopus"}, {"text": "b"}, {"text": "c"}]}}
    cfg["animate"].update({"still_width": 32, "still_height": 64, "still_steps": 2})
    out = animate.run(cfg, state, tmp_path)
    assert sorted(out["clips"]) == ["0", "1"]  # clips first, max_clips respected, in script order
    assert sorted(out["stills"]) == ["2"]      # backup still only where there is no clip
    for path in out["clips"].values():
        assert visuals.duration(path) > 0
    from PIL import Image
    assert Image.open(out["stills"]["2"]).size == (32, 64)


def test_turbo_scheduler_and_vae_tiling_are_applied(tiny_wan):
    pipe = animate.load_pipeline({"model": tiny_wan, "flow_shift": 5.0})
    assert type(pipe.scheduler).__name__ == "UniPCMultistepScheduler"
    assert pipe.scheduler.config.flow_shift == 5.0
    assert getattr(pipe.vae, "use_tiling", True)


def test_animate_stops_when_budget_is_spent(cfg, tmp_path, tiny_wan):
    cfg["animate"] = {"enabled": True, "allow_cpu": True, "model": tiny_wan, "height": 32, "width": 32,
                      "frames": 5, "steps": 2, "budget_minutes": 0}
    out = animate.run(cfg, {"script": {"segments": [{"text": "a"}]}}, tmp_path)
    assert out["clips"] == {} and out["stills"] == {}


class FakeVeo:
    """Stand-in for google.genai.Client: records calls, 'renders' by copying a test video."""
    def __init__(self, video, fail_on=()):
        self.calls, self.video, self.fail_on = [], video, fail_on
        self.models, self.files, self.operations = self, self, self

    def generate_videos(self, model, prompt, config):
        self.calls.append((model, config.duration_seconds, config.aspect_ratio))
        if len(self.calls) in self.fail_on:
            raise RuntimeError("quota")
        src = self.video

        class V:
            def save(self, path):
                __import__("shutil").copy(src, path)

        class Op:
            done = True
            error = None
            response = type("R", (), {"generated_videos": [type("G", (), {"video": V()})()]})()
        return Op()

    def download(self, file):
        pass


def test_veo_makes_hook_clips_within_cost_cap_and_wan_fills_the_rest(cfg, tmp_path, tiny_wan, monkeypatch):
    fake = FakeVeo(make_video(tmp_path / "v.mp4", seconds=4))
    monkeypatch.setattr(animate, "make_veo_client", lambda key: fake)
    cfg["veo"] = {"enabled": True, "api_key": "k", "clips": 5, "max_dollars_per_video": 0.5, "price_per_second": 0.05}
    cfg["animate"] = {"enabled": True, "allow_cpu": True, "model": tiny_wan, "height": 32, "width": 32, "frames": 5,
                      "steps": 2, "still_width": 32, "still_height": 64, "still_steps": 2, "budget_minutes": 10}
    words = lambda n: " ".join(["w"] * n)
    state = {"sound": {"voice_rate": 1.0},
             "script": {"segments": [{"text": words(5)}, {"text": words(12)}, {"text": words(30)}, {"text": "x"}]}}
    out = animate.run(cfg, state, tmp_path)
    # 5 words = 2 s -> 4 s clip ($0.20); 12 words = 4.8 s -> 6 s ($0.30) => $0.50 cap reached, stop
    assert [c[1] for c in fake.calls] == [4, 6]
    assert fake.calls[0][0] == "veo-3.1-lite-generate-preview" and fake.calls[0][2] == "9:16"
    assert out["clips"]["0"].endswith("veo00.mp4") and out["clips"]["1"].endswith("veo01.mp4")
    assert out["clips"]["2"].endswith("seg02.mp4") and out["clips"]["3"].endswith("seg03.mp4")  # Wan does the rest
    assert out["stills"] == {}


def test_veo_failure_falls_back_to_wan(cfg, tmp_path, monkeypatch):
    fake = FakeVeo(make_video(tmp_path / "v.mp4", seconds=4), fail_on=(1,))
    monkeypatch.setattr(animate, "make_veo_client", lambda key: fake)
    cfg["veo"] = {"enabled": True, "api_key": "k", "clips": 2}
    state = {"sound": {"voice_rate": 1.0}, "script": {"segments": [{"text": "a b"}, {"text": "c d"}]}}
    out = animate.run(cfg, state, tmp_path)  # Wan disabled in this cfg
    assert list(out["clips"]) == ["1"]


def test_animate_disabled_returns_no_clips(cfg, tmp_path):
    assert animate.run(cfg, {"script": {"segments": []}}, tmp_path) == {"clips": {}, "stills": {}}


def test_sound_speeds_up_slightly_long_scripts_and_rejects_very_long(cfg, tmp_path):
    cfg["render"]["engine"] = "mpt"  # the old renderer: only a length check here
    out = sound.run(cfg, {"script": {"script": "word " * 160}}, tmp_path)
    assert out["voice_rate"] > 1.0 and out["estimated_seconds"] <= 60
    with pytest.raises(RuntimeError, match="too long"):
        sound.run(cfg, {"script": {"script": "word " * 250}}, tmp_path)


def make_video(path, size="1080x1920", volume=0.5, seconds=8):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"color=c=blue:s={size}:d={seconds}",
                    "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}", "-af", f"volume={volume}",
                    "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def test_verify_passes_good_video_and_flags_bad_ones(tmp_path):
    assert compile.verify(make_video(tmp_path / "ok.mp4"), 60)["passed"]
    wide = compile.verify(make_video(tmp_path / "wide.mp4", size="1920x1080"), 60)
    assert not wide["checks"]["vertical_1080x1920"]
    silent = compile.verify(make_video(tmp_path / "silent.mp4", volume=0), 60)
    assert not silent["checks"]["audio_not_silent"]


def test_hook_text_is_burned_into_first_seconds_only(tmp_path):
    font = next(iter(__import__("glob").glob("/usr/share/fonts/**/*.ttf", recursive=True)), None)
    if not font:
        pytest.skip("no font available")
    video = make_video(tmp_path / "final.mp4", seconds=6)

    def frame_mean(t):
        out = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", str(t), "-i", str(video), "-frames:v", "1",
                              "-vf", "crop=1080:500:0:200,format=gray,scale=1:1", "-f", "rawvideo", "-"],
                             capture_output=True).stdout
        return out[0]

    before = frame_mean(1)
    compile.add_hook_text(video, "Three hearts. Blue blood. Why?", font)
    assert frame_mean(1) != before          # text box drawn at 1 s
    assert abs(frame_mean(5) - before) <= 2  # gone after 3 s
    assert compile.verify(video, 60)["checks"]["has_audio"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["final.mp4"]


def test_publish_only_uploads_after_yes(cfg, monkeypatch, tmp_path):
    monkeypatch.setattr("agents.common.HISTORY_FILE", tmp_path / "h.json")
    uploaded = []
    monkeypatch.setattr(publish, "upload", lambda c, v, body: uploaded.append((v, body)) and "VID123" or "VID123")
    state = {"trend": {"topic": "Octopus"}, "compile": {"video": "final.mp4", "duration": 40},
             "script": {"title": "Octopuses", "description": "d", "tags": ["a"], "script": "s"}}

    monkeypatch.setattr("builtins.input", lambda _: "n")
    assert publish.run(cfg, state, tmp_path) == {"uploaded": False}
    assert uploaded == []

    monkeypatch.setattr("builtins.input", lambda _: "y")
    assert publish.run(cfg, state, tmp_path) == {"uploaded": True, "video_id": "VID123"}
    video, body = uploaded[0]
    assert video == str(tmp_path / "final.mp4")
    assert "Pixabay" not in body["snippet"]["description"]
    with_stock = publish.build_body(cfg, state["script"], [{"kind": "3d"}, {"kind": "stock"}])
    assert "Stock footage from Pixabay." in with_stock["snippet"]["description"]
    assert body["snippet"]["title"] == "Octopuses #Shorts"
    assert body["status"] == {"privacyStatus": "private", "selfDeclaredMadeForKids": False, "containsSyntheticMedia": False}


def test_script_never_fails_on_a_too_long_draft_and_keeps_hook_and_ending(cfg, tmp_path):
    # today's real failure: the model kept writing ~120-140 words for a 75-word target
    cfg["script"] = {"target_words": 75}
    state = {"trend": {"topic": "Octopus"}, "research": {"facts": [{"fact": "f"}], "best_hook_fact": "h", "sources": []}}
    out = script.run(cfg, state, tmp_path)
    words = len(out["script"].split())
    assert 56 <= words <= 93
    assert out["segments"][0]["text"].startswith("An octopus has three hearts")  # hook kept
    assert out["segments"][-1]["text"].startswith("Which octopus fact surprised you most")  # loop ending kept
    assert fake_ollama.State.script_calls >= 3  # kept retrying, then trimmed the best draft instead of failing


def test_trim_drops_middle_lines_only():
    segs = [{"text": w} for w in ["hook a b", "m1 a b", "m2 a b", "m3 a b", "m4 a b", "end a b"]]
    out = script.trim_to_length(segs, 12)
    assert [s["text"] for s in out] == ["hook a b", "m1 a b", "m2 a b", "end a b"]


def tone(path, seconds, lead=0.0):
    """A test 'voice': optional leading silence, then a tone."""
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency=300:duration={seconds}",
                    "-af", f"adelay={int(lead * 1000)}", "-ar", "24000", str(path)], check=True)
    return Path(path).read_bytes()


def test_sound_records_each_line_and_falls_back_to_edge(cfg, monkeypatch, tmp_path):
    calls = []

    def fake_record(cfg, texts, engine):
        calls.append(engine)
        if engine == "chatterbox":
            raise RuntimeError("Modal is down")
        return [(tone(tmp_path / f"t{i}.mp3", 2.0), ".mp3", [{"word": "hi", "start": 0.1, "end": 0.4}])
                for i, _ in enumerate(texts)]

    monkeypatch.setattr(sound, "record", fake_record)
    cfg["sound"]["engine"] = "chatterbox"
    state = {"script": {"segments": [{"text": "one two"}, {"text": "three four"}]}}
    out = sound.run(cfg, state, tmp_path)
    assert calls == ["chatterbox", "edge"] and out["engine"] == "edge"
    assert len(out["segments"]) == 2
    assert abs(out["segments"][0]["seconds"] - 2.35) < 0.08  # the line plus a breath
    assert out["segments"][0]["words"] == [{"word": "hi", "start": 0.1, "end": 0.4}]


def test_sound_trims_silence_and_speeds_up_to_fit(cfg, monkeypatch, tmp_path):
    monkeypatch.setattr(sound, "record", lambda cfg, texts, engine: [
        (tone(tmp_path / f"t{i}.wav", 16.0, lead=1.0), ".wav", None) for i, _ in enumerate(texts)])
    cfg["sound"]["engine"] = "chatterbox"
    out = sound.run(cfg, {"script": {"segments": [{"text": "a"}] * 4}}, tmp_path)
    assert out["total_seconds"] <= 59.5  # 4 x 16 s = 64 s, sped up to fit (the leading second was trimmed)
    with pytest.raises(RuntimeError, match="too long"):
        sound.run(cfg, {"script": {"segments": [{"text": "a"}] * 5}}, tmp_path / "x")


def test_caption_times_follow_the_voice_and_fill_gaps():
    words = "Why does Ceres, a dwarf planet, hide an ocean?".split()
    timed = [{"word": w, "start": s, "end": e} for w, s, e in
             [("Why", .1, .3), ("does", .3, .5), ("Ceres", .5, .9), ("hide", 1.8, 2.0), ("an", 2.0, 2.1), ("ocean", 2.1, 2.6)]]
    out = compile.assign_times(words, timed, 3.0)
    assert [w for w, _, _ in out] == words
    assert out[2][1:] == (.5, .9) and out[6][1] == 1.8
    assert .9 <= out[3][1] < out[4][1] < out[5][1] < 1.8  # unmatched words spread over the gap, in order
    spread = compile.assign_times(["a", "b"], None, 2.0)
    assert spread[0][1] == 0 and abs(spread[-1][2] - 2.0) < 1e-6


def test_ffmpeg_render_joins_clips_voice_music_and_captions(cfg, monkeypatch, tmp_path):
    font = next(iter(__import__("glob").glob("/usr/share/fonts/**/DejaVuSans-Bold.ttf", recursive=True)), None)
    if not font:
        pytest.skip("no font available")
    monkeypatch.setattr(compile, "whisper_words", lambda path: None)
    music = tmp_path / "songs"
    music.mkdir()
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=880:duration=3",
                    str(music / "song.mp3")], check=True)
    clips, voice = [], []
    for i in range(2):
        clips.append(make_video(tmp_path / f"c{i}.mp4", seconds=2.5))
        tone(tmp_path / f"v{i}.wav", 2.5)
        voice.append({"file": str(tmp_path / f"v{i}.wav"), "seconds": 2.5, "words": None})
    cfg["render"].update({"hook_font_file": font})
    cfg["sound"]["music_dir"] = str(music)
    state = {"script": {"segments": [{"text": "Why is the sky blue?"}, {"text": "Because of tiny molecules."}],
                        "hook_text": "Why is the sky blue?"},
             "sound": {"segments": voice},
             "visuals": {"materials": [{"segment": i, "file": str(c), "seconds": 2.5} for i, c in enumerate(clips)]}}
    out = compile.run(cfg, state, tmp_path)
    assert out["passed"] and abs(out["duration"] - 7.5) < 0.2  # 5 s of voice + the 2.5 s end card
    assert out["mean_volume_db"] > -35


def test_gemini_picks_newest_stable_flash_and_waits_out_rate_limits(monkeypatch):
    from agents import common
    common._gemini_model.clear()
    models = {"models": [{"name": f"models/{n}", "supportedGenerationMethods": ["generateContent"]} for n in
                         ["gemini-3.6-flash", "gemini-3.8-flash", "gemini-3.8-flash-lite", "gemini-3.9-flash-preview",
                          "gemini-3.8-pro"]]}
    monkeypatch.setattr(common.requests, "get", lambda url, headers, params, timeout: Resp(models))
    posts = []

    class Busy:
        status_code, headers = 429, {"Retry-After": "1"}

    def fake_post(url, json, headers, timeout):
        posts.append(url)
        if len(posts) == 1:
            return Busy()
        return Resp({"candidates": [{"content": {"parts": [{"text": "thinking...", "thought": True},
                                                           {"text": '{"topic": "x"}'}]}}]})
    monkeypatch.setattr(common.requests, "post", fake_post)
    monkeypatch.setattr(common.time, "sleep", lambda s: None)
    cfg = {"llm": {"provider": "gemini", "api_key": "k", "model": ""}}
    assert common.ask_llm_json(cfg, "sys", "user", ["topic"]) == {"topic": "x"}
    assert posts[-1].endswith("/models/gemini-3.8-flash:generateContent") and len(posts) == 2


def test_gpu_spending_guard_shares_the_month_fairly(cfg, monkeypatch, tmp_path):
    from agents import gpu
    monkeypatch.setattr(gpu, "SPEND_FILE", tmp_path / "spend.json")
    monkeypatch.setattr(gpu, "local_gpu", lambda: False)
    cfg["modal"] = {"enabled": True, "gpu": "L4", "monthly_usd_limit": 38}
    assert gpu.use_modal(cfg)
    assert gpu.todays_gpu_seconds(cfg, 600) == 600  # plenty left: what was asked
    gpu.record_spend(37.9)
    assert gpu.todays_gpu_seconds(cfg, 600) < 600 * 0.5  # $0.10 left this month: a few minutes at most
    gpu.record_spend(1.0)
    assert gpu.todays_gpu_seconds(cfg, 600) == 0  # over the limit: no GPU time at all


def test_animate_brings_real_photos_to_life(cfg, monkeypatch, tmp_path, tiny_wan):
    from io import BytesIO
    from PIL import Image
    buf = BytesIO()
    Image.new("RGB", (300, 200), (30, 120, 220)).save(buf, "JPEG")

    class Photo:
        content, status_code, headers = buf.getvalue(), 200, {}
        def raise_for_status(self): pass
    monkeypatch.setattr(animate.requests, "get", lambda url, **kw: Photo())
    cfg["animate"] = {"enabled": True, "allow_cpu": True, "model": tiny_wan, "height": 32, "width": 32,
                      "steps": 2, "fps": 8, "budget_minutes": 10, "stills": False, "max_frames": 21}
    state = {"research": {"images": [{"url": "https://upload.wikimedia.org/x.jpg"}]},
             "sound": {"segments": [{"seconds": 1.0}, {"seconds": 6.0}]},
             "script": {"segments": [{"text": "a", "image": 0, "scene": "slow push-in"}, {"text": "b", "scene": "a ship"}]}}
    jobs = animate.make_jobs(cfg, state, skip=set())
    assert jobs[0]["image"] and "slow push-in" in jobs[0]["prompt"] and jobs[1]["image"] is None
    assert jobs[0]["frames"] == 13 and jobs[1]["frames"] == 21  # long enough for the line, within max_frames
    out = animate.run(cfg, state, tmp_path)
    assert sorted(out["clips"]) == ["0", "1"] and out["animated_photos"] == ["0"]


def test_topics_rotate_daily_and_evergreen_days_need_no_trend_data(cfg, monkeypatch, tmp_path):
    days = []
    for yday in range(4):
        monkeypatch.setattr(trend.time if hasattr(trend, "time") else __import__("time"), "localtime",
                            lambda yday=yday: __import__("types").SimpleNamespace(tm_yday=yday))
        days.append(trend.todays_type(cfg))
    assert days == ["trending", "unknown_facts", "explained_simply", "history_lesson"]
    cfg["topics"] = {"mix": ["history_lesson"], "subjects": ["inventions"]}
    cfg["trend"]["youtube_api_key"] = ""
    monkeypatch.setattr(trend, "wiki_depth", lambda title: 90000)
    out = trend.run(cfg, {}, tmp_path)  # no rising posts at all: still picks an evergreen topic
    assert out["content_type"] == "history_lesson" and out["topic"]


def test_empty_override_means_not_set():
    from agents.common import deep_merge
    base = {"visuals": {"pixabay_api_key": "real"}, "llm": {"model": "x"}}
    out = deep_merge(base, {"visuals": {"pixabay_api_key": "", "prefer_stock": True}, "llm": {"api_key": ""}})
    assert out["visuals"] == {"pixabay_api_key": "real", "prefer_stock": True}
    assert out["llm"] == {"model": "x", "api_key": ""}  # a new key may still be empty


def test_visuals_prefers_matching_real_footage_over_ai_shot(cfg, monkeypatch, tmp_path):
    ai = make_video(tmp_path / "ai.mp4", seconds=3)
    real = make_video(tmp_path / "real.mp4", seconds=3)
    scores = []

    def fake_score(cfg, video, line, scene=""):
        scores.append(line)
        return 2.0  # the AI shot shows something else
    monkeypatch.setattr(visuals, "match_score", fake_score)
    monkeypatch.setattr(visuals, "find_stock", lambda cfg, seg, out_dir, i, min_score=6: real)
    cfg["visuals"] = {"pixabay_api_key": "k", "check_match": True}
    state = {"sound": {"voice_rate": 1.0, "segments": [{"seconds": 2.0}]},
             "animate": {"clips": {"0": str(ai)}, "stills": {}},
             "script": {"segments": [{"text": "a phone camera recording", "scene": "phone", "search_terms": ["phone"]}]}}
    out = visuals.run(cfg, state, tmp_path)["materials"]
    assert out[0]["kind"] == "stock" and scores == []  # matching real footage wins before any AI shot


def test_voice_is_polished_for_clarity(cfg, monkeypatch, tmp_path):
    seen = []
    real_run = sound.subprocess.run
    monkeypatch.setattr(sound.subprocess, "run", lambda cmd, **kw: (seen.append(cmd), real_run(cmd, **kw))[1])
    monkeypatch.setattr(sound, "record", lambda cfg, texts, engine: [(tone(tmp_path / "t.wav", 1.0), ".wav", None)])
    cfg["sound"]["engine"] = "chatterbox"
    sound.run(cfg, {"script": {"segments": [{"text": "a"}]}}, tmp_path)
    assert any("equalizer=f=3500" in " ".join(map(str, c)) for c in seen)


def test_visuals_uses_spare_topic_photo_before_repeating_a_shot(cfg, monkeypatch, tmp_path):
    from io import BytesIO
    from PIL import Image
    buf = BytesIO()
    Image.new("RGB", (900, 1600), (30, 120, 220)).save(buf, "JPEG")

    class Resp:
        content, status_code, headers = buf.getvalue(), 200, {}
        def raise_for_status(self): pass
    monkeypatch.setattr(visuals.requests, "get", lambda url, **kw: Resp())
    real = make_video(tmp_path / "real.mp4", seconds=3)
    found = iter([real, None, None, None, None])  # line 0 has footage; line 1 has none
    monkeypatch.setattr(visuals, "find_stock", lambda cfg, seg, out_dir, i, min_score=6: next(found))
    cfg["visuals"] = {"pixabay_api_key": "k"}
    state = {"sound": {"voice_rate": 1.0, "segments": [{"seconds": 2.0}, {"seconds": 2.0}]},
             "animate": {"clips": {}, "stills": {}},
             "research": {"images": [{"url": "https://upload.wikimedia.org/a.jpg"}]},
             "script": {"segments": [{"text": "a toaster", "search_terms": ["toaster"]},
                                     {"text": "wired into the earth", "search_terms": ["ground rod"]}]}}
    out = visuals.run(cfg, state, tmp_path)["materials"]
    assert [m["kind"] for m in out] == ["stock", "image"]


def test_rushed_voice_is_slowed_to_a_storytelling_pace(cfg, monkeypatch, tmp_path):
    monkeypatch.setattr(sound, "record", lambda cfg, texts, engine: [(tone(tmp_path / "t.wav", 1.0), ".wav", None)])
    cfg["sound"]["engine"] = "chatterbox"
    out = sound.run(cfg, {"script": {"segments": [{"text": "six words said in one second"}]}}, tmp_path)
    assert out["segments"][0]["seconds"] > 1.5  # 360 words/min slowed by the 0.85x floor, pause included


def test_gemini_moves_to_another_model_when_quota_runs_out(monkeypatch):
    from agents import common
    common._gemini_model.clear()
    models = {"models": [{"name": f"models/{n}", "supportedGenerationMethods": ["generateContent"]} for n in
                         ["gemini-3.6-flash", "gemini-3.8-flash", "gemini-3.8-flash-lite"]]}
    monkeypatch.setattr(common.requests, "get", lambda url, headers, params, timeout: Resp(models))
    posts = []

    class Busy:
        status_code, headers = 429, {"Retry-After": "1"}

    def fake_post(url, json, headers, timeout):
        posts.append(url)
        if "3.8-flash:" in url:
            return Busy()  # the main model's daily quota is gone
        return Resp({"candidates": [{"content": {"parts": [{"text": '{"topic": "x"}'}]}}]})
    monkeypatch.setattr(common.requests, "post", fake_post)
    monkeypatch.setattr(common.time, "sleep", lambda s: None)
    cfg = {"llm": {"provider": "gemini", "api_key": "k2", "model": ""}}
    assert common.ask_llm_json(cfg, "sys", "user", ["topic"]) == {"topic": "x"}
    assert posts[-1].endswith("/models/gemini-3.6-flash:generateContent")


def test_script_that_trails_off_is_rewritten(cfg, monkeypatch):
    from agents import script
    answers = iter([
        {"title": "t", "description": "d", "chosen_hook": "h", "segments": [{"text": "one two three proves..."}]},
        {"title": "t", "description": "d", "chosen_hook": "h", "segments": [{"text": "one two three, so it works."}]},
    ])
    monkeypatch.setattr(script, "ask_llm_json", lambda *a, **k: next(answers))
    out = script.write(cfg, "user", 1, 3, 6, 4)
    assert out["segments"][0]["text"].endswith("works.")


def test_garbled_voice_line_is_recorded_again(cfg, monkeypatch, tmp_path):
    calls = []

    def fake_record(cfg, texts, engine):
        calls.append((list(texts), cfg["sound"].get("seed", 0)))
        return [(tone(tmp_path / f"t{len(calls)}{n}.wav", 1.0), ".wav", None) for n, _ in enumerate(texts)]
    heard_ok = {"first line": [True, True], "second line": [False, True]}  # line 2 comes out garbled once
    monkeypatch.setattr(sound, "record", fake_record)
    monkeypatch.setattr(sound, "said_right", lambda path, text: heard_ok[text].pop(0))
    cfg["sound"]["engine"] = "chatterbox"
    out = sound.run(cfg, {"script": {"segments": [{"text": "first line"}, {"text": "second line"}]}}, tmp_path)
    assert calls == [(["first line", "second line"], 0), (["second line"], 1)] and out["engine"] == "chatterbox"


def test_line_with_two_scenes_becomes_two_quick_shots_and_two_cut_sounds(cfg):
    from agents import animate, compile as comp
    cfg["animate"] = {"style": "clean 3D", "fps": 24}
    state = {"script": {"segments": [{"text": "hook line", "scenes": ["a toaster", "toast popping up"]},
                                     {"text": "second line", "scene": "a kitchen"}]},
             "sound": {"segments": [{"seconds": 4.0}, {"seconds": 3.0}], "voice_rate": 1.0}}
    jobs = animate.make_jobs(cfg, state, skip=set())
    assert [j["key"] for j in jobs] == ["0.0", "0.1", "1"]
    assert jobs[0]["frames"] < animate.frames_for(4.0, cfg["animate"])  # each shot covers half the line
    materials = [{"segment": 0, "seconds": 4.0, "kind": "3d"}, {"segment": 1, "seconds": 3.0, "kind": "3d"}]
    assert comp.cut_times(state, materials) == [2.0, 4.0]


def test_premade_shot_pictures_become_image_to_video_jobs(cfg, tmp_path):
    from PIL import Image
    (tmp_path / "shots").mkdir()
    for k in range(2):
        Image.new("RGB", (768, 1376), (200, 220, 255)).save(tmp_path / "shots" / f"{k}.jpg")
    cfg["animate"] = {"fps": 24}
    state = {"script": {"segments": [{"text": "a line", "scenes": ["ball on tee", "ball flies"],
                                      "shot_images": ["shots/0.jpg", "shots/1.jpg"]}]},
             "sound": {"segments": [{"seconds": 4.0}], "voice_rate": 1.0}}
    jobs = animate.make_jobs(cfg, state, skip=set(), base=tmp_path)
    assert [j["key"] for j in jobs] == ["0.0", "0.1"] and all(j["image"] for j in jobs)
    assert "ball flies" in jobs[1]["prompt"]


def test_dissolve_join_keeps_total_length(tmp_path):
    from agents.common import dissolve_join, media_seconds

    parts = []
    for k, (c, d) in enumerate([("red", 2), ("blue", 1.5), ("green", 3)]):
        p = tmp_path / f"{k}.mp4"
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"color=c={c}:s=180x320:d={d}:r=30",
                        "-pix_fmt", "yuv420p", str(p)], check=True)
        parts.append(p)
    out = dissolve_join(parts, tmp_path / "out.mp4")
    assert abs(media_seconds(out) - 6.5) < 0.1  # same as a plain join: the voice stays in sync


def test_fit_clip_fills_the_shot(tmp_path):
    from agents.common import media_seconds
    from agents.visuals import fit_clip

    src = tmp_path / "c.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=512x896:d=4:r=24",
                    "-pix_fmt", "yuv420p", str(src)], check=True)
    for want in (2.5, 5.0, 7.0):  # shorter (trim), a bit longer (slow down), much longer (slow + hold)
        out = fit_clip(src, want, tmp_path / f"o{want}.mp4")
        assert abs(media_seconds(out) - want) < 0.1
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=width,height", "-of", "csv=p=0",
                            str(out)], capture_output=True, text=True).stdout.strip()
    assert probe == "1080,1920"


def test_pictured_shot_uses_its_moving_clip(tmp_path):
    from agents.animate import make_jobs

    (tmp_path / "shots").mkdir()
    (tmp_path / "clips").mkdir()
    from PIL import Image
    Image.new("RGB", (64, 112)).save(tmp_path / "shots" / "0.jpg")
    Image.new("RGB", (64, 112)).save(tmp_path / "shots" / "1.jpg")
    (tmp_path / "clips" / "1.mp4").write_bytes(b"x")
    state = {"script": {"segments": [{"text": "one two three four five six", "scenes": ["a", "b"],
                                      "shot_images": ["shots/0.jpg", "shots/1.jpg"]}]},
             "sound": {"segments": [{"seconds": 4.0}]}}
    jobs = make_jobs({"animate": {}}, state, set(), base=tmp_path)
    assert [bool(j.get("image")) for j in jobs] == [True, False]
    assert jobs[1]["clip"].endswith("clips/1.mp4") and abs(jobs[1]["seconds"] - 2.0) < 1e-6


def test_label_spells_out_tilde(tmp_path):
    from agents.visuals import add_label

    clip = tmp_path / "c.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=180x320:d=1",
                    "-pix_fmt", "yuv420p", str(clip)], check=True)
    fonts = sorted(Path("/usr/share/fonts").rglob("*.ttf"))
    if not fonts:
        pytest.skip("no font installed")
    add_label(clip, "Blue scatters ~4x more", str(fonts[0]))
    assert (tmp_path / "label.txt").read_text() == "BLUE SCATTERS\nABOUT 4X MORE"
