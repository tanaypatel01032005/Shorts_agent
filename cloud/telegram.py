"""Minimal Telegram Bot API client: send the daily video with Upload/Skip buttons and read the answer."""
import json
import subprocess
from pathlib import Path

import requests

API = "https://api.telegram.org/bot{token}/{method}"


def call(token: str, method: str, files=None, **params) -> dict:
    data = {k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in params.items()}
    r = requests.post(API.format(token=token, method=method), data=data, files=files, timeout=120)
    try:
        body = r.json()
    except ValueError:
        raise RuntimeError(f"Telegram {method} failed: HTTP {r.status_code}") from None
    if not body.get("ok"):
        raise RuntimeError(f"Telegram {method} failed: {body.get('description', r.text)}")
    return body["result"]


def send_message(token: str, chat_id, text: str, **extra) -> dict:
    return call(token, "sendMessage", chat_id=chat_id, text=text, **extra)


def preview(video: Path) -> Path:
    """The video itself, so you judge exactly what would be uploaded; only a file over Telegram's 50 MB bot
    limit is re-encoded (still 1080p, clear audio)."""
    if video.stat().st_size <= 45 * 1024 * 1024:
        return video
    out = video.with_name("preview.mp4")
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(video), "-c:v", "libx264", "-preset", "medium",
                    "-crf", "26", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out)], check=True)
    return out


def send_for_approval(token: str, chat_id, video: Path, run_id: str, caption: str, buttons: bool = True) -> dict:
    """buttons=False: a preview only (you approve elsewhere, e.g. by replying in the day's Claude run)."""
    keyboard = {"inline_keyboard": [[{"text": "✅ Post", "callback_data": f"approve:{run_id}"},
                                     {"text": "❌ Skip", "callback_data": f"deny:{run_id}"}]]}
    extra = {"reply_markup": keyboard} if buttons else {}
    small = preview(video)
    try:
        with open(small, "rb") as f:
            return call(token, "sendVideo", files={"video": ("short.mp4", f, "video/mp4")}, chat_id=chat_id,
                        caption=caption[:1024], supports_streaming=True, **extra)
    finally:
        if small != video:  # never delete the real video
            small.unlink(missing_ok=True)


def caption_for(state: dict) -> str:
    script = state["script"]
    return (f"🎬 {script['title']}\n\nTopic: {state['trend']['topic']}\n\n{script['script']}")


def get_button_presses(token: str, chat_id, wait: int = 0) -> tuple[list[dict], int | None]:
    """Unanswered button presses from YOUR chat only, plus the update id to confirm them with.
    wait: seconds to hold the request open for a new tap (long polling)."""
    updates = call(token, "getUpdates", allowed_updates=["callback_query"], timeout=wait)
    presses = [u["callback_query"] for u in updates
               if "callback_query" in u and str(u["callback_query"]["message"]["chat"]["id"]) == str(chat_id)]
    last = updates[-1]["update_id"] if updates else None
    return presses, last


def confirm_updates(token: str, last_update_id: int):
    """Tell Telegram these updates are handled so they aren't returned again."""
    call(token, "getUpdates", offset=last_update_id + 1, timeout=0)


def answer_press(token: str, press: dict, toast: str):
    call(token, "answerCallbackQuery", callback_query_id=press["id"], text=toast)
    msg = press["message"]
    call(token, "editMessageReplyMarkup", chat_id=msg["chat"]["id"], message_id=msg["message_id"],
         reply_markup={"inline_keyboard": []})  # remove the buttons so it can't be pressed twice
