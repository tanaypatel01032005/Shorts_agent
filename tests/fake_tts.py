"""Test-only stand-in for an OpenAI-compatible Kokoro server: speaks with ffmpeg's flite voice.

    python -m tests.fake_tts 8880
"""
import json
import subprocess
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self._send(json.dumps({"voices": ["af_heart"]}).encode(), "application/json")

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        with tempfile.TemporaryDirectory() as d:
            txt, out = Path(d) / "t.txt", Path(d) / "o.mp3"
            txt.write_text(body["input"])
            subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", f"flite=textfile={txt}",
                            "-ar", "24000", str(out)], check=True)
            self._send(out.read_bytes(), "audio/mpeg")

    def _send(self, data, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


HTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
