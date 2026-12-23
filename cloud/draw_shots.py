"""Draw a seed's shot pictures with Z-Image-Turbo on Modal (free tier): photorealistic stills.

seed/<folder>/shots.json is a list of {"n": 0, "engine": "photo" | "cgi" | "nano", "prompt": "..."}.
"photo" and "cgi" are drawn here; "nano" shots are drawn by Claude with Nano Banana instead.
Each picture is saved as seed/<folder>/shots/<n>.jpg (existing ones are kept unless listed in ONLY),
plus shots/sheet.jpg, a contact sheet for checking them all at once.

Usage: python cloud/draw_shots.py <seed folder> [only, e.g. "3,7"] [variant number for new takes]
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

STYLE = {
    "photo": "Photorealistic photograph, natural light, shot on a full-frame camera with a 35mm lens, shallow "
             "depth of field, crisp true-to-life detail and colour, documentary look. Vertical 9:16 frame. "
             "No text, no letters, no watermark.",
    "cgi": "Photorealistic scientific CGI visualization in the style of a high-end science documentary: realistic "
           "materials and lighting, dark neutral studio background, subtle glowing guide lines only where they "
           "explain the process. Not a cartoon. Vertical 9:16 frame. No text, no letters, no watermark.",
}


def todo(shots: list, folder: Path, only: set) -> list:
    return [s for s in shots if s.get("engine", "photo") in STYLE
            and (int(s["n"]) in only if only else not (folder / "shots" / f"{s['n']}.jpg").exists())]


def contact_sheet(folder: Path, shots: list):
    from PIL import Image, ImageDraw

    files = [(s["n"], folder / "shots" / f"{s['n']}.jpg") for s in sorted(shots, key=lambda s: int(s["n"]))]
    files = [(n, f) for n, f in files if f.exists()]
    if not files:
        return
    w, h, cols = 270, 480, 6
    rows = (len(files) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * w, rows * h), "black")
    for i, (n, f) in enumerate(files):
        im = Image.open(f).convert("RGB").resize((w, h))
        ImageDraw.Draw(im).text((8, 6), str(n), fill="yellow")
        sheet.paste(im, ((i % cols) * w, (i // cols) * h))
    sheet.save(folder / "shots" / "sheet.jpg", quality=85)


def main():
    folder = ROOT / "seed" / sys.argv[1]
    only = {int(x) for x in (sys.argv[2] if len(sys.argv) > 2 else "").split(",") if x.strip()}
    variant = int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3].strip() else 0
    shots = json.loads((folder / "shots.json").read_text())
    jobs = todo(shots, folder, only)
    (folder / "shots").mkdir(exist_ok=True)
    if jobs:
        import modal

        os.environ.setdefault("SHORTS_MODAL_GPU", "L4")
        from cloud import modal_app

        prompts = [f"{s['prompt'].strip()} {STYLE[s.get('engine', 'photo')]}" for s in jobs]
        seeds = [1000 * variant + 17 * int(s["n"]) + 5 for s in jobs]
        with modal.enable_output(), modal_app.app.run():
            pictures = modal_app.make_images.remote(prompts, seeds)
        for s, data in zip(jobs, pictures):
            (folder / "shots" / f"{s['n']}.jpg").write_bytes(data)
        print(f"Drew {len(jobs)} shots: {', '.join(str(s['n']) for s in jobs)}")
    else:
        print("Nothing to draw.")
    contact_sheet(folder, shots)


if __name__ == "__main__":
    main()
