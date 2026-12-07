"""Backups: automatic Kaggle retries, the Colab fallback path, config overrides and low-memory mode."""
import json
import subprocess
import tarfile
import time

import pytest

from agents import animate, common
from cloud import approve_cloud, kaggle_job, watchdog

CFG = {"cloud": {"kaggle_user": "alice", "github_repo": "alice/Shorts_agent"},
       "telegram": {"bot_token": "T", "chat_id": "1"}}


@pytest.fixture
def wd(monkeypatch, tmp_path):
    sent, launched = [], []
    monkeypatch.setattr(watchdog, "load_config", lambda: CFG)
    monkeypatch.setattr(watchdog, "MARKERS", tmp_path / ".watchdog")
    monkeypatch.setattr(watchdog.telegram, "send_message", lambda token, chat, text: sent.append(text))
    monkeypatch.setattr(watchdog.launch, "main", lambda attempt: launched.append(attempt))

    def set_state(state, status):
        monkeypatch.setattr(watchdog, "kernel_state", lambda user: state)
        monkeypatch.setattr(watchdog, "latest_status", lambda user: status)
    return sent, launched, set_state


def recent(**kw):
    return {"epoch": time.time() - 3600, **kw}


def test_running_job_is_left_alone(wd):
    sent, launched, set_state = wd
    set_state("RUNNING", None)
    watchdog.main()
    assert sent == [] and launched == []


def test_failed_run_is_restarted_with_next_attempt(wd):
    sent, launched, set_state = wd
    set_state("COMPLETE", recent(state="failed", attempt=1, error="zstd missing"))
    watchdog.main()
    assert launched == [2]
    assert "attempt 2 of 3" in sent[0]


def test_crashed_notebook_counts_as_failed(wd):
    sent, launched, set_state = wd
    set_state("ERROR", recent(state="running", attempt=2))
    watchdog.main()
    assert launched == [3]


def test_after_last_attempt_crash_colab_link_is_sent_once(wd):
    sent, launched, set_state = wd
    set_state("ERROR", recent(state="running", attempt=3))
    watchdog.main()
    watchdog.main()  # next hour: no repeat
    assert launched == [] and len(sent) == 1
    assert "colab.research.google.com/github/alice/Shorts_agent/blob/main/cloud/colab_backup.ipynb" in sent[0]


def test_after_last_normal_failure_no_duplicate_message(wd):
    sent, launched, set_state = wd  # the job itself already sent the Colab link
    set_state("COMPLETE", recent(state="failed", attempt=3))
    watchdog.main()
    assert launched == [] and sent == []


def test_success_and_old_runs_are_ignored(wd):
    sent, launched, set_state = wd
    set_state("COMPLETE", recent(state="done", attempt=1))
    watchdog.main()
    set_state("COMPLETE", {"epoch": time.time() - 3 * 86400, "state": "failed", "attempt": 1})
    watchdog.main()
    assert sent == [] and launched == []


def test_failure_message_wording(monkeypatch):
    monkeypatch.setattr(kaggle_job, "PLATFORM", "kaggle")
    first = kaggle_job.failure_text(CFG, {"attempt": 1, "error": "boom"})
    assert "attempt 1 of 3" in first and "restarted automatically" in first and "colab" not in first
    last = kaggle_job.failure_text(CFG, {"attempt": 3, "error": "boom"})
    assert "Runtime → Run all" in last and "colab_backup.ipynb" in last
    monkeypatch.setattr(kaggle_job, "PLATFORM", "colab")
    assert "colab_backup.ipynb" not in kaggle_job.failure_text(CFG, {"attempt": 1, "error": "x"})


def test_overrides_merge_into_config(tmp_path, monkeypatch):
    (tmp_path / "c.toml").write_text('[llm]\nmodel = "gemma3:27b"\nollama_url = "u"\n[animate]\nsteps = 4\n')
    monkeypatch.setenv("SHORTS_OVERRIDES", json.dumps({"llm": {"model": "gemma3:12b"}, "animate": {"low_memory": True}}))
    cfg = common.load_config(tmp_path / "c.toml")
    assert cfg["llm"] == {"model": "gemma3:12b", "ollama_url": "u"}
    assert cfg["animate"] == {"steps": 4, "low_memory": True}


def test_approval_finds_colab_run_in_dataset(tmp_path, monkeypatch):
    def fake_run(cmd, **kw):
        if cmd[1:3] == ["datasets", "download"]:  # dataset holds the run folder as a tar
            out = tmp_path / "dl" / "colab"
            out.mkdir(parents=True, exist_ok=True)
            src = tmp_path / "src" / "20261207-111111"
            src.mkdir(parents=True)
            (src / "compile.json").write_text("{}")
            with tarfile.open(out / "20261207-111111.tar", "w") as tar:
                tar.add(src, arcname="20261207-111111")
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(approve_cloud.subprocess, "run", fake_run)
    run = approve_cloud.download_run("alice", "20261207-111111", tmp_path / "dl")
    assert run is not None and run.name == "20261207-111111"


def test_low_memory_mode_generates_without_text_encoder_loaded(tiny_wan, tmp_path, monkeypatch):
    loaded = []
    real = animate.load_pipeline
    monkeypatch.setattr(animate, "load_pipeline", lambda a, low=False: loaded.append(low) or real(a, low))
    cfg = {"llm": {"ollama_url": "http://127.0.0.1:9", "model": "x"},
           "animate": {"enabled": True, "allow_cpu": True, "low_memory": True, "model": tiny_wan, "height": 32,
                       "width": 32, "frames": 5, "steps": 2, "guidance": 1.0, "still_width": 32, "still_height": 64,
                       "still_steps": 2, "budget_minutes": 10, "max_clips": 1}}
    state = {"script": {"segments": [{"text": "a", "scene": "octopus"}, {"text": "b", "scene": "reef"}]}}
    out = animate.run(cfg, state, tmp_path)
    assert loaded == [True]
    assert list(out["clips"]) == ["0"] and list(out["stills"]) == ["1"]


def test_colab_notebook_is_valid_and_uses_safe_settings():
    import ast
    from pathlib import Path
    nb = json.loads((Path(__file__).parent.parent / "cloud" / "colab_backup.ipynb").read_text())
    source = "".join("".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code")
    for c in nb["cells"]:
        if c["cell_type"] == "code":
            ast.parse("".join(c["source"]))
    assert '"low_memory": True' in source and "gemma3:12b" in source and "SHORTS_PLATFORM" in source
    assert "print(secrets" not in source  # never prints your keys


def test_job_logs_in_to_kaggle_from_bundle(tmp_path, monkeypatch):
    monkeypatch.setattr(kaggle_job, "APP", tmp_path / "app")
    monkeypatch.setattr(kaggle_job.Path, "home", classmethod(lambda cls: tmp_path / "home"))
    (tmp_path / "app").mkdir()
    assert kaggle_job.kaggle_login() is False  # no key, no sharing
    (tmp_path / "app" / "kaggle.json").write_text('{"username": "u", "key": "k"}')
    assert kaggle_job.kaggle_login() is True
    assert (tmp_path / "home" / ".kaggle" / "kaggle.json").read_text() == '{"username": "u", "key": "k"}'


def test_launch_bundle_carries_kaggle_key_when_available(tmp_path, monkeypatch):
    from cloud import launch
    monkeypatch.setattr(launch.Path, "home", classmethod(lambda cls: tmp_path / "home"))
    (tmp_path / "home" / ".kaggle").mkdir(parents=True)
    (tmp_path / "home" / ".kaggle" / "kaggle.json").write_text("{}")
    root = tmp_path / "repo"
    (root / "agents").mkdir(parents=True)
    (root / "cloud").mkdir()
    for f in ("run.py", "requirements.txt", "config.toml"):
        (root / f).write_text("x")
    monkeypatch.setattr(launch, "ROOT", root)
    monkeypatch.setattr(launch, "kaggle", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", ""))
    out = tmp_path / "bundle"
    out.mkdir()
    launch.build_bundle("alice", out, attempt=2)
    with tarfile.open(out / "bundle.tar.gz") as tar:
        names = tar.getnames()
        assert "kaggle.json" in names
        assert json.loads(tar.extractfile("data/attempt.json").read()) == {"attempt": 2}


def test_failure_message_includes_the_error_lines(monkeypatch):
    monkeypatch.setattr(kaggle_job, "PLATFORM", "kaggle")
    out = "noise\n[trend] starting\n[trend] YouTube: 50 recent Shorts collected.\n[trend] FAILED: LLM did not return valid JSON\n\nFix the problem, then continue with: python run.py --resume x\n"
    lines = kaggle_job.error_lines(out)
    assert lines[-2] == "[trend] FAILED: LLM did not return valid JSON" and "[trend] starting" in lines
    text = kaggle_job.failure_text(CFG, {"attempt": 1, "pipeline_exit_code": 1, "last_lines": lines})
    assert "FAILED: LLM did not return valid JSON" in text and len(text) < 4096
