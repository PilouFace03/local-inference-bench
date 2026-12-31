#!/usr/bin/env python3
"""Faux llama-server. FAKE_MODE : normal | no_timings | oom_start | crash_long"""
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODE = os.environ.get("FAKE_MODE", "normal")
COMMIT = os.environ.get("FAKE_COMMIT", "0a9a073")
args = sys.argv[1:]

if "--version" in args:
    print(f"version: 0.8.0-dev (build 58, commit {COMMIT})\nbuilt with GNU 14 for Linux x86_64", file=sys.stderr)
    sys.exit(0)
if "--list-devices" in args:
    print("Available devices:\n" + os.environ.get("FAKE_DEVICES", "  Vulkan0: AMD Radeon (16304 MiB, 16000 MiB free)"))
    sys.exit(0)
if MODE == "oom_start":
    print("ggml_vulkan: Device memory allocation failed: ErrorOutOfDeviceMemory", flush=True)
    sys.exit(1)


def opt(name):
    return args[args.index(name) + 1]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.reply({"status": "ok"} if self.path == "/health" else {
            "build_info": f"b58-{COMMIT}", "model_path": opt("-m"), "total_slots": 1,
            "default_generation_settings": {"n_ctx": int(opt("-c"))}})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/tokenize":
            return self.reply({"tokens": body["content"].split()})
        n = len(body["messages"][0]["content"].split())
        if MODE == "crash_long" and n > 1000:
            print("terminate called after throwing std::bad_alloc", flush=True)
            os._exit(134)
        self.send_response(200)
        self.end_headers()

        def send(obj):
            self.wfile.write(b"data: " + json.dumps(obj).encode() + b"\n\n")
            self.wfile.flush()

        send({"choices": [{"delta": {"role": "assistant", "content": None}, "finish_reason": None}]})
        send({"choices": [{"delta": {"reasoning_content": "Réponse : 7"}, "finish_reason": None}]})
        for piece in ("Réponse ", ": ", "52"):
            time.sleep(0.005)
            send({"choices": [{"delta": {"content": piece}, "finish_reason": None}]})
        send({"choices": [{"delta": {}, "finish_reason": "stop"}]})
        last = {"choices": [], "usage": {"prompt_tokens": n, "completion_tokens": 4}}
        if MODE != "no_timings":
            last["timings"] = {"prompt_n": n, "prompt_per_second": 1000.0, "predicted_n": 4,
                               "predicted_per_second": 50.0, "draft_n": 10, "draft_n_accepted": 6}
        send(last)
        self.wfile.write(b"data: [DONE]\n\n")


ThreadingHTTPServer(("127.0.0.1", int(opt("--port"))), Handler).serve_forever()
