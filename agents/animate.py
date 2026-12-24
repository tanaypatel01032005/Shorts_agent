"""Agent 5 - Animator.

Makes a moving clip for every line of the script with the Wan 2.2 TI2V-5B video model (by default
the 4-step Turbo version) through Hugging Face diffusers:
- a line that shows a real photo: the photo is brought to life (image-to-video: camera move and
  natural motion), so viewers see the real thing, moving;
- any other line: a 3D scene from the script's description (text-to-video).
Clips are as long as their narration (up to ~5 s; the visuals agent stretches them a little).
Runs on this machine's GPU (Kaggle/Colab) or on a Modal cloud GPU (GitHub Actions), hook first,
and stops starting new clips when the day's GPU budget would run out; lines left without a clip
get stock video or the photo with a slow zoom. Optionally (paid, off by default) the first lines
come from Google Veo instead. A backup still pass exists for local GPUs (animate.stills).
"""
import io
import math
import subprocess
import time
from pathlib import Path

import requests

from .common import dissolve_join, fetch, log, segment_seconds


def make_veo_client(api_key: str):
    from google import genai
    return genai.Client(api_key=api_key)


def veo_clips(cfg: dict, state: dict, out_dir: Path) -> dict:
    """Optional, PAID: make the first segments (the hook) with Google Veo via the Gemini API, within a cost cap."""
    v = cfg.get("veo", {})
    if not (v.get("enabled") and v.get("api_key")):
        return {}
    from google.genai import types

    client = make_veo_client(v["api_key"])
    segments, rate = state["script"]["segments"], state["sound"]["voice_rate"]
    style = cfg.get("animate", {}).get("style", "3D animated render")
    price, cap, spent, clips = v.get("price_per_second", 0.05), v.get("max_dollars_per_video", 0.30), 0.0, {}
    for i in [i for i, seg in enumerate(segments) if seg.get("image") is None][: v.get("clips", 1)]:
        need = segment_seconds(segments[i]["text"], rate)
        seconds = next((d for d in (4, 6, 8) if d >= need), 8)  # Veo makes 4, 6 or 8 s clips
        if spent + seconds * price > cap:
            log("animate", f"Veo cost cap ${cap:.2f} reached; the rest uses free Wan visuals.")
            break
        prompt = f"{style}, {segments[i].get('scene') or segments[i]['text']}"
        try:
            op = client.models.generate_videos(
                model=v.get("model", "veo-3.1-lite-generate-preview"), prompt=prompt,
                config=types.GenerateVideosConfig(aspect_ratio="9:16", resolution=v.get("resolution", "720p"),
                                                  duration_seconds=seconds, negative_prompt=NEGATIVE,
                                                  number_of_videos=1))
            deadline = time.time() + 15 * 60
            while not op.done and time.time() < deadline:
                time.sleep(10)
                op = client.operations.get(op)
            videos = (op.response.generated_videos if op.done and op.response else None) or []
            if not videos:
                raise RuntimeError(getattr(op, "error", None) or "no video returned")
            path = out_dir / f"veo{i:02d}.mp4"
            client.files.download(file=videos[0].video)
            videos[0].video.save(str(path))
        except Exception as e:  # never let the paid option break the free pipeline
            log("animate", f"Veo failed for segment {i} ({e}); Wan will cover it.")
            continue
        spent += seconds * price
        clips[str(i)] = str(path)
        log("animate", f"Veo clip {i}: {seconds}s (~${seconds * price:.2f}, total ~${spent:.2f})")
    return clips

NEGATIVE = ("blurry, low quality, distorted, deformed, extra limbs, watermark, text, subtitles, logo, "
            "jpeg artifacts, static frame, flickering, ugly, overexposed")


def free_llm_memory(cfg: dict):
    """Ask Ollama to unload the LLM so the video model gets the GPU memory."""
    llm = cfg["llm"]
    if llm.get("provider", "ollama") != "ollama":
        return
    try:
        requests.post(f"{llm['ollama_url'].rstrip('/')}/api/generate",
                      json={"model": llm["model"], "keep_alive": 0}, timeout=60)
    except requests.RequestException:
        pass


def load_pipeline(a: dict, low_memory: bool = False):
    """The Wan pipeline. low_memory (Colab: 1 GPU, ~12 GB RAM): no text encoder, loaded straight onto the GPU."""
    import torch
    from diffusers import WanPipeline

    model = a.get("model", "Wan-AI/Wan2.2-TI2V-5B-Diffusers")
    gpus = torch.cuda.device_count()
    dtype = getattr(torch, a.get("dtype", "float16"))  # T4 has no fast bfloat16
    dtypes = {"default": dtype, "vae": torch.float32}  # the Wan VAE is only stable in float32
    skip = {"text_encoder": None, "tokenizer": None} if low_memory else {}
    if gpus == 0:
        # CPU is only for tests with a tiny model; real models are far too slow.
        pipe = WanPipeline.from_pretrained(model, dtype=torch.float32, **skip)
    elif low_memory:
        pipe = WanPipeline.from_pretrained(model, dtype=dtypes, device_map="cuda", **skip)
    elif gpus >= 2:
        pipe = WanPipeline.from_pretrained(model, dtype=dtypes, device_map="balanced")
    else:
        pipe = WanPipeline.from_pretrained(model, dtype=dtypes)
        pipe.enable_model_cpu_offload()
    if a.get("flow_shift"):  # the Turbo model card uses UniPC with flow_shift=5.0
        from diffusers import UniPCMultistepScheduler
        pipe.scheduler = UniPCMultistepScheduler.from_config(pipe.scheduler.config, flow_shift=a["flow_shift"])
    if a.get("vae_tiling", True) and hasattr(pipe.vae, "enable_tiling"):
        pipe.vae.enable_tiling()  # decodes in tiles: much less GPU memory on a T4
    return pipe


def encode_prompts(a: dict, prompts: dict) -> dict:
    """low_memory step 1: turn every prompt into embeddings with only the text encoder loaded, then free it."""
    import gc

    import torch
    from diffusers import WanPipeline

    model = a.get("model", "Wan-AI/Wan2.2-TI2V-5B-Diffusers")
    gpu = torch.cuda.is_available()
    device = "cuda" if gpu else "cpu"
    dtype = getattr(torch, a.get("dtype", "float16")) if gpu else torch.float32
    encoder = WanPipeline.from_pretrained(model, transformer=None, vae=None, dtype=dtype,
                                          **({"device_map": "cuda"} if gpu else {}))
    use_cfg = a.get("guidance", 5.0) > 1.0
    embeds = {}
    with torch.no_grad():
        for key, prompt in prompts.items():
            pos, neg = encoder.encode_prompt(prompt, NEGATIVE, do_classifier_free_guidance=use_cfg,
                                             max_sequence_length=512, device=device)
            embeds[key] = (pos.cpu(), neg.cpu() if neg is not None else None)
    del encoder
    gc.collect()
    if gpu:
        torch.cuda.empty_cache()
    return embeds


def generate(pipe, a: dict, prompt: str, seed: int, still: bool, embeds=None, image=None, frames=None):
    """One clip (or a one-frame still). With `image`, the photo is animated (image-to-video)."""
    import torch
    if image is not None:
        if getattr(pipe, "_i2v", None) is None:
            from diffusers import WanImageToVideoPipeline
            pipe._i2v = WanImageToVideoPipeline.from_pipe(pipe)  # same weights, no extra memory
        runner = pipe._i2v
    else:
        runner = pipe
    if embeds:  # low_memory: prompts were encoded earlier
        device = pipe.transformer.device
        pos, neg = embeds
        text = {"prompt_embeds": pos.to(device, pipe.transformer.dtype),
                "negative_prompt_embeds": neg.to(device, pipe.transformer.dtype) if neg is not None else None}
    else:
        text = {"prompt": prompt, "negative_prompt": NEGATIVE}
    extra = {"image": image} if image is not None else {}
    return runner(
        **text, **extra,
        height=a.get("still_height", 1280) if still else a.get("height", 832),
        width=a.get("still_width", 704) if still else a.get("width", 480),
        num_frames=1 if still else (frames or a.get("frames", 81)),
        num_inference_steps=a.get("still_steps", 30) if still else a.get("steps", 30),
        guidance_scale=a.get("guidance", 5.0),
        generator=torch.Generator().manual_seed(seed),
    ).frames[0]


def frames_for(seconds: float, a: dict) -> int:
    """Frames (4n+1, as Wan needs) for a clip that, slowed ~1.25x, covers `seconds` of narration."""
    fps = a.get("fps", 24)
    wanted = seconds / 1.25 * fps
    n = min(a.get("max_frames", 121), max(1.4 * fps, wanted))  # at least ~1.4 s of footage
    return int(4 * math.ceil((n - 1) / 4) + 1)


def photo_for_clip(img_bytes: bytes, width: int, height: int, fill: bool = False):
    """The photo fitted on the clip's canvas over a blurred copy of itself (nothing cut off). With fill, an
    image made for this frame (already vertical) is scaled to cover it, trimming only a sliver."""
    from PIL import Image, ImageFilter

    photo = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    if fill:
        scale = max(width / photo.width, height / photo.height)
        photo = photo.resize((math.ceil(photo.width * scale), math.ceil(photo.height * scale)), Image.LANCZOS)
        left, top = (photo.width - width) // 2, (photo.height - height) // 2
        return photo.crop((left, top, left + width, top + height))
    bg = photo.copy()
    scale = max(width / bg.width, height / bg.height)
    bg = bg.resize((math.ceil(bg.width * scale), math.ceil(bg.height * scale)))
    left, top = (bg.width - width) // 2, (bg.height - height) // 2
    bg = bg.crop((left, top, left + width, top + height)).filter(ImageFilter.GaussianBlur(24))
    fit = min(width * 0.96 / photo.width, height * 0.9 / photo.height)
    fg = photo.resize((max(1, round(photo.width * fit)), max(1, round(photo.height * fit))), Image.LANCZOS)
    bg.paste(fg, ((width - fg.width) // 2, (height - fg.height) // 2))
    return bg


def render_jobs(a: dict, jobs: list[dict], budget_seconds: float) -> dict:
    """Runs where the GPU is (this machine or a Modal container). jobs: [{key, prompt, frames, seed,
    image (PNG bytes or None)}], hook first. Returns {"clips": {key: mp4 bytes}, "stills": {key: png bytes}}."""
    import tempfile

    import torch
    from diffusers.utils import export_to_video
    from PIL import Image

    started = time.time()
    deadline = started + budget_seconds
    low_memory = a.get("low_memory", False)
    embeds = {}
    if low_memory:
        log("animate", "Low-memory mode: encoding prompts first...")
        embeds = encode_prompts(a, {j["key"]: j["prompt"] for j in jobs})
    log("animate", f"Loading {a.get('model', 'Wan-AI/Wan2.2-TI2V-5B-Diffusers')} on {torch.cuda.device_count()} GPU(s)...")
    pipe = load_pipeline(a, low_memory)
    log("animate", f"Model ready after {time.time() - started:.0f}s.")

    # Pass 1: moving clips, hook first, keeping a little time back for stills (if enabled).
    clips, last = {}, 0.0
    reserve = min(a.get("stills_reserve_minutes", 10), budget_seconds / 60 / 4) if a.get("stills", True) else 0
    clip_deadline = deadline - reserve * 60
    tmp = Path(tempfile.mkdtemp())
    for job in jobs[: a.get("max_clips", len(jobs))]:
        remaining = clip_deadline - time.time()
        if remaining < last * 1.1 or remaining <= 0:
            log("animate", "Clip time used up for today.")
            break
        t0 = time.time()
        image = Image.open(io.BytesIO(job["image"])) if job.get("image") else None
        args = dict(seed=job["seed"], still=False, embeds=embeds.get(job["key"]), image=image, frames=job.get("frames"))
        try:
            frames = generate(pipe, a, job["prompt"], **args)
        except torch.cuda.OutOfMemoryError:
            if a.get("width", 704) <= 480:
                raise
            torch.cuda.empty_cache()
            a = {**a, "width": 480, "height": 832}  # this GPU can't fit the native size: use the smaller one
            log("animate", "Out of GPU memory at full size; continuing at 480x832.")
            if image is not None:
                args["image"] = image.resize((480, 832))
            frames = generate(pipe, a, job["prompt"], **args)
        except Exception as e:  # animating this photo failed: make the line's 3D scene instead
            if image is None:
                raise
            log("animate", f"clip {job['key']}: photo animation failed ({e}); making a 3D scene.")
            image, args["image"] = None, None
            frames = generate(pipe, a, job.get("scene_prompt") or job["prompt"], **args)
        path = tmp / f"{job['key']}.mp4"
        export_to_video(frames, str(path), fps=a.get("fps", 24))
        clips[job["key"]] = path.read_bytes()
        last = time.time() - t0
        log("animate", f"clip {job['key']} ({'photo' if image is not None else 'scene'}): {last:.0f}s  ({job['prompt'][:60]}...)")

    # Pass 2 (backup): a still for each scene line that still has no clip.
    stills, last = {}, 0.0
    if a.get("stills", True):
        for job in (j for j in jobs if j["key"] not in clips and not j.get("image")):
            if deadline - time.time() < last * 1.1:
                break
            t0 = time.time()
            frame = generate(pipe, a, job["prompt"], 2000 + job["seed"], still=True, embeds=embeds.get(job["key"]))[0]
            buf = io.BytesIO()
            Image.fromarray((frame * 255).round().clip(0, 255).astype("uint8")).save(buf, "PNG")
            stills[job["key"]] = buf.getvalue()
            last = time.time() - t0
            log("animate", f"still {job['key']}: {last:.0f}s")
    del pipe
    torch.cuda.empty_cache()
    return {"clips": clips, "stills": stills, "minutes": round((time.time() - started) / 60, 1)}


def join_shots(parts: list[Path], dst: Path) -> Path:
    """A line's shots, joined with a soft dissolve (no hard cut)."""
    if len(parts) == 1:
        parts[0].replace(dst)
        return dst
    return dissolve_join(parts, dst)


def make_jobs(cfg: dict, state: dict, skip: set, base=None) -> list[dict]:
    """base: the run folder, which holds shot pictures given by relative path (e.g. shots/0.jpg)."""
    a = cfg.get("animate", {})
    segments = state["script"]["segments"]
    images = state.get("research", {}).get("images", [])
    sound = state.get("sound", {})
    timed = sound.get("segments") or []
    style = a.get("style", "3D animated render")
    jobs = []
    for i, seg in enumerate(segments):
        if str(i) in skip:
            continue
        seconds = timed[i]["seconds"] if i < len(timed) else segment_seconds(seg["text"], sound.get("voice_rate", 1.0))
        shots = [x for x in seg.get("scenes") or [] if x]
        pictures = [u for u in seg.get("shot_images") or [] if u]
        if pictures:  # shots drawn beforehand (e.g. Nano Banana) and checked: bring each one to life
            n = len(pictures)
            for k, url in enumerate(pictures):
                job = {"key": f"{i}.{k}", "seed": 1000 + 10 * i + k, "frames": frames_for(seconds / n, a),
                       "prompt": f"{a.get('motion', 'gentle slow camera push-in, subtle natural motion')}, "
                                 f"{shots[k] if k < len(shots) else seg.get('scene', '')}, keep the picture exactly as it is"}
                clip = Path(base or ".") / "clips" / f"{Path(url).stem}.mp4"
                if not url.startswith("http") and clip.exists():  # a checked moving clip of this picture
                    jobs.append({**job, "image": None, "clip": str(clip), "seconds": seconds / n})
                    continue
                try:
                    buf = io.BytesIO()
                    data = fetch(url).content if url.startswith("http") else (Path(base or ".") / url).read_bytes()
                    photo_for_clip(data, a.get("width", 704), a.get("height", 1280), fill=True).save(buf, "PNG")
                    job["image"] = buf.getvalue()
                except (requests.RequestException, OSError) as e:
                    log("animate", f"shot {i}.{k}: picture download failed ({e}); skipping it.")
                    continue
                jobs.append(job)
            continue
        if len(shots) > 1 and seg.get("image") is None:  # quick cuts: several short shots for this line
            for k, shot in enumerate(shots):
                jobs.append({"key": f"{i}.{k}", "seed": 1000 + 10 * i + k, "image": None,
                             "frames": frames_for(seconds / len(shots), a), "prompt": f"{style}, {shot}"})
            continue
        job = {"key": str(i), "seed": 1000 + i, "frames": frames_for(seconds, a), "image": None,
               "prompt": f"{style}, {seg.get('scene') or (shots[0] if shots else seg['text'])}"}
        idx = seg.get("image")
        if a.get("animate_photos", True) and isinstance(idx, int) and idx < len(images):
            try:
                r = fetch(images[idx]["url"])
                buf = io.BytesIO()
                photo_for_clip(r.content, a.get("width", 704), a.get("height", 1280)).save(buf, "PNG")
                job["image"] = buf.getvalue()
                job["scene_prompt"] = job["prompt"]
                job["prompt"] = (f"realistic footage, {seg.get('scene') or 'slow cinematic push-in, subtle natural motion'}, "
                                 "keep the subject exactly as in the photo")
            except requests.RequestException as e:
                log("animate", f"segment {i}: photo download failed ({e}); making a 3D scene instead.")
        jobs.append(job)
    return jobs


def run(cfg: dict, state: dict, run_dir) -> dict:
    from . import gpu

    a = cfg.get("animate", {})
    out_dir = Path(run_dir) / "ai_clips"
    out_dir.mkdir(exist_ok=True)
    veo = veo_clips(cfg, state, out_dir)
    if not a.get("enabled", False):
        log("animate", "Wan disabled in config.")
        return {"clips": veo, "stills": {}}
    remote = gpu.use_modal(cfg)
    has_gpu = remote or gpu.local_gpu() or a.get("allow_cpu", False)
    if not has_gpu:
        log("animate", "No NVIDIA GPU here and Modal is off; only pictures drawn beforehand can be used.")

    budget = a.get("budget_minutes", 150) * 60
    if remote:
        budget = gpu.todays_gpu_seconds(cfg, budget) - 240  # keep ~4 min for the model to load
        if budget < 120:
            log("animate", "Not enough GPU budget left today; no AI motion.")
            has_gpu = False
    # Real footage first: a line whose stock clip really shows what is said needs no AI clip (checked by eye
    # with the vision model), so GPU time goes only to lines that real footage can't show.
    stock = {}
    if cfg.get("visuals", {}).get("prefer_stock"):
        from .visuals import USED_FOOTAGE, find_stock
        USED_FOOTAGE.clear()
        stock_dir = Path(run_dir) / "clips"
        stock_dir.mkdir(exist_ok=True)
        for i, seg in enumerate(segments := state["script"]["segments"]):
            if str(i) not in veo and seg.get("image") is None:
                found = find_stock(cfg, seg, stock_dir, i)
                if found:
                    stock[str(i)] = str(found)
        log("animate", f"{len(stock)} of {len(segments)} lines have matching real footage.")
    jobs = make_jobs(cfg, state, skip=set(veo) | set(stock), base=run_dir)
    if not jobs:
        return {"clips": veo, "stills": {}, "stock": stock}
    # Pictures drawn beforehand move with a smooth camera move (zoom/pan): clean, free and never smeared.
    # picture_motion = "ai" asks the video model to animate them instead.
    zoomed = a.get("picture_motion", "zoom") == "zoom"
    gpu_jobs = [j for j in jobs if not (j.get("image") and "." in j["key"] and zoomed) and not j.get("clip")] \
        if has_gpu else []
    free_llm_memory(cfg)
    started = time.time()
    result = {"clips": {}, "stills": {}}
    if not gpu_jobs:
        pass
    elif remote:
        # one GPU: each model part moves onto the card only while it works (CPU offload), so the 11 GB text
        # encoder and the 10 GB video model never sit on it together; and metered GPU time goes to moving
        # clips, not backup stills
        settings = {**a, "low_memory": False, "stills": a.get("stills", False)}
        try:
            result = gpu.on_modal_metered(cfg, "make_clips", settings, gpu_jobs, budget)
        except Exception as e:  # never lose the day's video: pictures, real footage and photos fill these lines
            log("animate", f"AI clips failed ({str(e)[:300]}); using pictures, real footage and photos instead.")
    else:
        result = render_jobs(a, gpu_jobs, budget)
    clips, stills = dict(veo), {}
    shots = {}
    for key, data in result["clips"].items():
        seg, _, k = key.partition(".")
        path = out_dir / (f"seg{int(seg):02d}_{k}.mp4" if k else f"seg{int(seg):02d}.mp4")
        path.write_bytes(data)
        if k:
            shots.setdefault(seg, []).append((int(k), path))
        else:
            clips[key] = str(path)
    from .visuals import fit_clip, ken_burns
    for job in jobs:
        seg, _, k = job["key"].partition(".")
        if job.get("clip"):  # real motion, made and checked before the render
            path = fit_clip(Path(job["clip"]), job["seconds"] + 0.5, out_dir / f"seg{int(seg):02d}_{k}.mp4")
            shots.setdefault(seg, []).append((int(k), path))
            continue
        if k and job.get("image") and job["key"] not in result["clips"]:
            still = out_dir / f"shot{int(seg):02d}_{k}.png"
            still.write_bytes(job["image"])
            moves = ["in", "up", "out", "left", "in", "down", "out", "right"]
            path = ken_burns(still, max(1.5, job["frames"] / a.get("fps", 24) * 1.25), out_dir / f"seg{int(seg):02d}_{k}.mp4",
                             move=moves[(2 * int(seg) + int(k)) % len(moves)])
            shots.setdefault(seg, []).append((int(k), path))
    for seg, parts in shots.items():  # a line's shots, back to back, as its one clip
        clips[seg] = str(join_shots([p for _, p in sorted(parts)], out_dir / f"seg{int(seg):02d}.mp4"))
    for key, data in result["stills"].items():
        path = out_dir / f"still{int(key):02d}.png"
        path.write_bytes(data)
        stills[key] = str(path)
    photos = sum(1 for j in jobs if j["image"] and j["key"] in result["clips"])
    log("animate", f"{sum(len(v) for v in shots.values())} shots from pictures drawn beforehand "
                   f"({sum(1 for j in jobs if j.get('clip'))} as moving clips).")
    log("animate", f"{len(result['clips'])} clips ({photos} animated photos), {len(stills)} stills.")
    return {"clips": clips, "stills": stills, "stock": stock,
            "animated_photos": [j["key"] for j in jobs if j["image"] and j["key"] in result["clips"]],
            "minutes": round((time.time() - started) / 60, 1)}
