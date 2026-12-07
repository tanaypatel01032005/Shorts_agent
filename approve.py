"""Morning step: download last night's video from Kaggle, watch it, and upload it only if you say yes.

    python approve.py

Needs the kaggle CLI (pip install kaggle) with your API token, and client_secret.json for YouTube.
"""
import json
import subprocess
import sys
from pathlib import Path

from agents.common import ROOT, load_config


def main():
    user = load_config().get("cloud", {}).get("kaggle_user")
    if not user:
        raise SystemExit("Set [cloud] kaggle_user in config.toml")
    dest = ROOT / "downloads"
    print(f"Downloading the latest output of {user}/shorts-daily ...")
    subprocess.run(["kaggle", "kernels", "output", f"{user}/shorts-daily", "-p", str(dest), "-o", "-q"], check=True)

    status_file = next(dest.rglob("status.json"), None)
    if status_file:
        status = json.loads(status_file.read_text())
        print(json.dumps(status, indent=2))
        if status.get("error") or status.get("pipeline_exit_code"):
            print("Last night's job did not finish. Open the notebook on Kaggle and read its log.")

    pending = [d for d in sorted(dest.rglob("compile.json")) if not (d.parent / "publish.json").exists()]
    if not pending:
        raise SystemExit("No new video waiting for approval.")
    for compile_file in pending:  # usually just one
        subprocess.run([sys.executable, str(ROOT / "run.py"), "--resume", str(compile_file.parent)], check=False)


if __name__ == "__main__":
    main()
