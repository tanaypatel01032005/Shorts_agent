"""Telegram approval flow: Kaggle job sends the video, the hourly checker uploads on ✅ and skips on ❌."""
import json
import subprocess

import pytest

from cloud import approve_cloud, kaggle_job, setup_helper, telegram

OWNER = 111


class FakeTelegram:
    def __init__(self, updates=()):
        self.updates, self.calls = list(updates), []

    def post(self, url, data=None, files=None, timeout=None):
        method = url.rsplit("/", 1)[1]
        params = {k: (json.loads(v) if isinstance(v, str) and v[:1] in "[{" else v) for k, v in (data or {}).items()}
        if files:
            params["_file_bytes"] = len(files["video"][1].read())
        self.calls.append((method, params))
        result = True
        if method == "getUpdates":
            result = [] if "offset" in params else self.updates
        if method in ("sendMessage", "sendVideo"):
            result = {"message_id": 5}
        return type("R", (), {"json": lambda s: {"ok": True, "result": result}, "text": ""})()

    def methods(self):
        return [m for m, _ in self.calls]


def press(pid, data, chat=OWNER, update_id=1):
    return {"update_id": update_id, "callback_query": {"id": pid, "data": data,
                                                       "message": {"message_id": 9, "chat": {"id": chat}}}}


def make_video(path, seconds=3):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"color=c=blue:s=1080x1920:d={seconds}",
                    "-f", "lavfi", "-i", f"sine=duration={seconds}", "-shortest", "-c:v", "libx264", "-pix_fmt",
                    "yuv420p", str(path)], check=True)
    return path


@pytest.fixture
def fake(monkeypatch):
    f = FakeTelegram()
    monkeypatch.setattr(telegram.requests, "post", f.post)
    return f


def test_send_for_approval_sends_small_preview_with_buttons(fake, tmp_path):
    video = make_video(tmp_path / "final.mp4")
    telegram.send_for_approval("T", OWNER, video, "20261207-010000", "caption " * 300)
    method, params = fake.calls[0]
    assert method == "sendVideo" and params["chat_id"] == OWNER and params["_file_bytes"] > 0
    assert len(params["caption"]) <= 1024
    buttons = params["reply_markup"]["inline_keyboard"][0]
    assert [b["callback_data"] for b in buttons] == ["approve:20261207-010000", "deny:20261207-010000"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["final.mp4"]  # preview cleaned up


def test_only_the_owners_taps_count(fake):
    fake.updates = [press("a", "approve:r1", chat=999, update_id=1), press("b", "deny:r1", update_id=2)]
    presses, last = telegram.get_button_presses("T", OWNER)
    assert [p["id"] for p in presses] == ["b"] and last == 2


@pytest.fixture
def checker(monkeypatch, tmp_path):
    cfg = {"telegram": {"bot_token": "T", "chat_id": str(OWNER)}, "cloud": {"kaggle_user": "alice"},
           "youtube_upload": {"privacy": "private"}}
    monkeypatch.setattr(approve_cloud, "load_config", lambda: cfg)
    run = tmp_path / "20261207-010000"
    run.mkdir()
    (run / "final.mp4").write_bytes(b"video")
    for name, data in {"compile": {}, "trend": {"topic": "Octopus"},
                       "script": {"title": "Octopus facts", "description": "d", "tags": []}}.items():
        (run / f"{name}.json").write_text(json.dumps(data))
    monkeypatch.setattr(approve_cloud, "download_run", lambda user, run_id, dest: run if run_id == run.name else None)
    uploads = []
    monkeypatch.setattr(approve_cloud.publish, "upload",
                        lambda c, video, body, interactive: uploads.append((video, body, interactive)) or "VID1")
    return uploads


def test_approve_uploads_once_even_after_double_tap(fake, checker):
    fake.updates = [press("a", "approve:20261207-010000", update_id=1), press("b", "approve:20261207-010000", update_id=2)]
    approve_cloud.main()
    assert len(checker) == 1
    video, body, interactive = checker[0]
    assert video.endswith("final.mp4") and body["snippet"]["title"] == "Octopus facts #Shorts" and interactive is False
    texts = [p["text"] for m, p in fake.calls if m == "sendMessage"]
    assert any("https://youtube.com/shorts/VID1" in t for t in texts)
    assert ("getUpdates", {"offset": 3, "timeout": 0}) in fake.calls  # taps confirmed, never handled again


def test_skip_uploads_nothing(fake, checker):
    fake.updates = [press("a", "deny:20261207-010000")]
    approve_cloud.main()
    assert checker == []
    assert "editMessageReplyMarkup" in fake.methods()  # buttons removed


def test_failed_upload_keeps_buttons_for_retry(fake, checker, monkeypatch):
    monkeypatch.setattr(approve_cloud.publish, "upload", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("quota")))
    fake.updates = [press("a", "approve:20261207-010000")]
    approve_cloud.main()
    assert "editMessageReplyMarkup" not in fake.methods()
    assert any("Upload failed: quota" in p.get("text", "") for m, p in fake.calls if m == "sendMessage")


def test_old_video_is_reported_not_uploaded(fake, checker):
    fake.updates = [press("a", "approve:19990101-000000")]
    approve_cloud.main()
    assert checker == []
    assert any("replaced by a newer one" in p.get("text", "") for m, p in fake.calls if m == "sendMessage")


def test_no_taps_does_nothing(fake, checker):
    approve_cloud.main()
    assert fake.methods() == ["getUpdates"]


def test_kaggle_job_sends_video_or_failure_notice(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(kaggle_job, "WORK", tmp_path)
    cfg = {"telegram": {"bot_token": "T", "chat_id": OWNER}, "cloud": {"kaggle_user": "alice"}}
    kaggle_job.notify(cfg, {"error": "boom"})
    assert fake.calls[-1][0] == "sendMessage" and "failed" in fake.calls[-1][1]["text"]

    run = tmp_path / "runs" / "20261207-010000"
    run.mkdir(parents=True)
    make_video(run / "final.mp4")
    (run / "compile.json").write_text("{}")
    (run / "trend.json").write_text('{"topic": "Octopus"}')
    (run / "script.json").write_text('{"title": "Octopus facts", "script": "An octopus has three hearts."}')
    kaggle_job.notify(cfg, {})
    method, params = fake.calls[-1]
    assert method == "sendVideo" and "Octopus facts" in params["caption"]


def test_setup_helper_saves_chat_id(tmp_path, monkeypatch):
    (tmp_path / "config.toml").write_text('[telegram]\nbot_token = "T"\nchat_id = ""\n')
    monkeypatch.setattr(setup_helper, "ROOT", tmp_path)
    setup_helper.save_chat_id(12345)
    assert 'chat_id = "12345"' in (tmp_path / "config.toml").read_text()


def test_cloud_upload_never_opens_a_browser(tmp_path, monkeypatch):
    from agents import publish
    monkeypatch.setattr(publish, "ROOT", tmp_path)
    with pytest.raises(RuntimeError, match="Renew YouTube login"):
        publish.youtube_client({"youtube_upload": {}}, interactive=False)


def test_expired_youtube_login_gives_clear_message(tmp_path, monkeypatch):
    from google.auth.exceptions import RefreshError
    from google.oauth2.credentials import Credentials
    from agents import publish
    monkeypatch.setattr(publish, "ROOT", tmp_path)
    (tmp_path / "token.json").write_text(json.dumps({"token": "t", "refresh_token": "r", "client_id": "c",
                                                     "client_secret": "s", "expiry": "2000-01-01T00:00:00Z"}))
    monkeypatch.setattr(Credentials, "refresh", lambda self, req: (_ for _ in ()).throw(RefreshError("invalid_grant")))
    with pytest.raises(RuntimeError, match="expired"):
        publish.youtube_client({"youtube_upload": {}}, interactive=False)


def test_renewal_help_and_github_pages():
    from agents import publish
    assert "Renew YouTube login.bat" in publish.EXPIRED_HELP and "Ctrl+V" in publish.EXPIRED_HELP
    assert len(publish.EXPIRED_HELP) < 4096  # fits in one Telegram message
    cfg = {"cloud": {"github_repo": "tanay010305/shorts-agent"}}
    assert setup_helper.secret_page(cfg, "YT_TOKEN") == \
        "https://github.com/tanay010305/shorts-agent/settings/secrets/actions/YT_TOKEN"
    assert setup_helper.secret_page(cfg, "YT_TOKEN", first_time=True).endswith("/settings/secrets/actions/new")
    assert setup_helper.secret_page({"cloud": {}}, "YT_TOKEN") == ""


def test_renew_bat_runs_youtube_only():
    from pathlib import Path
    bat = (Path(__file__).parent.parent / "Renew YouTube login.bat").read_bytes()
    assert b"\r\n" in bat and b"setup_helper.py --youtube-only" in bat and b"activate.bat" in bat


def test_upload_failure_message_carries_renewal_steps(fake, checker, monkeypatch):
    from agents import publish
    monkeypatch.setattr(approve_cloud.publish, "upload",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError(publish.EXPIRED_HELP)))
    fake.updates = [press("a", "approve:20261207-010000")]
    approve_cloud.main()
    sent = [p["text"] for m, p in fake.calls if m == "sendMessage"][-1]
    assert "Renew YouTube login.bat" in sent and "tap ✅ Upload again" in sent


def test_decisions_records_only_owner_taps(monkeypatch, tmp_path):
    from cloud import decisions

    f = FakeTelegram([press("a", "approve:20261224-tea", update_id=1),
                      press("b", "approve:20261224-evil", chat=999, update_id=2),
                      press("c", "deny:../x", update_id=3)])
    monkeypatch.setattr(telegram.requests, "post", f.post)
    monkeypatch.setattr(decisions, "load_config", lambda: {"telegram": {"bot_token": "t", "chat_id": OWNER}})
    monkeypatch.setattr(decisions, "DECISIONS", tmp_path)
    decisions.main()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["20261224-tea.json"]
    assert json.loads((tmp_path / "20261224-tea.json").read_text())["action"] == "approve"
    assert any(m == "getUpdates" and p.get("offset") == 4 for m, p in f.calls)  # taps confirmed


def test_draw_shots_picks_missing_realistic_shots(tmp_path):
    from cloud import draw_shots

    (tmp_path / "shots").mkdir()
    (tmp_path / "shots" / "0.jpg").write_bytes(b"x")
    shots = [{"n": 0, "engine": "photo", "prompt": "a"}, {"n": 1, "engine": "cgi", "prompt": "b"},
             {"n": 2, "engine": "nano", "prompt": "c"}]
    assert [s["n"] for s in draw_shots.todo(shots, tmp_path, set())] == [1]
    assert [s["n"] for s in draw_shots.todo(shots, tmp_path, {0, 2})] == [0]
