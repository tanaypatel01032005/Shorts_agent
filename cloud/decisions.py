"""Record Tanay's ✅ Post / ❌ Skip taps as data/decisions/<seed>.json, for Claude's hourly publish task.

Only taps from the chat_id in config.toml count. Run every 10 minutes by .github/workflows/approve.yml,
which commits the files. Nothing is published here: Claude publishes the vidIQ draft on an approve.
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agents.common import load_config  # noqa: E402
from cloud import telegram  # noqa: E402

DECISIONS = ROOT / "data" / "decisions"


def main():
    tg = load_config()["telegram"]
    token, chat = tg["bot_token"], tg["chat_id"]
    presses, last = telegram.get_button_presses(token, chat)
    if last is None:
        print("No new taps.")
        return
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


if __name__ == "__main__":
    main()
