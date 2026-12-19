"""Tests for the cloud launcher (Kaggle CLI calls are faked) and run.py --until."""
import json
import subprocess
import sys
import tarfile
from pathlib import Path

from cloud import launch


def test_launch_bundles_code_config_history_and_pushes_gpu_kernel(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    (root / "agents").mkdir(parents=True)
    (root / "agents" / "trend.py").write_text("x")
    (root / "agents" / "__pycache__").mkdir()
    (root / "cloud").mkdir()
    (root / "cloud" / "kaggle_job.py").write_text("print('job')")
    (root / "cloud" / "kaggle_boot.py").write_text("print('boot')")
    for f in ("run.py", "requirements.txt"):
        (root / f).write_text("x")
    (root / "config.toml").write_text('[cloud]\nkaggle_user = "alice"\n')
    monkeypatch.setattr(launch, "ROOT", root)
    seen = {}

    def fake_kaggle(*args, check=True):
        cmd = " ".join(args[:2])
        if cmd == "kernels output":  # previous run's history
            out = Path(args[args.index("-p") + 1])
            out.mkdir(parents=True)
            (out / "history.json").write_text('[{"topic": "Octopus"}]')
        if cmd == "datasets version":
            seen["bundle"] = sorted(p.name for p in Path(args[args.index("-p") + 1]).iterdir())
            with tarfile.open(Path(args[args.index("-p") + 1]) / "bundle.tar.gz") as tar:
                seen["tar"] = sorted(tar.getnames())
                seen["history"] = tar.extractfile("data/history.json").read().decode()
            seen["meta"] = json.loads((Path(args[args.index("-p") + 1]) / "dataset-metadata.json").read_text())
        if cmd == "kernels push":
            folder = Path(args[args.index("-p") + 1])
            seen["kernel"] = json.loads((folder / "kernel-metadata.json").read_text())
            seen["kernel_files"] = sorted(p.name for p in folder.iterdir())
        return subprocess.CompletedProcess(args, 0, "status: ready", "")

    monkeypatch.setattr(launch, "kaggle", fake_kaggle)
    launch.main()
    assert seen["bundle"] == ["bundle.tar.gz", "dataset-metadata.json"]
    assert seen["tar"] == ["agents", "agents/trend.py", "cloud", "cloud/kaggle_boot.py", "cloud/kaggle_job.py", "config.toml",
                           "data/attempt.json", "data/history.json", "requirements.txt", "run.py"]
    assert "Octopus" in seen["history"]
    assert seen["meta"]["id"] == "alice/shorts-agent-bundle"
    k = seen["kernel"]
    assert (k["id"], k["enable_gpu"], k["enable_internet"], k["is_private"], k["machine_shape"]) == \
        ("alice/shorts-daily", True, True, True, "NvidiaTeslaT4")
    assert k["dataset_sources"] == ["alice/shorts-agent-bundle"]
    assert seen["kernel_files"] == ["kaggle_boot.py", "kernel-metadata.json"]


def test_run_until_stops_before_later_agents(tmp_path):
    run_dir = tmp_path / "r"
    run_dir.mkdir()
    for name in ("market", "trend", "research", "script"):
        (run_dir / f"{name}.json").write_text("{}")
    cfg = tmp_path / "c.toml"
    cfg.write_text("[llm]\nollama_url='x'\nmodel='x'\n")
    out = subprocess.run([sys.executable, "run.py", "--resume", str(run_dir), "--until", "research", "--config", str(cfg)],
                         capture_output=True, text=True, cwd=Path(__file__).parent.parent)
    assert out.returncode == 0, out.stderr
    assert "[script]" not in out.stdout and "Finished" in out.stdout
