#!/usr/bin/env python3
"""Serve Ollama's /api/chat on localhost and answer it with the Anthropic API.

    anthropic_shim.py PORT_FILE

Lets `hint` itself run against a hosted Claude model, so the comparison in
compare_models.py uses hint's own prompt, worked example, cleaning and
filtering for every model. Binds to a free port on 127.0.0.1 and writes the
port number to PORT_FILE.

Each request's system message becomes the API's system prompt, the other
messages are passed on, the request's model is the API model, and its
num_predict (hint sends 120) becomes max_tokens. Thinking is off and effort
low. The reply's text comes back as an Ollama reply; an API error comes back
as an Ollama-style error, so hint prints it.

The key is read from ANTHROPIC_API_KEY only, and never printed.
ANTHROPIC_BASE_URL replaces https://api.anthropic.com (for testing).
"""
import http.server
import json
import os
import sys
import urllib.error
import urllib.request

KEY = os.environ.get("ANTHROPIC_API_KEY", "").strip()
URL = os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com").rstrip("/") + "/v1/messages"
VERSION = "2026-10-21"


def to_anthropic(req):
    """An Ollama /api/chat body as an Anthropic Messages body."""
    system = "\n".join(m["content"] for m in req.get("messages", []) if m.get("role") == "system")
    msgs = [{"role": m["role"], "content": m["content"]}
            for m in req.get("messages", []) if m.get("role") in ("user", "assistant")]
    body = {"model": req.get("model", ""),
            "max_tokens": int(req.get("options", {}).get("num_predict", 200)),
            "thinking": {"type": "disabled"},
            "output_config": {"effort": "low"},
            "messages": msgs}
    if system:
        body["system"] = system
    return body


def text_of(resp):
    return "".join(b.get("text", "") for b in resp.get("content", []) if b.get("type") == "text")


class Handler(http.server.BaseHTTPRequestHandler):
    def reply(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.path != "/api/chat":
            return self.reply(404, {"error": "not found"})
        if not KEY:
            return self.reply(500, {"error": "ANTHROPIC_API_KEY is not set"})
        req = urllib.request.Request(URL, data=json.dumps(to_anthropic(json.loads(raw))).encode(),
                                     headers={"Content-Type": "application/json", "x-api-key": KEY,
                                              "anthropic-version": VERSION})
        try:
            resp = json.load(urllib.request.urlopen(req, timeout=120))
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors="replace").replace(KEY, "<key>")[:300]
            return self.reply(500, {"error": "Anthropic API HTTP %d: %s" % (e.code, msg)})
        except (urllib.error.URLError, OSError) as e:
            return self.reply(500, {"error": "Anthropic API: %s" % e})
        self.reply(200, {"message": {"role": "assistant", "content": text_of(resp)}, "done": True})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    with open(sys.argv[1] + ".tmp", "w") as f:
        f.write(str(server.server_address[1]))
    os.replace(sys.argv[1] + ".tmp", sys.argv[1])
    server.serve_forever()
