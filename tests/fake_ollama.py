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
        base = {"why_trending": "test", "original_angle": "the science of their brains", "format": "why-does",
                "evidence_titles": ["Octopus opens a jar #shorts"]}
        return {"candidates": [
            {**base, "topic": "Why do cats purr?", "demand": 9, "competition": 9, "main_subject": "Thin topic",
             "search_keywords": ["Cat"]},
            {**base, "topic": "Octopus intelligence", "demand": "8", "competition": 3, "main_subject": "Octopus",
             "search_keywords": ["Cephalopod intelligence", "Octopus"]},
            {"topic": "", "search_keywords": []}]}
    if "Shorts strategist" in system:
        return {"formats": [{"name": "why-does", "why_it_works": "curiosity", "example_titles": ["Why do..."]}],
                "hook_patterns": [{"pattern": "contradiction", "example": "Everything you know about X is wrong"}],
                "ideal_seconds": 90, "recurring_subjects": ["animals"], "avoid": ["slow intros"]}
    if "encyclopedia articles that directly help" in system:  # relevance filter: drop the off-topic film
        titles = re.findall(r"^- (.+?): ", user, re.M)
        return {"relevant": [t for t in titles if "(film)" not in t]}
    if "researcher" in system:
        titles = re.findall(r"### SOURCE: (.+)", user)
        facts = [{"fact": f"Fact {i} from {t}", "source": t} for i, t in enumerate(titles * 4)]
        facts.append({"fact": "invented fact", "source": "Not A Real Source"})
        steps = [{"step": f"Step {i}", "source": titles[0]} for i in range(3)] + [{"step": "made up", "source": "Nope"}]
        return {"answer": "Because of hemocyanin.", "explanation_steps": steps, "facts": facts,
                "best_hook_fact": "Octopuses have three hearts", "angle": "biology"}
    if "strict YouTube Shorts editor" in system:
        return {"score": 9, "is_a_list_of_facts": False, "problems": [], "fix": ""}
    if "teach one thing clearly" in system:
        State.script_calls += 1
        if State.script_calls == 1:  # first answer too short: the agent must ask for a rewrite
            return {"title": "Short", "segments": [{"text": "Too short.", "search_terms": ["x"]}], "description": "d"}
        return {"title": "Octopus Facts: Three Hearts and Blue Blood", "description": "Three hearts, blue blood, smart arms.",
                "hook_candidates": [{"hook": "An octopus has three hearts and blue blood.", "mechanism": "specific"},
                                    {"hook": "Octopuses think with their arms.", "mechanism": "curiosity"}],
                "chosen_hook": "An octopus has three hearts and blue blood.", "primary_keyword": "octopus facts",
                "hook_text": "Three hearts. Blue blood. Why?",
                "tags": ["#octopus", "ocean", "Octopus Facts", "science facts"],
                "segments": [{"text": t, "search_terms": s, "scene": f"3D shot of {s[0]}",
                              "on_screen": "" if i == 0 else f"Key point {i} of this explainer video",
                              "image": 0 if i == 2 else (99 if i == 3 else None)}
                             for i, (t, s) in enumerate(SEGMENTS)]}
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
