"""The daily video job. Runs in GitHub Actions every night (.github/workflows/daily.yml; the GPU work
goes to Modal), or on a Kaggle GPU notebook (cloud/launch.py), or in Google Colab (cloud/colab_backup.ipynb).

It installs only what the configuration needs (a local LLM, the video model, the old renderer),
runs every agent up to and including compile, and sends the video to your Telegram with
Upload/Skip buttons. It never uploads to YouTube itself.
"""
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
from pathlib import Path

MPT_REPO = "https://github.com/harry0703/MoneyPrinterTurbo.git"
MPT_COMMIT = "0be66770674d811ae742798444a69544a29512fb"  # version this pipeline was tested with
MAX_ATTEMPTS = 3  # the hourly watchdog restarts a failed Kaggle run until this many attempts
PLATFORM = os.environ.get("SHORTS_PLATFORM", "kaggle")  # "kaggle", "colab" or "actions"
DATA_DATASET = "shorts-data"  # topic history, this month's GPU spending and the playbook, kept between days
DATA_FILES = ("history.json", "spend.json", "playbook.json")
WORK = Path(os.environ.get("SHORTS_WORK", "/kaggle/working"))  # what is kept as the notebook's output
TMP = Path(os.environ.get("SHORTS_TMP", "/tmp/shorts"))
APP = TMP / "app"
RUNS_DATASET = "shorts-runs"  # every finished video is also saved here, so approval always finds it


def sh(cmd: str, cwd=None):
    print(f"$ {cmd}", flush=True)
    subprocess.run(cmd, shell=True, check=True, cwd=cwd)


def wait_for(url: str, seconds: int = 600):
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            urllib.request.urlopen(url, timeout=5)
            return
        except Exception:
            time.sleep(3)
    raise TimeoutError(f"{url} did not come up")


def background(cmd: list[str], log_name: str, cwd=None, env=None):
    log = open(WORK / log_name, "w")
    return subprocess.Popen(cmd, cwd=cwd, env={**os.environ, **(env or {})}, stdout=log, stderr=subprocess.STDOUT)


def is_up(url: str) -> bool:
    try:
        urllib.request.urlopen(url, timeout=3)
        return True
    except Exception:
        return False


def setup(cfg: dict):
    """Safe to run twice in the same session: each step is skipped if it is already done."""
    use_ollama = cfg["llm"].get("provider", "ollama") == "ollama"
    use_mpt = cfg.get("render", {}).get("engine", "ffmpeg") == "mpt"
    local_gpu_work = not cfg.get("modal", {}).get("enabled") or PLATFORM in ("kaggle", "colab")
    missing = [tool for tool in ("ffmpeg", "fc-scan") + (("zstd",) if use_ollama else ()) if not shutil.which(tool)]
    if missing:  # Ollama's installer needs zstd; fc-scan reads the caption font's name
        sudo = "sudo " if os.geteuid() != 0 and shutil.which("sudo") else ""
        packages = " ".join({"fc-scan": "fontconfig"}.get(t, t) for t in missing)
        sh(f"{sudo}apt-get -qq update && {sudo}apt-get -qq install -y {packages}")

    if use_ollama:  # local LLM (the Gemini API needs nothing installed)
        if not shutil.which("ollama"):
            sh("curl -fsSL https://ollama.com/install.sh | sh")
        if not is_up("http://127.0.0.1:11434"):
            background(["ollama", "serve"], "ollama.log", env={"OLLAMA_MODELS": str(TMP / "ollama")})
        wait_for("http://127.0.0.1:11434")
        sh(f"ollama pull {cfg['llm']['model']}")

    # Python packages for the agents (+ the video model when the GPU is on this machine)
    video = " 'diffusers>=0.43' transformers accelerate ftfy sentencepiece imageio imageio-ffmpeg" if local_gpu_work else ""
    sh(f"pip install -q -r {APP / 'requirements.txt'}{video}")

    # MoneyPrinterTurbo: its fonts and royalty-free music are used either way; its server only by the old renderer
    mpt = TMP / "mpt"
    if not (mpt / ".git").exists():
        shutil.rmtree(mpt, ignore_errors=True)
        sh(f"git clone -q {MPT_REPO} {mpt}")
    sh(f"git -C {mpt} checkout -q {MPT_COMMIT}")
    if use_mpt:
        sh("pip install -q uv && uv sync --frozen", cwd=mpt)
        config = (mpt / "config.example.toml").read_text().replace('listen_host = "0.0.0.0"', 'listen_host = "127.0.0.1"')
        (mpt / "config.toml").write_text(config)
        if not is_up("http://127.0.0.1:8080/docs"):
            background(["uv", "run", "python", "main.py"], "mpt.log", cwd=mpt)
        wait_for("http://127.0.0.1:8080/docs")


def restore_data(cfg: dict):
    """GitHub Actions starts empty every day: bring back the topic history, this month's GPU spending
    and the weekly playbook from the private shorts-runs dataset."""
    user = cfg.get("cloud", {}).get("kaggle_user")
    if not user:
        return
    data = APP / "data"
    data.mkdir(exist_ok=True)
    for dataset in (RUNS_DATASET, DATA_DATASET):  # the second one is newer and wins
        for name in DATA_FILES:
            subprocess.run(["kaggle", "datasets", "download", f"{user}/{dataset}", "-f", name, "-p", str(data),
                            "--unzip", "-q", "-o"], check=False, capture_output=True)
    print("Restored:", [f.name for f in data.glob("*.json")], flush=True)


def save_data(cfg: dict):
    """Save the data files after every run, failed ones too (GPU time may have been spent)."""
    user = cfg["cloud"]["kaggle_user"]
    folder = TMP / "data_share"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    for name in DATA_FILES:
        if (APP / "data" / name).exists():
            shutil.copy(APP / "data" / name, folder / name)
    (folder / "dataset-metadata.json").write_text(json.dumps(
        {"title": DATA_DATASET, "id": f"{user}/{DATA_DATASET}", "licenses": [{"name": "other"}]}))
    if subprocess.run(["kaggle", "datasets", "version", "-p", str(folder), "-m", "daily data"]).returncode != 0:
        sh(f"kaggle datasets create -p {folder}")


def error_lines(output: str, keep: int = 12) -> list[str]:
    """The agent progress lines and the error, for the Telegram failure message."""
    lines = [l for l in output.splitlines() if l.strip()]
    failed = next((i for i, l in enumerate(lines) if "FAILED" in l), len(lines) - 1)
    return [l[:300] for l in lines[max(0, failed - keep + 2):failed + 2]]


def colab_link(cfg: dict) -> str:
    repo = cfg.get("cloud", {}).get("github_repo", "").strip().strip("/")
    return f"https://colab.research.google.com/github/{repo}/blob/main/cloud/colab_backup.ipynb" if repo else ""


def failure_text(cfg: dict, status: dict) -> str:
    user = cfg.get("cloud", {}).get("kaggle_user", "")
    reason = status.get("error") or f"pipeline exit code {status.get('pipeline_exit_code')}"
    if status.get("last_lines"):
        reason += "\n\nLast lines:\n" + "\n".join(status["last_lines"])
    attempt = status.get("attempt", 1)
    if PLATFORM == "actions":
        repo = cfg.get("cloud", {}).get("github_repo", "")
        return (f"⚠️ Tonight's Short failed: {reason}\n\nForward this message to Claude to get it fixed. To try "
                f"again now: https://github.com/{repo}/actions/workflows/daily.yml → Run workflow.")
    if not cfg.get("cloud", {}).get("auto_retry", False):
        return (f"⚠️ The Short failed: {reason}\n\n"
                "Forward this message to Claude to get it fixed, then double-click \"Make today's Short.bat\" "
                "and press Run in Kaggle again.")
    if PLATFORM == "kaggle" and attempt < MAX_ATTEMPTS:
        return (f"⚠️ Tonight's Short failed (attempt {attempt} of {MAX_ATTEMPTS}): {reason}\n"
                "🔁 It will be restarted automatically within the hour.")
    text = f"⚠️ The Short failed ({PLATFORM}, attempt {attempt}): {reason}\nLog: https://www.kaggle.com/code/{user}/shorts-daily"
    link = colab_link(cfg)
    if link and PLATFORM == "kaggle":
        text += ("\n\n🛟 Backup: open this on a computer, then click Runtime → Run all and keep the tab open "
                 f"(~2-3 h). The video will arrive here as usual.\n{link}")
    return text


def notify(cfg: dict, status: dict):
    """Send tonight's video to your Telegram with Upload/Skip buttons (or say that the job failed)."""
    tg = cfg.get("telegram", {})
    if not (tg.get("bot_token") and tg.get("chat_id")):
        return
    sys.path.insert(0, str(APP))
    from cloud import telegram

    done = [r for r in sorted((WORK / "runs").glob("*")) if (r / "compile.json").exists() and (r / "final.mp4").exists()]
    try:
        if done:
            run = done[-1]
            state = {n: json.loads((run / f"{n}.json").read_text()) for n in ("trend", "script")}
            seeded = bool(os.environ.get("SHORTS_SEED"))  # Claude's daily task: approve by replying there
            caption = telegram.caption_for(state)
            if seeded:
                caption = ("👀 Preview. Claude is checking it now; to publish, reply \"post\" (or \"skip\") "
                           "in today's Claude run.\n\n" + caption)
            telegram.send_for_approval(tg["bot_token"], tg["chat_id"], run / "final.mp4", run.name, caption,
                                       buttons=not seeded)
        else:
            telegram.send_message(tg["bot_token"], tg["chat_id"], failure_text(cfg, status))
    except Exception as e:
        status["telegram_error"] = repr(e)


def kaggle_login():
    """On Kaggle the API key comes inside the private bundle (Colab writes it itself)."""
    key = APP / "kaggle.json"
    target = Path.home() / ".kaggle" / "kaggle.json"
    if key.exists() and not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(key, target)
        target.chmod(0o600)
    return target.exists()


def share_run(cfg: dict, run: Path):
    """Save the finished run in a private Kaggle dataset, so the hourly approval can upload it even if
    this was an interactive session (whose files Kaggle doesn't keep) or a Colab run."""
    user = cfg["cloud"]["kaggle_user"]
    folder = TMP / "share"
    shutil.rmtree(folder, ignore_errors=True)
    shutil.copytree(run, folder / run.name)
    for name in DATA_FILES:  # editor sessions and GitHub Actions keep no files, so these live here too
        if (APP / "data" / name).exists():
            shutil.copy(APP / "data" / name, folder / name)
    (folder / "dataset-metadata.json").write_text(json.dumps(
        {"title": RUNS_DATASET, "id": f"{user}/{RUNS_DATASET}", "licenses": [{"name": "other"}]}))
    version = subprocess.run(["kaggle", "datasets", "version", "-p", str(folder), "-m", run.name, "-r", "tar"])
    if version.returncode != 0:
        sh(f"kaggle datasets create -p {folder} -r tar")


def load_app():
    """Put the code + config.toml in APP: from SHORTS_APP_DIR (Colab) or the Kaggle input dataset."""
    source = os.environ.get("SHORTS_APP_DIR")
    if source:
        shutil.copytree(source, APP, dirs_exist_ok=True)
        return
    archive = next(Path("/kaggle/input").rglob("bundle.tar.gz"), None)
    if archive:
        with tarfile.open(archive) as tar:
            tar.extractall(APP, filter="data")
    else:  # Kaggle unpacked it already
        shutil.copytree(next(p.parent for p in Path("/kaggle/input").rglob("run.py")), APP, dirs_exist_ok=True)


def main():
    WORK.mkdir(parents=True, exist_ok=True)
    load_app()
    sys.path.insert(0, str(APP))
    from agents.common import load_config  # applies SHORTS_OVERRIDES (lighter settings on Colab)

    cfg = load_config(APP / "config.toml")
    if cfg.get("cloud", {}).get("hf_token"):  # optional, for faster Hugging Face model downloads
        os.environ["HF_TOKEN"] = cfg["cloud"]["hf_token"]
    attempt_file = APP / "data" / "attempt.json"
    attempt = json.loads(attempt_file.read_text()).get("attempt", 1) if attempt_file.exists() else 1
    status = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "epoch": time.time(), "attempt": attempt,
              "platform": PLATFORM, "state": "running"}
    (WORK / "status.json").write_text(json.dumps(status, indent=2))  # if the notebook dies, the watchdog sees this
    try:
        setup(cfg)
        if PLATFORM == "actions" and kaggle_login():
            restore_data(cfg)
        env = {**os.environ, "SHORTS_HOOK_FONT": str(TMP / "mpt" / "resource" / "fonts" / "BeVietnamPro-Bold.ttf"),
               "SHORTS_MUSIC_DIR": str(TMP / "mpt" / "resource" / "songs")}
        args = ["--runs-dir", str(WORK / "runs")]
        seed = APP / "seed" / os.environ.get("SHORTS_SEED", "") if os.environ.get("SHORTS_SEED") else None
        if seed and seed.is_dir():  # a ready-made topic/research/script: those agents are skipped
            run_dir = WORK / "runs" / time.strftime("%Y%m%d-%H%M%S")
            shutil.copytree(seed, run_dir)
            args = ["--resume", str(run_dir)]
        result = subprocess.run([sys.executable, "run.py", "--until", "compile", *args],
                                cwd=APP, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        print(result.stdout, flush=True)
        (WORK / "pipeline.log").write_text(result.stdout)
        status["pipeline_exit_code"] = result.returncode
        if result.returncode:
            status["last_lines"] = error_lines(result.stdout)
    except Exception as e:
        status["error"] = repr(e)
    status["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")

    # Keep the output small: drop intermediate clips, keep final.mp4 and the agents' JSON.
    done = None
    for run in sorted((WORK / "runs").glob("*")):
        for sub in ("clips", "ai_clips", "audio"):
            shutil.rmtree(run / sub, ignore_errors=True)
        if (run / "compile.json").exists():
            done = run
        trend_file = run / "trend.json"
        if trend_file.exists():  # remember the topic so tomorrow's run picks a different one
            history_file = APP / "data" / "history.json"
            history = json.loads(history_file.read_text()) if history_file.exists() else []
            history.append({"topic": json.loads(trend_file.read_text())["topic"], "date": time.strftime("%Y-%m-%d"),
                            "run": run.name, "status": "rendered" if (run / "compile.json").exists() else "failed"})
            history_file.parent.mkdir(exist_ok=True)
            history_file.write_text(json.dumps(history, indent=2))
            shutil.copy(history_file, WORK / "history.json")
    status["state"] = "done" if done else "failed"
    if done and kaggle_login():
        try:
            share_run(cfg, done)
        except Exception as e:
            status["share_error"] = repr(e)
    if PLATFORM == "actions" and kaggle_login():
        try:
            save_data(cfg)
        except Exception as e:
            status["data_error"] = repr(e)
    notify(cfg, status)
    (WORK / "status.json").write_text(json.dumps(status, indent=2))
    print(json.dumps(status, indent=2))


if __name__ == "__main__":
    main()
