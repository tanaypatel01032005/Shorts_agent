"""Agent 8 - Approval and upload.

Shows you the finished video and its metadata, asks for permission, and only
uploads to YouTube if you type "y".
"""
import os
import sys
from datetime import date
from pathlib import Path

from .common import ROOT, append_history, log

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]

EXPIRED_HELP = """🔑 Your YouTube login has expired (Google ends it every 7 days while the app is in Testing).

Fix it in 2 minutes on your PC:
1. Open the folder D:\\shorts-agent and double-click "Renew YouTube login.bat".
2. A browser opens: pick your channel's Google account, then Advanced → Go to app → Continue.
3. A GitHub page opens and the new login is already copied: click in the Value box, press Ctrl+V, then click "Update secret".
4. Come back here and tap ✅ Upload again."""


def youtube_client(cfg: dict, interactive: bool = True):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    up = cfg["youtube_upload"]
    token_path = ROOT / up.get("token_file", "token.json")
    creds = Credentials.from_authorized_user_file(token_path, SCOPES) if token_path.exists() else None
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            from google.auth.exceptions import RefreshError
            try:
                creds.refresh(Request())
            except RefreshError:
                if not interactive:
                    raise RuntimeError(EXPIRED_HELP) from None
                flow = InstalledAppFlow.from_client_secrets_file(
                    ROOT / up.get("client_secret_file", "client_secret.json"), SCOPES)
                creds = flow.run_local_server(port=0)
        elif not interactive:
            raise RuntimeError(EXPIRED_HELP)
        else:
            flow = InstalledAppFlow.from_client_secrets_file(ROOT / up.get("client_secret_file", "client_secret.json"), SCOPES)
            creds = flow.run_local_server(port=0)
        token_path.write_text(creds.to_json(), encoding="utf-8")
    return build("youtube", "v3", credentials=creds)


def build_body(cfg: dict, script: dict, materials: list | None = None) -> dict:
    up = cfg["youtube_upload"]
    title = script["title"]
    credit = "\n\nStock footage from Pixabay." if any(m.get("kind") == "stock" for m in materials or []) else ""
    if len(title) + len(" #Shorts") <= 100:
        title += " #Shorts"
    return {
        "snippet": {
            "title": title,
            "description": script["description"] + credit + "\n\n#Shorts",
            "tags": script.get("tags", []),
            "categoryId": str(up.get("category_id", "27")),
        },
        "status": {
            "privacyStatus": up.get("privacy", "private"),
            "selfDeclaredMadeForKids": False,
            # real photos animated by AI look like real footage, so YouTube's disclosure applies to them
            "containsSyntheticMedia": bool(up.get("contains_synthetic_media", False))
            or any(m.get("kind") == "photo-motion" for m in materials or []),
        },
    }


def upload(cfg: dict, video_path: str, body: dict, interactive: bool = True) -> str:
    from googleapiclient.http import MediaFileUpload

    yt = youtube_client(cfg, interactive)
    request = yt.videos().insert(part="snippet,status", body=body,
                                 media_body=MediaFileUpload(video_path, chunksize=8 << 20, resumable=True))
    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            log("publish", f"uploaded {int(status.progress() * 100)}%")
    return response["id"]


def run(cfg: dict, state: dict, run_dir) -> dict:
    video = str(Path(run_dir) / Path(state["compile"]["video"]).name)
    body = build_body(cfg, state["script"], state.get("visuals", {}).get("materials"))
    print("\n" + "=" * 60)
    print(f"VIDEO:       {video}  ({state['compile']['duration']}s)")
    print(f"TITLE:       {body['snippet']['title']}")
    print(f"TAGS:        {', '.join(body['snippet']['tags'])}")
    print(f"PRIVACY:     {body['status']['privacyStatus']}")
    print(f"DESCRIPTION:\n{body['snippet']['description']}")
    print(f"\nSCRIPT:\n{state['script']['script']}")
    print("=" * 60)
    if sys.platform == "win32":
        os.startfile(video)  # opens in your default video player
    answer = input("\nUpload this video to YouTube? Type y to upload, anything else to skip: ").strip().lower()
    entry = {"topic": state["trend"]["topic"], "date": date.today().isoformat(), "run": Path(run_dir).name}
    if answer != "y":
        log("publish", "Skipped. Nothing was uploaded.")
        append_history({**entry, "status": "rejected"})
        return {"uploaded": False}
    video_id = upload(cfg, video, body)
    append_history({**entry, "status": "uploaded", "video_id": video_id})
    log("publish", f"Uploaded: https://youtube.com/shorts/{video_id} (privacy: {body['status']['privacyStatus']})")
    return {"uploaded": True, "video_id": video_id}
