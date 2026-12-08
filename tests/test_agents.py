"""Unit tests for each agent. External APIs are faked; ffmpeg checks run for real."""
import subprocess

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

    def fake_get(url, params, timeout):
        calls.append((url, params))
        if url.endswith("/search"):
            return Resp({"items": [{"id": {"videoId": "a"}}, {"id": {"videoId": "b"}}]})
        return Resp({"items": [
            {"id": "a", "snippet": {"title": "Octopus opens a jar #shorts"}, "statistics": {"viewCount": "900", "likeCount": "10"}},
            {"id": "b", "snippet": {"title": "Cat video"}, "statistics": {"viewCount": "100"}},
        ]})

    monkeypatch.setattr(trend.requests, "get", fake_get)
    out = trend.run(cfg, {}, tmp_path)
    assert out["topic"] == "Octopus intelligence"
    assert out["evidence"][0]["url"] == "https://www.youtube.com/shorts/a"
    search = calls[0][1]
    assert search["videoDuration"] == "short" and search["order"] == "viewCount" and search["regionCode"] == "IN"


def test_trend_fails_clearly_without_any_source(cfg, tmp_path):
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
    monkeypatch.setattr(visuals, "pixabay_file", lambda term, key: None if term == "rare thing" else "https://x/v.mp4")
    monkeypatch.setattr(visuals, "download", lambda url, path: __import__("shutil").copy(stock, path) and path)
    seven_words, twenty_words = "one two three four five six seven", " ".join(["w"] * 20)
    state = {"sound": {"voice_rate": 1.0}, "animate": {"clips": {"0": str(ai)}},
             "script": {"segments": [{"text": twenty_words, "search_terms": ["x"]},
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
        content = buf.getvalue()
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
