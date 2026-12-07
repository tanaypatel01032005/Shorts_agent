"""Act on your Telegram taps: upload the video on ✅ Upload, do nothing on ❌ Skip.

Run every hour by GitHub Actions (.github/workflows/approve.yml), so no PC is needed.
Only taps from the chat_id in config.toml count; anyone else pressing buttons is ignored.
"""
import json
import subprocess
import sys
import tarfile
import tempfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agents import publish  # noqa: E402
from agents.common import load_config  # noqa: E402
from cloud import telegram  # noqa: E402


def find_run(folder: Path, run_id: str) -> Path | None:
    return next((p.parent for p in folder.rglob("compile.json") if p.parent.name == run_id), None)


def download_run(user: str, run_id: str, dest: Path) -> Path | None:
    """Find this run in the latest Kaggle output, or else in the private shorts-runs dataset."""
    subprocess.run(["kaggle", "kernels", "output", f"{user}/shorts-daily", "-p", str(dest / "kaggle"), "-o", "-q"])
    run = find_run(dest / "kaggle", run_id)
    if run:
        return run
    colab = dest / "colab"
    subprocess.run(["kaggle", "datasets", "download", f"{user}/shorts-runs", "-p", str(colab), "--unzip", "-q"])
    for archive in list(colab.rglob("*.tar")) + list(colab.rglob("*.tar.gz")):
        with tarfile.open(archive) as tar:
            tar.extractall(archive.parent, filter="data")
    return find_run(colab, run_id)


def upload_run(cfg: dict, run: Path) -> tuple[str, str]:
    state = {p.stem: json.loads(p.read_text()) for p in run.glob("*.json")}
    body = publish.build_body(cfg, state["script"], state.get("visuals", {}).get("materials"))
    video_id = publish.upload(cfg, str(run / "final.mp4"), body, interactive=False)
    return video_id, body["status"]["privacyStatus"]


def main():
    cfg = load_config()
    tg, user = cfg["telegram"], cfg["cloud"]["kaggle_user"]
    token, chat = tg["bot_token"], tg["chat_id"]
    presses, last = telegram.get_button_presses(token, chat)
    if last is None:
        print("No new taps.")
        return
    try:
        latest = {}  # the last tap per video wins, so a double tap can't upload twice
        for press in presses:
            action, _, run_id = press.get("data", "").partition(":")
            if action in ("approve", "deny") and run_id:
                if run_id in latest:
                    telegram.call(token, "answerCallbackQuery", callback_query_id=latest[run_id][1]["id"])
                latest[run_id] = (action, press)
        for run_id, (action, press) in latest.items():
            if action == "deny":
                telegram.answer_press(token, press, "Skipped")
                telegram.send_message(token, chat, "❌ Skipped. Nothing was uploaded.")
                continue
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    run = download_run(user, run_id, Path(tmp))
                    if run is None:
                        telegram.answer_press(token, press, "No longer available")
                        telegram.send_message(token, chat, "This video was replaced by a newer one, so it can't be uploaded.")
                        continue
                    video_id, privacy = upload_run(cfg, run)
            except Exception as e:  # keep the buttons so you can tap again
                telegram.call(token, "answerCallbackQuery", callback_query_id=press["id"], text="Upload failed")
                telegram.send_message(token, chat, f"⚠️ Upload failed: {e}\nTap ✅ Upload again to retry.")
                continue
            telegram.answer_press(token, press, "Uploaded!")
            note = "" if privacy == "public" else "\n(It's private until your Google API project is audited: set it to Public in YouTube Studio.)"
            telegram.send_message(token, chat, f"✅ Uploaded {date.today():%d %b}: https://youtube.com/shorts/{video_id}{note}")
    finally:
        telegram.confirm_updates(token, last)


if __name__ == "__main__":
    main()
