"""Send Tanay a Telegram message from GitHub Actions (the bot token lives only in the SHORTS_CONFIG secret).

  python cloud/notify.py video <seed> <video.mp4> <caption>   the checked video with ✅ Post / ❌ Skip buttons
  python cloud/notify.py text <message>                        a plain message (e.g. the published links)
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agents.common import load_config  # noqa: E402
from cloud import telegram  # noqa: E402


def main():
    tg = load_config()["telegram"]
    if sys.argv[1] == "video":
        seed, video, caption = sys.argv[2], Path(sys.argv[3]), sys.argv[4]
        telegram.send_for_approval(tg["bot_token"], tg["chat_id"], video, seed, caption)
    else:
        telegram.send_message(tg["bot_token"], tg["chat_id"], sys.argv[2])


if __name__ == "__main__":
    main()
