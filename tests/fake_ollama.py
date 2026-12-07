"""Stand-in for Ollama's /api/chat used in tests. Returns canned JSON per agent."""
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

SEGMENTS = [
    ("An octopus has three hearts and blue blood.", ["octopus underwater"]),
    ("Two hearts pump blood to the gills, and one pumps it to the rest of the body.", ["coral reef"]),
    ("Their blood is blue because it uses a copper based protein called hemocyanin.", ["blue ocean water"]),
    ("Most of an octopus's neurons are not in its head at all, but spread through its arms.", ["octopus arms"]),
    ("That means each arm can taste, touch and react almost on its own.", ["sea creature closeup"]),
    ("Octopuses can change colour and texture in a fraction of a second to vanish against rocks.", ["underwater rocks"]),
    ("They have been seen opening jars, escaping tanks and using coconut shells as portable shelters.", ["coconut shell beach"]),
    ("Which octopus fact surprised you most? Tell me in the comments and watch it again.", ["ocean sunset"]),
]


class State:
    script_calls = 0


def reply(system: str, user: str) -> dict:
    if "trend analyst" in system:
        return {"topic": "Octopus intelligence", "why_trending": "test", "approx_total_views": 1,
                "original_angle": "the science of their brains", "search_keywords": ["Octopus", "Cephalopod intelligence"],
                "evidence_titles": ["Octopus opens a jar #shorts"]}
    if "fact researcher" in system:
        titles = re.findall(r"### SOURCE: (.+)", user)
        facts = [{"fact": f"Fact {i} from {t}", "source": t} for i, t in enumerate(titles * 4)]
        facts.append({"fact": "invented fact", "source": "Not A Real Source"})
        return {"facts": facts, "best_hook_fact": "Octopuses have three hearts", "angle": "biology"}
    if "Shorts narration" in system:
        State.script_calls += 1
        if State.script_calls == 1:  # first answer too short: the agent must ask for a rewrite
            return {"title": "Short", "segments": [{"text": "Too short.", "search_terms": ["x"]}], "description": "d"}
        return {"title": "Octopus Facts: Three Hearts and Blue Blood", "description": "Three hearts, blue blood, smart arms.",
                "hook_candidates": [{"hook": "An octopus has three hearts and blue blood.", "mechanism": "specific"},
                                    {"hook": "Octopuses think with their arms.", "mechanism": "curiosity"}],
                "chosen_hook": "An octopus has three hearts and blue blood.", "primary_keyword": "octopus facts",
                "hook_text": "Three hearts. Blue blood. Why?",
                "tags": ["#octopus", "ocean", "Octopus Facts", "science facts"],
                "segments": [{"text": t, "search_terms": s, "scene": f"3D shot of {s[0]}"} for t, s in SEGMENTS]}
    return {}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        msgs = body.get("messages")  # /api/generate with keep_alive=0 (unload) has none
        content = json.dumps(reply(msgs[0]["content"], msgs[1]["content"]) if msgs else {})
        data = json.dumps({"message": {"role": "assistant", "content": content}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


def start() -> str:
    State.script_calls = 0
    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_port}"
