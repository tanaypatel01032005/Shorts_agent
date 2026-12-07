"""Daily job that runs on a free Kaggle GPU notebook (2x T4), started by cloud/launch.py.

It sets up Ollama, MoneyPrinterTurbo and the video model, runs every agent up to
and including compile, and leaves the finished run in the notebook output for
approve.py to download. It never uploads anything.
"""
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
import tomllib
import urllib.request
from pathlib import Path

MPT_REPO = "https://github.com/harry0703/MoneyPrinterTurbo.git"
MPT_COMMIT = "0be66770674d811ae742798444a69544a29512fb"  # version this pipeline was tested with
WORK = Path("/kaggle/working")
TMP = Path("/tmp/shorts")
APP = TMP / "app"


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


def setup(cfg: dict):
    missing = [tool for tool in ("ffmpeg", "zstd") if not shutil.which(tool)]  # Ollama's installer needs zstd
    if missing:
        sh(f"apt-get -qq update && apt-get -qq install -y {' '.join(missing)}")

    # Local LLM
    sh("curl -fsSL https://ollama.com/install.sh | sh")
    background(["ollama", "serve"], "ollama.log", env={"OLLAMA_MODELS": str(TMP / "ollama")})
    wait_for("http://127.0.0.1:11434")
    sh(f"ollama pull {cfg['llm']['model']}")

    # Python packages for the agents and the video model
    sh(f"pip install -q -r {APP / 'requirements.txt'} 'diffusers>=0.43' transformers accelerate ftfy sentencepiece imageio imageio-ffmpeg")

    # MoneyPrinterTurbo render server
    mpt = TMP / "mpt"
    sh(f"git clone -q {MPT_REPO} {mpt} && git -C {mpt} checkout -q {MPT_COMMIT}")
    sh("pip install -q uv && uv sync --frozen", cwd=mpt)
    config = (mpt / "config.example.toml").read_text().replace('listen_host = "0.0.0.0"', 'listen_host = "127.0.0.1"')
    (mpt / "config.toml").write_text(config)
    background(["uv", "run", "python", "main.py"], "mpt.log", cwd=mpt)
    wait_for("http://127.0.0.1:8080/docs")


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
            telegram.send_for_approval(tg["bot_token"], tg["chat_id"], run / "final.mp4", run.name,
                                       telegram.caption_for(state))
        else:
            user = cfg.get("cloud", {}).get("kaggle_user", "")
            telegram.send_message(tg["bot_token"], tg["chat_id"],
                                  f"⚠️ Tonight's Short failed.\n{json.dumps(status, indent=1)}\n"
                                  f"Log: https://www.kaggle.com/code/{user}/shorts-daily")
    except Exception as e:
        status["telegram_error"] = repr(e)


def main():
    archive = next(Path("/kaggle/input").rglob("bundle.tar.gz"), None)
    if archive:
        with tarfile.open(archive) as tar:
            tar.extractall(APP, filter="data")
    else:  # Kaggle unpacked it already
        shutil.copytree(next(p.parent for p in Path("/kaggle/input").rglob("run.py")), APP, dirs_exist_ok=True)
    cfg = tomllib.loads((APP / "config.toml").read_text())
    if cfg.get("cloud", {}).get("hf_token"):  # optional, for faster Hugging Face model downloads
        os.environ["HF_TOKEN"] = cfg["cloud"]["hf_token"]
    status = {"started": time.strftime("%Y-%m-%d %H:%M:%S")}
    try:
        setup(cfg)
        env = {**os.environ, "SHORTS_HOOK_FONT": str(TMP / "mpt" / "resource" / "fonts" / "BeVietnamPro-Bold.ttf")}
        result = subprocess.run([sys.executable, "run.py", "--until", "compile", "--runs-dir", str(WORK / "runs")],
                                cwd=APP, env=env)
        status["pipeline_exit_code"] = result.returncode
    except Exception as e:
        status["error"] = repr(e)
    status["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")

    # Keep the output small: drop intermediate clips, keep final.mp4 and the agents' JSON.
    for run in (WORK / "runs").glob("*"):
        for sub in ("clips", "ai_clips"):
            shutil.rmtree(run / sub, ignore_errors=True)
        trend_file = run / "trend.json"
        if trend_file.exists():  # remember the topic so tomorrow's run picks a different one
            history_file = APP / "data" / "history.json"
            history = json.loads(history_file.read_text()) if history_file.exists() else []
            history.append({"topic": json.loads(trend_file.read_text())["topic"], "date": time.strftime("%Y-%m-%d"),
                            "run": run.name, "status": "rendered" if (run / "compile.json").exists() else "failed"})
            history_file.parent.mkdir(exist_ok=True)
            history_file.write_text(json.dumps(history, indent=2))
            shutil.copy(history_file, WORK / "history.json")
    notify(cfg, status)
    (WORK / "status.json").write_text(json.dumps(status, indent=2))
    print(json.dumps(status, indent=2))


if __name__ == "__main__":
    main()
