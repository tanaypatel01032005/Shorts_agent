"""End-to-end run: real Wikipedia, real MoneyPrinterTurbo render, fake LLM, a tiny random Wan model
on CPU for the 3D agent, 3D stills for every line and no stock-footage key, a Kokoro-style local voice
(the sandbox cannot reach Edge TTS), and "n" at the upload prompt.
Needs MoneyPrinterTurbo on :8080 and tests/fake_tts.py on :8880.

    python -m tests.e2e_local
"""
import builtins
import os
import sys
from pathlib import Path

import run
from tests import fake_ollama, tiny_wan


cfg_path = Path("runs/e2e-config.toml")
cfg_path.parent.mkdir(exist_ok=True)
TINY = tiny_wan.build(Path("runs/tinywan").resolve()).replace("\\", "/")
cfg_path.write_text(f"""
[llm]
ollama_url = "{fake_ollama.start()}"
model = "test"
[trend]
youtube_api_key = ""
queries = []
[script]
target_words = 110
[animate]
enabled = true
allow_cpu = true
model = "{TINY}"
width = 32
height = 64
frames = 9
steps = 2
max_clips = 2
still_width = 32
still_height = 64
still_steps = 2
[visuals]
[sound]
voice = "kokoro:af_heart"
[render]
hook_font_file = "{os.environ.get('HOOK_FONT', '')}"
mpt_url = "http://127.0.0.1:8080"
max_seconds = 60
[youtube_upload]
privacy = "private"
""")

builtins.input = lambda prompt: (print(prompt + "n"), "n")[1]
sys.argv = ["run.py", "--topic", "Octopus intelligence", "--config", str(cfg_path)]
run.main()
