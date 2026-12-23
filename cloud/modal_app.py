"""GPU work on Modal (modal.com), used by the daily GitHub Actions run (no GPU there).

Three functions:
  make_clips   the Wan 2.2 video model: animates real photos and makes 3D scenes (agents/animate.py);
  make_voice   the Chatterbox expressive voice (Resemble AI, MIT licence), one take per script line;
  make_images  Z-Image-Turbo (Tongyi-MAI, Apache 2.0): photorealistic stills for the shots (cloud/draw_shots.py).
Models are cached in a Modal Volume, so they are downloaded once, not every day.
Nothing here runs on its own schedule: agents/gpu.py starts it, and the spending guard there plus
the spend limit in Modal's dashboard cap the cost.

One-time setup: pip install modal && modal token new   (or MODAL_TOKEN_ID / MODAL_TOKEN_SECRET).
"""
import os

import modal

# One GPU type, or several in order of preference ("L4,A10,T4"): Modal uses the first one it has free,
# so a busy GPU type doesn't leave the job waiting in a queue.
_gpus = [g.strip() for g in os.environ.get("SHORTS_MODAL_GPU", "L4,A10,T4").split(",") if g.strip()]
GPU = _gpus if len(_gpus) > 1 else _gpus[0]
TIMEOUT = int(os.environ.get("SHORTS_MODAL_TIMEOUT", "3600"))

app = modal.App("shorts-gpu")
cache = modal.Volume.from_name("shorts-model-cache", create_if_missing=True)

video_image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("ffmpeg")
    .pip_install("torch", "diffusers>=0.43", "transformers", "accelerate", "ftfy", "sentencepiece",
                 "imageio", "imageio-ffmpeg", "pillow", "requests")
    .env({"HF_HOME": "/cache/hf"})
    .add_local_python_source("agents")
)

voice_image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("ffmpeg")
    .pip_install("chatterbox-tts==0.1.7", "soundfile")
    .env({"HF_HOME": "/cache/hf"})
)


@app.function(image=video_image, gpu=GPU, cpu=2, memory=36864, volumes={"/cache": cache}, timeout=TIMEOUT)
def make_clips(settings: dict, jobs: list, budget_seconds: float) -> dict:
    from agents.animate import render_jobs

    result = render_jobs(settings, jobs, budget_seconds)
    cache.commit()
    return result


@app.function(image=voice_image, gpu=GPU, cpu=2, memory=12288, volumes={"/cache": cache}, timeout=20 * 60)
def make_voice(texts: list, settings: dict, sample: bytes | None = None) -> list:
    """One wav per line. A take with an odd length (cut off or rambling) is recorded again once."""
    import io
    import tempfile

    import soundfile as sf
    import torch
    from chatterbox.tts import ChatterboxTTS

    model = ChatterboxTTS.from_pretrained(device="cuda")
    prompt = None
    if sample:  # optional: your own reference voice
        prompt = tempfile.NamedTemporaryFile(suffix=".wav", delete=False).name
        open(prompt, "wb").write(sample)
    out = []
    for n, text in enumerate(texts):
        words = len(text.split())
        for attempt in range(2):
            torch.manual_seed(100 * n + attempt + 10000 * settings.get("seed", 0))
            wav = model.generate(text, audio_prompt_path=prompt, exaggeration=settings.get("exaggeration", 0.6),
                                 cfg_weight=settings.get("cfg_weight", 0.45), temperature=settings.get("temperature", 0.8))
            seconds = wav.shape[-1] / model.sr
            if words / 5.0 <= seconds <= words / 1.2 + 1.0:  # a normal speaking pace
                break
        buf = io.BytesIO()
        sf.write(buf, wav.squeeze(0).cpu().numpy(), model.sr, format="WAV")
        out.append(buf.getvalue())
    cache.commit()
    return out


IMAGE_GPU = ["L40S", "A100-40GB", "A100-80GB", "L4"]  # ~21 GB of weights: on a 24 GB card it offloads to CPU


@app.function(image=video_image, gpu=IMAGE_GPU, cpu=4, memory=49152, volumes={"/cache": cache}, timeout=30 * 60)
def make_images(prompts: list, seeds: list, width: int = 1088, height: int = 1920, steps: int = 9) -> list:
    """One JPEG per prompt, 9:16. Z-Image-Turbo needs no guidance (guidance_scale 0)."""
    import io

    import torch
    from diffusers import ZImagePipeline

    pipe = ZImagePipeline.from_pretrained("Tongyi-MAI/Z-Image-Turbo", torch_dtype=torch.bfloat16)
    if torch.cuda.get_device_properties(0).total_memory > 40e9:
        pipe.to("cuda")
    else:
        pipe.enable_model_cpu_offload()
    cache.commit()
    out = []
    for prompt, seed in zip(prompts, seeds):
        img = pipe(prompt=prompt, width=width, height=height, num_inference_steps=steps, guidance_scale=0.0,
                   generator=torch.Generator("cuda").manual_seed(seed)).images[0]
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "JPEG", quality=92)
        out.append(buf.getvalue())
    return out
