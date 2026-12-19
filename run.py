"""Run the Shorts pipeline: market -> trend -> research -> script -> sound -> animate -> visuals -> compile -> publish.

    python run.py                      new run, topic found by the trend agent
    python run.py --topic "Octopus intelligence"   skip the trend agent
    python run.py --resume runs/20261206-1900      continue a run that stopped
    python run.py --until compile                  stop before the upload step (used by the cloud job)

Each agent saves its output to runs/<id>/<agent>.json. On --resume, finished
agents are skipped, so you can fix a problem (or edit a JSON file, e.g. the
script) and carry on from there.
"""
import argparse
import json
from datetime import datetime
from pathlib import Path

from agents import animate, compile, market, publish, research, script, sound, trend, visuals
from agents.common import ROOT, load_config, log

PIPELINE = [("market", market), ("trend", trend), ("research", research), ("script", script), ("sound", sound),
            ("animate", animate), ("visuals", visuals), ("compile", compile), ("publish", publish)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--topic", help="use this topic instead of searching trends")
    ap.add_argument("--resume", help="run folder to continue")
    ap.add_argument("--config", default=str(ROOT / "config.toml"))
    ap.add_argument("--until", choices=[name for name, _ in PIPELINE], help="stop after this agent")
    ap.add_argument("--runs-dir", default=str(ROOT / "runs"), help="where run folders are created")
    args = ap.parse_args()

    cfg = load_config(args.config)
    run_dir = Path(args.resume) if args.resume else Path(args.runs_dir) / datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir.mkdir(parents=True, exist_ok=True)
    if args.topic and not (run_dir / "trend.json").exists():
        (run_dir / "trend.json").write_text(json.dumps(
            {"topic": args.topic, "search_keywords": [args.topic], "original_angle": ""}, indent=2), encoding="utf-8")

    state = {}
    for name, agent in PIPELINE:
        out_file = run_dir / f"{name}.json"
        if out_file.exists():
            state[name] = json.loads(out_file.read_text(encoding="utf-8"))
            log(name, "done earlier, skipping")
            if name == args.until:
                break
            continue
        log(name, "starting")
        try:
            state[name] = agent.run(cfg, state, run_dir)
        except Exception as e:
            log(name, f"FAILED: {e}")
            print(f"\nFix the problem, then continue with:  python run.py --resume {run_dir}")
            raise SystemExit(1)
        out_file.write_text(json.dumps(state[name], indent=2, ensure_ascii=False), encoding="utf-8")
        if name == args.until:
            break
    log("pipeline", f"Finished. Files in {run_dir}")


if __name__ == "__main__":
    main()
