"""Start tonight's video on Kaggle. Run daily by GitHub Actions (.github/workflows/daily.yml),
or by hand:  python cloud/launch.py

1. Fetches the topic history from the previous Kaggle run (so topics don't repeat).
2. Uploads the code + config.toml as a PRIVATE Kaggle dataset "<user>/shorts-agent-bundle".
3. Pushes and starts the private GPU notebook "<user>/shorts-daily" (cloud/kaggle_job.py).

Needs the kaggle CLI (pip install kaggle) with your Kaggle API credentials.
"""
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUNDLE_FILES = ["run.py", "requirements.txt", "config.toml", "agents", "cloud"]


def kaggle(*args, check=True) -> subprocess.CompletedProcess:
    print("$ kaggle " + " ".join(args), flush=True)
    result = subprocess.run(["kaggle", *args], capture_output=True, text=True)
    print(result.stdout.strip(), result.stderr.strip(), flush=True)
    if check and result.returncode != 0:
        raise SystemExit(f"kaggle {args[0]} {args[1]} failed")
    return result


def kaggle_key_file() -> Path:
    """kaggle.json: in KAGGLE_CONFIG_DIR if set (your PC uses D:\\shorts-agent\\.kaggle), else ~/.kaggle."""
    folder = os.environ.get("KAGGLE_CONFIG_DIR")
    return Path(folder) / "kaggle.json" if folder else Path.home() / ".kaggle" / "kaggle.json"


def latest_history(user: str, work: Path) -> Path | None:
    """The longest history.json from the last background run or the shorts-runs dataset (editor runs)."""
    kaggle("kernels", "output", f"{user}/shorts-daily", "-p", str(work / "k"), "--file-pattern", "history.json",
           "-q", check=False)
    kaggle("datasets", "download", f"{user}/shorts-runs", "-f", "history.json", "-p", str(work / "d"), "--unzip",
           "-q", check=False)
    found = list(work.rglob("history.json"))

    def entries(path: Path) -> int:
        try:
            return len(json.loads(path.read_text()))
        except Exception:
            return -1
    return max(found, key=entries) if found else None


def build_bundle(user: str, folder: Path, attempt: int = 1):
    """One bundle.tar.gz holding the code, config.toml, the topic history and the attempt number."""
    history = latest_history(user, folder.parent / "hist")
    found = [history] if history else []
    with tarfile.open(folder / "bundle.tar.gz", "w:gz") as tar:
        for name in BUNDLE_FILES:
            tar.add(ROOT / name, arcname=name, filter=lambda t: None if "__pycache__" in t.name else t)
        if found:
            tar.add(found[0], arcname="data/history.json")
        kaggle_key = kaggle_key_file()
        if kaggle_key.exists():  # lets the job save its video where approval can always find it
            tar.add(kaggle_key, arcname="kaggle.json")
        attempt_file = folder.parent / "attempt.json"
        attempt_file.write_text(json.dumps({"attempt": attempt}))
        tar.add(attempt_file, arcname="data/attempt.json")
    (folder / "dataset-metadata.json").write_text(json.dumps({
        "title": "shorts-agent-bundle", "id": f"{user}/shorts-agent-bundle",
        "licenses": [{"name": "other"}],
    }, indent=2))


def kernel_metadata(user: str) -> dict:
    return {
        "id": f"{user}/shorts-daily",
        "title": "shorts-daily",
        "code_file": "kaggle_boot.py",
        "language": "python",
        "kernel_type": "script",
        "is_private": True,
        "enable_gpu": True,
        "enable_internet": True,
        "machine_shape": "NvidiaTeslaT4",  # 2x T4
        "dataset_sources": [f"{user}/shorts-agent-bundle"],
    }


def wait_dataset_ready(user: str, minutes: int = 15):
    deadline = time.time() + minutes * 60
    while time.time() < deadline:
        out = kaggle("datasets", "status", f"{user}/shorts-agent-bundle", check=False).stdout.lower()
        if "ready" in out:
            return
        time.sleep(20)
    raise SystemExit("Kaggle dataset did not finish processing in time.")


def main(attempt: int = 1, run: bool = True):
    """Upload the code + settings bundle; with run=True also push the notebook (starts a background run)."""
    cfg = tomllib.loads((ROOT / "config.toml").read_text(encoding="utf-8"))
    user = cfg.get("cloud", {}).get("kaggle_user")
    if not user:
        raise SystemExit("Set [cloud] kaggle_user in config.toml")
    with tempfile.TemporaryDirectory() as tmp:
        bundle, kernel = Path(tmp) / "bundle", Path(tmp) / "kernel"
        bundle.mkdir()
        kernel.mkdir()
        build_bundle(user, bundle, attempt)
        # a new dataset is private unless created with --public
        if kaggle("datasets", "version", "-p", str(bundle), "-m", time.strftime("daily %Y-%m-%d") + f" attempt {attempt}", check=False).returncode != 0:
            kaggle("datasets", "create", "-p", str(bundle))
        wait_dataset_ready(user)
        if not run:
            print("Uploaded the latest code and settings.")
            return
        shutil.copy(ROOT / "cloud" / "kaggle_boot.py", kernel / "kaggle_boot.py")
        (kernel / "kernel-metadata.json").write_text(json.dumps(kernel_metadata(user), indent=2))
        kaggle("kernels", "push", "-p", str(kernel))
    print(f"Started. Follow it at https://www.kaggle.com/code/{user}/shorts-daily")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--attempt", type=int, default=1)
    ap.add_argument("--no-run", action="store_true", help="only upload; you press Run in the Kaggle editor")
    args = ap.parse_args()
    sys.exit(main(args.attempt, run=not args.no_run))
