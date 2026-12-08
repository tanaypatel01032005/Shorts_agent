"""Agent 5 - 3D animator.

Uses a Wan 2.2 TI2V-5B video model through Hugging Face diffusers (by default
the 4-step Turbo version, ~15x faster than the base model), in two passes:
1. a moving 3D clip for every segment, starting with the hook;
2. backup: a 3D still for any segment that didn't get a clip in time.
Optionally (paid, off by default) the first segments come from Google Veo instead.
New work stops when the daily GPU time budget would run out.
"""
import time
from pathlib import Path

import requests

from .common import log, segment_seconds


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


def generate(pipe, a: dict, prompt: str, seed: int, still: bool, embeds=None):
    import torch
    if embeds:  # low_memory: prompts were encoded earlier
        device = pipe.transformer.device
        pos, neg = embeds
        text = {"prompt_embeds": pos.to(device, pipe.transformer.dtype),
                "negative_prompt_embeds": neg.to(device, pipe.transformer.dtype) if neg is not None else None}
    else:
        text = {"prompt": prompt, "negative_prompt": NEGATIVE}
    return pipe(
        **text,
        height=a.get("still_height", 1280) if still else a.get("height", 832),
        width=a.get("still_width", 704) if still else a.get("width", 480),
        num_frames=1 if still else a.get("frames", 81),
        num_inference_steps=a.get("still_steps", 30) if still else a.get("steps", 30),
        guidance_scale=a.get("guidance", 5.0),
        generator=torch.Generator().manual_seed(seed),
    ).frames[0]


def run(cfg: dict, state: dict, run_dir) -> dict:
    a = cfg.get("animate", {})
    out_dir = Path(run_dir) / "ai_clips"
    out_dir.mkdir(exist_ok=True)
    veo = veo_clips(cfg, state, out_dir)
    if not a.get("enabled", False):
        log("animate", "Wan disabled in config.")
        return {"clips": veo, "stills": {}}
    import torch
    from diffusers.utils import export_to_video
    from PIL import Image

    if torch.cuda.device_count() == 0 and not a.get("allow_cpu", False):
        log("animate", "No NVIDIA GPU found; skipping Wan visuals.")
        return {"clips": veo, "stills": {}}

    started = time.time()
    deadline = started + a.get("budget_minutes", 150) * 60
    segments = state["script"]["segments"]
    needs_ai = {i for i, seg in enumerate(segments) if seg.get("image") is None}  # real images need no GPU

    free_llm_memory(cfg)

    def prompt_for(i):
        return f"{a.get('style', '3D animated render')}, {segments[i].get('scene') or segments[i]['text']}"

    low_memory = a.get("low_memory", False)
    embeds = {}
    if low_memory:
        log("animate", "Low-memory mode: encoding prompts first...")
        embeds = encode_prompts(a, {i: prompt_for(i) for i in needs_ai if str(i) not in veo})
    log("animate", f"Loading {a.get('model', 'Wan-AI/Wan2.2-TI2V-5B-Diffusers')} on {torch.cuda.device_count()} GPU(s)...")
    pipe = load_pipeline(a, low_memory)
    log("animate", f"Model ready after {time.time() - started:.0f}s.")

    # Pass 1: moving 3D clips for every segment, hook first, keeping a little time back for stills.
    clips, last = dict(veo), 0.0
    reserve = min(a.get("stills_reserve_minutes", 10), a.get("budget_minutes", 120) / 4)
    clip_deadline = deadline - reserve * 60
    order = [i for i in sorted(needs_ai) if str(i) not in veo][: a.get("max_clips", len(segments))]
    for i in order:
        remaining = clip_deadline - time.time()
        if remaining < last * 1.1 or remaining <= 0:
            log("animate", "Clip time used; any remaining segments get a 3D still.")
            break
        t0 = time.time()
        try:
            frames = generate(pipe, a, prompt_for(i), 1000 + i, still=False, embeds=embeds.get(i))
        except torch.cuda.OutOfMemoryError:
            if a.get("width", 704) <= 480:
                raise
            torch.cuda.empty_cache()
            a = {**a, "width": 480, "height": 832}  # this GPU can't fit the native size: use the smaller one
            log("animate", "Out of GPU memory at full size; continuing at 480x832.")
            frames = generate(pipe, a, prompt_for(i), 1000 + i, still=False, embeds=embeds.get(i))
        path = out_dir / f"seg{i:02d}.mp4"
        export_to_video(frames, str(path), fps=a.get("fps", 24))
        last = time.time() - t0
        clips[str(i)] = str(path)
        log("animate", f"clip {i}: {last:.0f}s  ({prompt_for(i)[:70]}...)")

    # Pass 2 (backup): a 3D still for each segment that still has no clip.
    stills, last = {}, 0.0
    if a.get("stills", True):
        for i in (i for i in sorted(needs_ai) if str(i) not in clips):
            if deadline - time.time() < last * 1.1:
                break
            t0 = time.time()
            frame = generate(pipe, a, prompt_for(i), 2000 + i, still=True, embeds=embeds.get(i))[0]
            path = out_dir / f"still{i:02d}.png"
            Image.fromarray((frame * 255).round().clip(0, 255).astype("uint8")).save(path)
            stills[str(i)] = str(path)
            last = time.time() - t0
            log("animate", f"still {i}: {last:.0f}s")

    del pipe
    torch.cuda.empty_cache()
    return {"clips": clips, "stills": stills, "minutes": round((time.time() - started) / 60, 1)}
