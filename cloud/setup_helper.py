"""Setup on your PC.

    python cloud/setup_helper.py                 first time: Telegram + YouTube
    python cloud/setup_helper.py --youtube-only  weekly renewal (what "Renew YouTube login.bat" runs)

1. Connects your Telegram bot: finds your chat id, saves it in config.toml and sends a test message.
2. Signs in to YouTube (opens your browser), copies the new token to your clipboard and opens the
   GitHub page where you paste it as the YT_TOKEN secret.
"""
import argparse
import re
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agents import publish  # noqa: E402
from agents.common import load_config  # noqa: E402
from cloud import telegram  # noqa: E402


def find_chat_id(token: str, minutes: int = 5) -> int:
    print("\nOpen Telegram, find your bot and send it any message (for example: hi).")
    deadline = time.time() + minutes * 60
    while time.time() < deadline:
        for update in telegram.call(token, "getUpdates", timeout=10):
            if "message" in update:
                telegram.confirm_updates(token, update["update_id"])
                return update["message"]["chat"]["id"]
    raise SystemExit("No message received. Run this again and message your bot.")


def save_chat_id(chat_id: int):
    path = ROOT / "config.toml"
    text = path.read_text(encoding="utf-8")
    text = re.sub(r'(?m)^chat_id\s*=.*$', f'chat_id = "{chat_id}"', text, count=1)
    path.write_text(text, encoding="utf-8")


def copy_to_clipboard(text: str) -> bool:
    if sys.platform != "win32":
        return False
    try:
        subprocess.run("clip", input=text, text=True, check=True, shell=True)
        return True
    except Exception:
        return False


def secret_page(cfg: dict, name: str, first_time: bool = False) -> str:
    repo = cfg.get("cloud", {}).get("github_repo", "").strip().strip("/")
    if not repo:
        return ""
    base = f"https://github.com/{repo}/settings/secrets/actions"
    return f"{base}/new" if first_time else f"{base}/{name}"


def renew_youtube(cfg: dict, first_time: bool = False):
    print("\nSigning in to YouTube. A browser window opens: pick your channel's Google account,")
    print("then click Advanced -> Go to app -> Continue.")
    token_path = ROOT / cfg["youtube_upload"].get("token_file", "token.json")
    token_path.unlink(missing_ok=True)  # force a fresh sign-in
    publish.youtube_client(cfg, interactive=True)
    token_text = token_path.read_text(encoding="utf-8")
    copied = copy_to_clipboard(token_text)
    url = secret_page(cfg, "YT_TOKEN", first_time)
    print("\n" + "=" * 70)
    if copied:
        print("DONE: the new YouTube login is copied to your clipboard.")
    else:
        print("Copy EVERYTHING between the lines below:")
        print("=" * 70)
        print(token_text)
        print("=" * 70)
    if url and first_time:
        print("A GitHub page is opening: Name = YT_TOKEN, click in the Secret box, press Ctrl+V, click 'Add secret'.")
        webbrowser.open(url)
    elif url:
        print("A GitHub page is opening: click in the Value box, press Ctrl+V, then click 'Update secret'.")
        webbrowser.open(url)
    elif first_time:
        print("Save it as a GitHub secret named YT_TOKEN (repo -> Settings -> Secrets and variables -> Actions).")
    else:
        print("On GitHub open your repo -> Settings -> Secrets and variables -> Actions -> YT_TOKEN (pencil icon),")
        print("click in the Value box, press Ctrl+V and click 'Update secret'.")
        print("(Tip: put your repo name in config.toml under [cloud] github_repo and this page opens by itself.)")
    print("=" * 70)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--youtube-only", action="store_true", help="only renew the YouTube login")
    args = ap.parse_args()
    cfg = load_config()
    if not args.youtube_only:
        token = cfg.get("telegram", {}).get("bot_token")
        if not token:
            raise SystemExit("Put your bot token in config.toml under [telegram] bot_token first.")
        chat_id = find_chat_id(token)
        save_chat_id(chat_id)
        telegram.send_message(token, chat_id, "✅ Connected! Your daily Shorts will arrive here for approval.")
        print(f"Telegram connected (chat id {chat_id}, saved in config.toml). Check your phone for the test message.")
    renew_youtube(cfg, first_time=not args.youtube_only)
    if not args.youtube_only:
        print("Also paste your updated config.toml into the SHORTS_CONFIG secret (it now has your chat id).")


if __name__ == "__main__":
    main()
