"""A canned OpenAI Responses API for running codex-exec without a real model.

`python3 fake_responses.py PORT SCENARIO`: each POST /v1/responses is answered with the scenario's
next reply, as server-sent events; a compaction request (its last user message holds Codex's
compaction prompt) gets the scenario's compaction reply. Every request is appended to
requests.jsonl beside this file, for reading what Codex sent.
"""

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).parent


def created(rid):
    return {"type": "response.created", "response": {"id": rid}}


def completed(rid, tokens=0):
    usage = {"input_tokens": tokens, "input_tokens_details": None, "output_tokens": 0,
             "output_tokens_details": None, "total_tokens": tokens}
    return {"type": "response.completed", "response": {"id": rid, "usage": usage}}


def message(text):
    return {"type": "response.output_item.done", "item": {
        "type": "message", "role": "assistant", "id": "msg_1",
        "content": [{"type": "output_text", "text": text}]}}


def shell(call_id, command):
    return {"type": "response.output_item.done", "item": {
        "type": "function_call", "call_id": call_id, "name": "exec_command",
        "arguments": json.dumps({"cmd": command})}}


def patch(call_id, text):
    return {"type": "response.output_item.done", "item": {
        "type": "custom_tool_call", "call_id": call_id, "name": "apply_patch", "input": text}}


def turn(rid, *items, tokens=0):
    return {"events": [created(rid), *items, completed(rid, tokens)]}


def cut(rid, *items):
    """A stream that ends before `response.completed`: Codex retries it."""
    return {"events": [created(rid), *items]}


GREETING = "*** Begin Patch\n*** Add File: greeting.txt\n+hello from codex\n*** End Patch"
FUZZY = """*** Begin Patch
*** Update File: shop.py
@@ def total(items):
-for item in items:
-    if item.taxable:
-        amount += item.price * TAX
+for item in items:
+    if item.taxable:
+        amount += item.price * TAX
+    amount += item.shipping
*** End Patch"""

SCENARIOS = {
    # A command run, a file added, an answer.
    "basic": {"turns": [
        turn("r1", shell("c1", "ls")),
        turn("r2", patch("c2", GREETING)),
        turn("r3", message("Listed the files and added greeting.txt.")),
    ]},
    # The first stream breaks off twice before completing; the request is retried and settles.
    "retry": {"turns": [
        cut("r1"),
        cut("r2"),
        turn("r3", message("Answered after two dropped streams.")),
    ]},
    # A command matching the exec policy's forbidden prefix (rules/default.rules) is refused.
    "forbidden": {"turns": [
        turn("r1", shell("c1", "rm -rf build")),
        turn("r2", message("The policy forbids removing build/.")),
    ]},
    # The model's patch is indented one level too shallow; apply_patch's last-resort pass, which
    # ignores leading whitespace, still finds the lines and writes the shallow ones back.
    "fuzzy": {"turns": [
        turn("r1", patch("c1", FUZZY)),
        turn("r2", message("Added shipping to the total.")),
    ]},
    # The turn's usage passes the auto-compaction limit; the compaction request is answered
    # with no assistant message at all, as in openai/codex#57608.
    "compaction": {"turns": [
        turn("r1", shell("c1", "ls"), tokens=400000),
        turn("r2", message("Done after compaction.")),
    ], "compaction": turn("rc")},
}


class Handler(BaseHTTPRequestHandler):
    scenario = None
    turns = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        body = json.dumps({"data": [], "models": []}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("content-length") or 0)
        raw = self.rfile.read(length)
        try:
            request = json.loads(raw or b"{}")
        except ValueError:
            request = {}
        with (HERE / "requests.jsonl").open("a") as log:
            log.write(json.dumps({"path": self.path, "request": request}) + "\n")
        if not self.path.endswith("/responses"):
            self.send_response(404)
            self.end_headers()
            return
        if is_compaction(request):
            reply = Handler.scenario.get("compaction") or turn("rc", message("Summary: continue the task."))
        elif Handler.turns:
            reply = Handler.turns.pop(0)
        else:
            reply = turn("rz", message("Nothing left to do."))
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        for event in reply["events"]:
            self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())
        self.wfile.flush()


def is_compaction(request):
    for item in reversed(request.get("input") or []):
        if item.get("role") == "user":
            text = json.dumps(item.get("content"))
            return "CONTEXT CHECKPOINT COMPACTION" in text
    return False


if __name__ == "__main__":
    port, name = int(sys.argv[1]), sys.argv[2]
    Handler.scenario = SCENARIOS[name]
    Handler.turns = list(Handler.scenario["turns"])
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"fake responses on {port}: {name}", flush=True)
    server.serve_forever()
