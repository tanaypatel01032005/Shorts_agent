"""Record Tanay's ✅ Post / ❌ Skip taps as data/decisions/<seed>.json, for Claude's hourly publish task.

Only taps from the chat_id in config.toml count. Run every 10 minutes by .github/workflows/approve.yml,
which commits the files. With a number of minutes (the morning watch), it waits for taps that long and pushes
each decision the moment it arrives, so Claude can publish within a minute or two.
Nothing is published here: Claude publishes the vidIQ draft on an approve.
"""
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agents.common import load_config  # noqa: E402
from cloud import telegram  # noqa: E402

DECISIONS = ROOT / "data" / "decisions"


def push() -> bool:
    """Commit and push the decision files at once (fetch + rebase, 5 tries), saying why if it fails."""
    def run(*a):
        r = subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True)
        if r.returncode:
            print(f"git {a[0]} failed: {(r.stderr or r.stdout).strip()[:300]}")
        return r.returncode == 0

    run("add", "-f", "data/decisions")
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=ROOT).returncode:
        run("-c", "user.name=shorts-bot", "-c", "user.email=shorts-bot@users.noreply.github.com",
            "commit", "-q", "-m", "Telegram decision")
    for attempt in range(5):
        if run("fetch", "-q", "origin", "main") and run("rebase", "-q", "origin/main") and \
                run("push", "-q", "origin", "HEAD:main"):
            print("Decision pushed.")
            return True
        run("rebase", "--abort")
        time.sleep(5 * (attempt + 1))
    return False


def watch(minutes: float):
    """Long-poll Telegram until the deadline; push each decision as soon as it is recorded."""
    end = time.time() + minutes * 60
    while time.time() < end:
        try:
            if main(wait=min(50, max(1, int(end - time.time())))):
                push()
        except Exception as e:  # a dropped connection must not end the morning watch
            print(f"Telegram check failed ({e!r}); retrying in 10 s.")
            time.sleep(10)


def main(wait: int = 0) -> bool:
    tg = load_config()["telegram"]
    token, chat = tg["bot_token"], tg["chat_id"]
    presses, last = telegram.get_button_presses(token, chat, wait)
    if last is None:
        print("No new taps.")
        return False
    try:
        latest = {}  # the last tap per video wins
        for press in presses:
            action, _, seed = press.get("data", "").partition(":")
            if action in ("approve", "deny") and seed and "/" not in seed and not seed.startswith("."):
                latest[seed] = (action, press)
        DECISIONS.mkdir(parents=True, exist_ok=True)
        for seed, (action, press) in latest.items():
            (DECISIONS / f"{seed}.json").write_text(json.dumps(
                {"seed": seed, "action": action, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}))
            if action == "approve":
                telegram.answer_press(token, press, "Approved")
                telegram.send_message(token, chat, "✅ Approved. Claude will post it to YouTube and Instagram "
                                                   "within the hour and send you the links here.")
            else:
                telegram.answer_press(token, press, "Skipped")
                telegram.send_message(token, chat, "❌ Skipped. Nothing will be posted.")
    finally:
        telegram.confirm_updates(token, last)
    return bool(latest)


if __name__ == "__main__":
    if len(sys.argv) > 1 and float(sys.argv[1]) > 0:
        watch(float(sys.argv[1]))
    else:
        main()
