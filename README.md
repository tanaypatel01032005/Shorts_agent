# Shorts Agent: fully automated daily YouTube Shorts

Every night GitHub Actions makes a Short by itself and sends it to your Telegram. Your only job is to tap
✅ Upload or ❌ Skip. Nine agents run one after another; each saves its work to `runs/<id>/<agent>.json`.

| # | Agent | What it does | Uses |
|---|-------|--------------|------|
| 0 | **market** | Studies what people watch now: this week's Shorts in your niches plus the Education / Science & Tech charts (India + US), ranked by **views per hour** (rising now) and **views per subscriber** (format works even for small channels). Once a week it writes a **playbook**: winning formats, hook patterns, ideal length, pacing, what to avoid | YouTube Data API, LLM |
| 1 | **trend** | Proposes 4 specific questions, scores each for demand, competition and how much solid source material exists, and picks the best | LLM, Wikipedia |
| 2 | **research** | Reads only relevant Wikipedia articles, extracts the cause-and-effect answer plus surprising facts, and collects freely licensed photos with credits | Wikipedia, Wikimedia Commons, LLM |
| 3 | **script** | A ~45 s explainer in this week's winning format and hook style, written for the ear. An editor pass rewrites list-like drafts. Each line gets an on-screen label and a visual: a real photo or a 3D scene | LLM |
| 4 | **sound** | Records each line with an **expressive open-source voice** (Chatterbox), with Edge as automatic fallback; fits 60 s | Chatterbox on Modal / Edge / ElevenLabs (optional) |
| 5 | **animate** | **Every line moves**: real photos are brought to life (image-to-video), other lines become 3D scenes, each as long as its line | Wan 2.2 TI2V-5B Turbo on a Modal GPU |
| 6 | **visuals** | Cuts each clip to its line, adds the label. Fallbacks: stock video (optional key), the photo with a slow zoom | FFmpeg, Pixabay (optional) |
| 7 | **compile** | Joins clips + voice, big **word-by-word captions that light up as each word is spoken**, music that ducks under the voice, the hook as big text for 3 s, phone loudness; then checks the file | FFmpeg, faster-whisper |
| 8 | **publish** | Telegram ✅ / ❌; uploads to YouTube only on ✅ | Telegram, YouTube Data API |

## How the daily run works

```
00:43 IST  GitHub Actions (free) runs the agents; the GPU parts (clips, voice) run on Modal (~45 min)
~01:45     the video arrives in your Telegram with buttons
morning    tap  ✅ Upload  or  ❌ Skip; the hourly GitHub check uploads it and replies with the link
```
Your PC can stay off.

## Monthly cost (hard limit ₹1,000)

| Part | Service | Cost |
|---|---|---|
| Schedule, voice fallback, captions, music, rendering | GitHub Actions | free |
| Topic, research, script | Gemini API free tier | free |
| AI clips + expressive voice (~50 GPU-min a day) | Modal ($30 free credits each month) | usually ₹0 |
| Upload, approvals | YouTube API, Telegram | free |

Two guards keep you under ₹1,000: the **spend limit you set in Modal's dashboard** ($10) and the pipeline's own
monthly record (`[modal] monthly_usd_limit`), which gives each day only its fair share of what's left and switches
to the free fallbacks when the money is gone.

## Switching to the fully automatic setup (once, ~20 minutes)
1. **Gemini key:** https://aistudio.google.com/apikey → Create API key. In `config.toml`, `[llm]`: `provider = "gemini"`, `api_key = "<the key>"`.
2. **Modal:** sign up at https://modal.com with GitHub. **Settings → Usage & Billing → set a spend limit of $10.**
   Then **Settings → API Tokens → New token**; keep the token id and secret for step 4.
3. **config.toml:** copy the new sections from `config.example.toml`: `[market]`, `[modal]`, the new `[sound]`
   lines (`engine = "chatterbox"`), `[render] engine = "ffmpeg"`, and in `[animate]` `budget_minutes = 45`.
   Optional: a free Pixabay key under `[visuals]` for stock video fallbacks.
4. **GitHub → your repo → Settings → Secrets and variables → Actions:** add `MODAL_TOKEN_ID` and
   `MODAL_TOKEN_SECRET`, and update `SHORTS_CONFIG` with the new config.toml text.
5. **Stop the weekly YouTube re-login:** Google Cloud Console → **Google Auth Platform → Audience → Publish app**
   (status "In production"). Your own channel can keep using the unverified app; renew the login once more afterwards.
6. Test: GitHub → **Actions → daily-short → Run workflow**. The video should arrive in Telegram in about an hour.

The Kaggle way below still works as a backup (`Make today's Short.bat`).

---

## One-time setup (about 1 hour, all on drive D:)

### 1. Free accounts and keys
1. **Kaggle**: sign up at https://www.kaggle.com and **verify your phone number** (Settings → Phone verification); GPU and internet access need it. Then **Settings → API → Create New Token** downloads `kaggle.json`.
2. **Google Cloud** (trends + upload): at https://console.cloud.google.com
   - Create a project → **APIs & Services → Library** → enable **YouTube Data API v3**.
   - **Credentials → Create credentials → API key**. This is your `youtube_api_key`.
   - **OAuth consent screen**: External, with an app name and your email. Then set **Publishing status → In production** ("Publish app"). Otherwise Google ends the YouTube login every 7 days and uploads would stop. You'll see an "unverified app" warning when you sign in; that's fine for your own app.
   - **Credentials → Create credentials → OAuth client ID → Desktop app**. Download the JSON and rename it to `client_secret.json`.
3. **Telegram bot**: in Telegram, open **@BotFather**, send `/newbot`, choose a name and username, and copy the **token** it gives you.
4. **GitHub**: an account at https://github.com

### 2. Install on D: (Windows)
1. **Python**: download the **Windows installer (64-bit)** for Python 3.13 from python.org (the file ends in `-amd64.exe`, not the "embeddable" zip). Tick **Add python.exe to PATH**, choose **Customize installation → Next**, set the location to `D:\Programs\Python313`, and install.
2. **FFmpeg**: download `ffmpeg-release-essentials.zip` from https://www.gyan.dev/ffmpeg/builds/, extract it, and rename the folder so you have `D:\Programs\ffmpeg\bin\ffmpeg.exe`.
3. In PowerShell:
```powershell
$p = [Environment]::GetEnvironmentVariable("Path", "User")
[Environment]::SetEnvironmentVariable("Path", "$p;D:\Programs\ffmpeg\bin", "User")
[Environment]::SetEnvironmentVariable("PIP_CACHE_DIR", "D:\Programs\pip-cache", "User")
[Environment]::SetEnvironmentVariable("KAGGLE_CONFIG_DIR", "D:\shorts-agent\.kaggle", "User")
```
4. Close PowerShell, unzip this project to `D:\shorts-agent`, move `client_secret.json` into it, and in a new PowerShell:
```powershell
cd D:\shorts-agent
D:\Programs\Python313\python.exe -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
mkdir .kaggle
move "$HOME\Downloads\kaggle.json" .kaggle\kaggle.json
copy config.example.toml config.toml
notepad config.toml
```
5. In `config.toml` fill in `youtube_api_key`, `kaggle_user`, your niche `queries`, and the Telegram `bot_token`. Save.

### 3. Connect Telegram and YouTube (once)
```powershell
python cloud/setup_helper.py
```
- It asks you to send any message to your bot, then saves your chat id and sends you a test message.
- It then opens your browser to sign in to YouTube (pick your channel's account → **Advanced → Go to app**), and prints a block of text. **Copy that text**; it's your `YT_TOKEN`.

### 4. GitHub: private repo and secrets
1. Create a **private** repository and upload the project files **except** `config.toml`, `client_secret.json`, `token.json`, `.kaggle` and `.venv` (they hold your keys). Include the `.github` folder.
2. **Settings → Secrets and variables → Actions → New repository secret**, add these five:
   - `KAGGLE_USERNAME` and `KAGGLE_KEY`: the two values in `.kaggle\kaggle.json`
   - `SHORTS_CONFIG`: the full text of your `config.toml` (after step 3, so it includes the chat id)
   - `YT_CLIENT_SECRET`: the full text of `client_secret.json`
   - `YT_TOKEN`: the text printed in step 3
3. Test it: **Actions → daily-short → Run workflow**. About 2–3 hours later the video arrives in Telegram. Tap a button, then either wait for the hourly check or run **Actions → approve-short → Run workflow** to handle it right away.

That's it. From now on, your only job is to tap ✅ or ❌ in Telegram.

### Uploads go live by themselves only after a free Google audit
Google forces every upload from a new API project to **private** until the project passes the free **YouTube API Services audit**. Until then, the bot's reply reminds you to set the video to Public in YouTube Studio. To remove that step for good: submit the "YouTube API Services – Audit and Quota Extension" form from the YouTube Data API page in Google Cloud. Once approved, set `privacy = "public"` in `config.toml` (and in the `SHORTS_CONFIG` secret).

### Backups if a night fails
1. **Automatic retry (nothing to do):** the hourly check notices a failed Kaggle run and restarts it, up to 3 attempts in total. The bot tells you each time.
2. **Colab backup (one click, needs a computer):** if all 3 attempts fail, the bot sends a link to `cloud/colab_backup.ipynb`. Open it, click **Runtime → Run all** and keep the tab open (~2–3 h). It uses Colab's free T4 with lighter settings (a smaller LLM and a memory-saving video mode), and the video arrives in Telegram with the usual buttons. First time only: set the runtime to **T4 GPU** and add 4 secrets in Colab's 🔑 panel; the notebook's first cell explains how.

Colab can't be the automatic backup: its free tier has no way to start notebooks unattended, and scripting it is against Colab's rules.

**Weekly YouTube login renewal (only while your Google app is in "Testing"):** Google ends the login every 7 days. The bot then sends step-by-step instructions: double-click **`Renew YouTube login.bat`** in `D:\shorts-agent`, sign in, then press Ctrl+V on the GitHub page that opens and click **Update secret**. Publishing the app on the Google Auth Platform → Audience page ends this chore.

If something fails, the bot tells you in Telegram: a failed night says so with a link to the Kaggle log, and a failed upload keeps the ✅ button so you can tap again. (`python approve.py` on your PC still works as a manual backup.)

---

## Script length
`script.target_words = 75` gives ~30 s Shorts, which tend to be watched to the end and replayed. For longer ~50 s Shorts, set it to about 125. Then also raise `max_clips`, or more segments will fall back to stock footage.

## Optional: Google Veo for the hook (paid)
Veo makes very high-quality clips, but the Gemini API has **no free tier for Veo**: you need billing on your Google AI Studio project. The cheapest version, Veo 3.1 Lite, is about $0.05 per second at 720p. To use it for the opening only:
```toml
[veo]
enabled = true
api_key = "your Gemini API key"   # https://aistudio.google.com/apikey
clips = 1                         # just the hook
max_dollars_per_video = 0.30      # hard cap, about $9/month for one Short a day
```
If Veo fails or hits the cap, free Wan visuals cover those segments automatically.

## Changing quality vs. speed (`[animate]` in config.toml)
| Setting | Effect |
|---|---|
| `budget_minutes` | GPU minutes per day for 3D clips. Keep the daily total under ~4 h so you stay within Kaggle's 30 h/week |
| `model` | Default is the 4-step **Turbo** version (fast; its model card declares no license). For the Apache-2.0 base model, set `model = "Wan-AI/Wan2.2-TI2V-5B-Diffusers"`, `steps = 30`, `guidance = 5.0`, `flow_shift = 0`. It's ~15x slower, so most lines will become stills |
| `steps` | 4 for Turbo (what it was trained for) |
| `max_clips` | How many segments get 3D clips (the first segments go first, so the hook is always 3D) |
| `style` | The look, e.g. `"3D animated render, Pixar-style..."` or `"cinematic 3D render, photoreal, volumetric light"` |
| `width`/`height` | 480×832 is the safe default on a free T4. Try 576×1024 or 704×1280 (Turbo's native size, sharper) once a run has worked; if the job runs out of GPU memory, go back down |
| `caption_mode` (in `[render]`) | `word_by_word` (default) or `sentence` |
| `stills = false` | Skip the stills pass (only if you have a stock key as a fallback) |

When you edit `config.toml`, update the `SHORTS_CONFIG` secret on GitHub too.

## Running everything on your own PC instead
You need an NVIDIA GPU with ~12 GB+ for the 3D agent; otherwise set `animate.enabled = false`.
1. Install [Ollama](https://ollama.com) and pull a model that fits your GPU (see the comments in `config.example.toml`).
2. Install MoneyPrinterTurbo: `git clone https://github.com/harry0703/MoneyPrinterTurbo.git`, then inside it run `uv sync --frozen` and `uv run python main.py`, and leave it running.
3. For the 3D agent: `pip install torch --index-url https://download.pytorch.org/whl/cu124` then `pip install "diffusers>=0.43" transformers accelerate ftfy sentencepiece imageio imageio-ffmpeg`.
4. In `config.toml`, set `render.hook_font_file` to MoneyPrinterTurbo's `resource/fonts/BeVietnamPro-Bold.ttf` (for the on-screen hook).
5. `python run.py` (or `python run.py --topic "Why octopuses have three hearts"`).

If a run stops, fix the problem and continue with `python run.py --resume runs\<id>`. To rewrite a script by hand, edit `runs\<id>\script.json`, delete the JSON files of the later agents and `final.mp4`, then resume.

---

## Things to know
- **Uploads start private.** Google forces uploads from an unaudited API project to private. Check the video in YouTube Studio and set it to Public or Scheduled, or apply for Google's API audit to upload public directly.
- **Monetization:** YouTube won't pay for mass-produced, template-style videos and can demonetize the whole channel for them. Your morning review is where you keep quality up: reject weak videos, and edit scripts that just repeat what's trending.
- **AI disclosure:** stylized 3D animation usually doesn't need YouTube's altered/synthetic label. If you switch `style` to something photoreal that could be mistaken for real footage, set `contains_synthetic_media = true`.
- **Instagram (optional):** only with an Instagram Business/Creator account linked to a Facebook Page and a Meta developer app. Meta allows 30 unique hashtags per 7 days.
- **Licenses:** Wan 2.2 is Apache 2.0, so you own the clips and stills. If you enable the optional stock backup, the description credits Pixabay automatically when stock is used. MoneyPrinterTurbo's bundled music: check you're comfortable with it, or set `sound.bgm_file` to a track you have rights to.
- The Kaggle job uses the MoneyPrinterTurbo version this project was tested with (pinned in `cloud/kaggle_job.py`).

## Tests
```powershell
pip install pytest
python -m pytest tests/test_agents.py tests/test_cloud.py
```
The animate tests build a tiny random Wan model on the fly and are skipped if `diffusers` isn't installed.
