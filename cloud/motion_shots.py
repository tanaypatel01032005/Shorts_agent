"""Bring a seed's checked shot pictures to life: a 4-second moving clip per shot (LTX-Video on Modal).

Reads seed/<folder>/shots.json ({"n", "engine", "prompt", "motion"}) and seed/<folder>/shots/<n>.jpg.
"motion" says what moves (e.g. "steam curls up as the camera slowly pushes in"). Writes out/clips/<n>.mp4
(kept from an earlier run unless listed in ONLY) and out/sheet.jpg: three frames of every clip (start,
middle, end) for checking that it moves cleanly, without warping.

Usage: python cloud/motion_shots.py <seed folder> [only, e.g. "3,7"] [variant number for new takes]
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT / "out"

STYLE = "Realistic footage, natural smooth motion, stable camera, true-to-life detail and lighting."


def todo(shots: list, clips: Path, only: set) -> list:
    return [s for s in shots if (int(s["n"]) in only if only else not (clips / f"{s['n']}.mp4").exists())]


def frame(clip: Path, t: float, dst: Path):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t}", "-i", str(clip), "-frames:v", "1",
                    "-vf", "scale=180:-1", str(dst)], check=True)


def contact_sheet(clips: Path, shots: list):
    from PIL import Image, ImageDraw

    rows = []
    for s in sorted(shots, key=lambda s: int(s["n"])):
        clip = clips / f"{s['n']}.mp4"
        if not clip.exists():
            continue
        cells = []
        for k, t in enumerate((0.2, 2.0, 3.8)):
            f = OUT / f"_f{s['n']}_{k}.jpg"
            frame(clip, t, f)
            cells.append(Image.open(f).convert("RGB"))
            f.unlink()
        row = Image.new("RGB", (3 * 180, cells[0].height), "black")
        for k, c in enumerate(cells):
            row.paste(c, (k * 180, 0))
        ImageDraw.Draw(row).text((6, 4), str(s["n"]), fill="yellow")
        rows.append(row)
    if not rows:
        return
    cols = 4  # four clips side by side, each as start | middle | end
    w, h = rows[0].width, rows[0].height
    sheet = Image.new("RGB", (cols * (w + 8), ((len(rows) + cols - 1) // cols) * (h + 8)), "white")
    for i, r in enumerate(rows):
        sheet.paste(r, ((i % cols) * (w + 8), (i // cols) * (h + 8)))
    sheet.save(OUT / "sheet.jpg", quality=85)


def main():
    folder = ROOT / "seed" / sys.argv[1]
    only = {int(x) for x in (sys.argv[2] if len(sys.argv) > 2 else "").split(",") if x.strip()}
    variant = int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3].strip() else 0
    shots = json.loads((folder / "shots.json").read_text())
    clips = OUT / "clips"
    clips.mkdir(parents=True, exist_ok=True)
    jobs = todo(shots, clips, only)
    if jobs:
        import modal

        os.environ.setdefault("SHORTS_MODAL_GPU", "L4")
        from cloud import modal_app

        items = [{"image": (folder / "shots" / f"{s['n']}.jpg").read_bytes(),
                  "prompt": f"{s.get('motion') or 'The camera slowly pushes in; subtle natural movement.'} "
                            f"{s['prompt'].strip()} {STYLE}",
                  "frames": 97, "seed": 1000 * variant + 31 * int(s["n"]) + 7} for s in jobs]
        with modal.enable_output(), modal_app.app.run():
            videos = modal_app.make_motion.remote(items)
        for s, data in zip(jobs, videos):
            (clips / f"{s['n']}.mp4").write_bytes(data)
        print(f"Animated {len(jobs)} shots: {', '.join(str(s['n']) for s in jobs)}")
    else:
        print("Nothing to animate.")
    contact_sheet(clips, shots)


if __name__ == "__main__":
    main()
