"""Kaggle notebook entry point (this file is the notebook's code).

It downloads the LATEST code + settings bundle from your private Kaggle dataset through the API
(what "Make today's Short.bat" just uploaded), then runs cloud/kaggle_job.py from it. So pressing
Run in the Kaggle editor always uses the newest version, never a stale copy.
"""
import json
import os
import runpy
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

FRESH = Path("/tmp/shorts/fresh")
APP_SRC = Path("/tmp/shorts/app_src")


def bundle_dir(root: Path) -> Path | None:
    """A folder holding run.py, from a bundle.tar.gz or an already-unpacked bundle under root."""
    archive = next(root.rglob("bundle.tar.gz"), None)
    if archive:
        target = archive.parent / "unpacked"
        shutil.rmtree(target, ignore_errors=True)
        with tarfile.open(archive) as tar:
            tar.extractall(target, filter="data")
        return target
    found = next(root.rglob("run.py"), None)
    return found.parent if found else None


def kaggle_login(app: Path) -> str | None:
    key_file = app / "kaggle.json"
    if not key_file.exists():
        return None
    target = Path.home() / ".kaggle" / "kaggle.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(key_file, target)
    target.chmod(0o600)
    return json.loads(key_file.read_text())["username"]


def main():
    mounted = bundle_dir(Path("/kaggle/input"))
    if mounted is None:
        raise SystemExit("No shorts-agent-bundle attached to this notebook.")
    source = mounted
    user = kaggle_login(mounted)
    if user:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "kaggle", "six"])
        shutil.rmtree(FRESH, ignore_errors=True)
        got = subprocess.run(["kaggle", "datasets", "download", f"{user}/shorts-agent-bundle",
                              "-p", str(FRESH), "--unzip", "-q", "-o"])
        fresh = bundle_dir(FRESH) if got.returncode == 0 else None
        if fresh:
            source = fresh
            print("Using the latest uploaded code and settings.", flush=True)
        else:
            print("Could not download the latest bundle; using the attached copy.", flush=True)
    shutil.rmtree(APP_SRC, ignore_errors=True)
    shutil.copytree(source, APP_SRC)
    os.environ["SHORTS_APP_DIR"] = str(APP_SRC)
    runpy.run_path(str(APP_SRC / "cloud" / "kaggle_job.py"), run_name="__main__")


if __name__ == "__main__":
    main()
