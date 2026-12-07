"""Hourly check (in .github/workflows/approve.yml): if the latest Kaggle run failed, restart it.

Restarts up to MAX_ATTEMPTS attempts in total and tells you in Telegram. After the last failed
attempt it sends you the Colab backup link once (a marker file, kept with GitHub's cache, stops repeats).
"""
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agents.common import load_config  # noqa: E402
from cloud import launch, telegram  # noqa: E402
from cloud.kaggle_job import MAX_ATTEMPTS, colab_link  # noqa: E402

MARKERS = ROOT / ".watchdog"  # restored/saved by actions/cache in the workflow
RECENT_HOURS = 20             # only care about tonight's run, not old ones


def kernel_state(user: str) -> str:
    out = subprocess.run(["kaggle", "kernels", "status", f"{user}/shorts-daily"], capture_output=True, text=True)
    m = re.search(r'KernelWorkerStatus\.(\w+)', out.stdout + out.stderr)
    return m.group(1).upper() if m else "UNKNOWN"


def latest_status(user: str) -> dict | None:
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["kaggle", "kernels", "output", f"{user}/shorts-daily", "-p", tmp,
                        "--file-pattern", "status.json", "-o", "-q"], capture_output=True)
        found = next(Path(tmp).rglob("status.json"), None)
        return json.loads(found.read_text()) if found else None


def failed(state: str, status: dict) -> bool:
    if state in ("ERROR", "CANCEL_REQUESTED", "CANCEL_ACKNOWLEDGED"):
        return True  # the notebook itself died (status.json may still say "running")
    return state == "COMPLETE" and status.get("state") != "done"


def main():
    cfg = load_config()
    if not cfg.get("cloud", {}).get("auto_retry", False):
        print("Automatic retries are off (you start runs yourself); nothing to do.")
        return
    user, tg = cfg["cloud"]["kaggle_user"], cfg.get("telegram", {})
    state = kernel_state(user)
    if state in ("QUEUED", "RUNNING", "NEW_SCRIPT", "UNKNOWN"):
        print(f"Kaggle job is {state}; nothing to do.")
        return
    status = latest_status(user)
    if not status or time.time() - status.get("epoch", 0) > RECENT_HOURS * 3600:
        print("No recent run; nothing to do.")
        return
    if not failed(state, status):
        print("Latest run succeeded.")
        return
    attempt = status.get("attempt", 1)
    send = (lambda text: telegram.send_message(tg["bot_token"], tg["chat_id"], text)) if tg.get("bot_token") else print
    if attempt < MAX_ATTEMPTS:
        reason = status.get("error") or status.get("state")
        send(f"🔁 Kaggle run failed ({reason}). Restarting it now: attempt {attempt + 1} of {MAX_ATTEMPTS}.")
        launch.main(attempt + 1)
        return
    marker = MARKERS / f"final-{int(status.get('epoch', 0))}"
    if marker.exists():
        print("Final failure already reported.")
        return
    if state != "COMPLETE":  # a normal failure already sent this message itself; a crash didn't
        link = colab_link(cfg)
        send(f"⚠️ The Short failed {MAX_ATTEMPTS} times on Kaggle." +
             (f"\n\n🛟 Backup: open this on a computer, click Runtime → Run all and keep the tab open "
              f"(~2-3 h). The video will arrive here as usual.\n{link}" if link else ""))
    MARKERS.mkdir(exist_ok=True)
    marker.write_text("sent")


if __name__ == "__main__":
    main()
