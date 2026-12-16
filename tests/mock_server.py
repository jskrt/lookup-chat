# SPDX-License-Identifier: MIT
"""A local stand-in for the OpenAI and Anthropic APIs, used by the tests.

OpenAI-style:  GET /v1/models, POST /v1/chat/completions (streaming)
Anthropic:     GET /anthropic/v1/models, POST /anthropic/v1/messages (streaming)

The reply echoes what the server received, so tests can check the request shape.
Requests are recorded in server.requests. The key "bad-key" gets a 401.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODELS = ["gpt-test-mini", "gpt-test-large", "text-embedding-test", "whisper-test"]
ANTHROPIC_MODELS = ["claude-test-haiku", "claude-test-sonnet"]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _sse(self, events):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for e in events:
            data = e if isinstance(e, str) else json.dumps(e)
            self.wfile.write(f"data: {data}\n\n".encode())
            self.wfile.flush()

    def _authorized(self, anthropic):
        key = self.headers.get("x-api-key") if anthropic else \
            (self.headers.get("Authorization") or "").removeprefix("Bearer ")
        if key == "bad-key":
            if anthropic:
                self._json(401, {"type": "error", "error": {"type": "authentication_error",
                                                            "message": "invalid x-api-key"}})
            else:
                self._json(401, {"error": {"message": "Incorrect API key provided"}})
            return False
        return True

    def do_GET(self):
        anthropic = self.path.startswith("/anthropic/")
        if not self._authorized(anthropic):
            return
        ids = ANTHROPIC_MODELS if anthropic else MODELS
        self._json(200, {"data": [{"id": i} for i in ids]})

    def do_POST(self):
        try:
            self._post()
        except (BrokenPipeError, ConnectionResetError):
            pass  # the client stopped reading (a cancelled request)

    def _post(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        anthropic = self.path.startswith("/anthropic/")
        headers = {k.lower(): v for k, v in self.headers.items()}
        self.server.requests.append({"path": self.path, "headers": headers, "body": body})
        if not self._authorized(anthropic):
            return
        last = body["messages"][-1]
        content = last["content"]
        n_images = 0
        if isinstance(content, list):
            n_images = sum(1 for p in content if p.get("type") in ("image", "image_url"))
            content = " ".join(p.get("text", "") for p in content if p.get("type") == "text")
        reply = f"[{body['model']}] {len(body['messages'])} messages, {n_images} images: {content}"
        if content == "think":  # a reasoning model that inlines its thinking
            pieces = ["<thi", "nk>hmm, let me", " see</think>", "Answer", " here"]
        elif content == "slow":
            pieces = [f"word{i} " for i in range(200)]
        else:
            pieces = [reply[i:i + 7] for i in range(0, len(reply), 7)]
        if anthropic:
            ok = (self.headers.get("anthropic-version") and body.get("system") and body.get("max_tokens"))
            if not ok:
                self._json(400, {"type": "error", "error": {"message": "bad request shape"}})
                return
            events = [{"type": "message_start"}] + \
                     [{"type": "content_block_delta", "delta": {"type": "text_delta", "text": p}} for p in pieces] + \
                     [{"type": "message_stop"}]
        else:
            events = [{"choices": [{"delta": {"content": p}}]} for p in pieces] + ["[DONE]"]
        if content == "slow":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            import time
            for e in events:
                self.wfile.write(f"data: {json.dumps(e) if not isinstance(e, str) else e}\n\n".encode())
                self.wfile.flush()
                time.sleep(0.02)
            return
        self._sse(events)


def start():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.requests = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.url = f"http://127.0.0.1:{server.server_address[1]}"
    return server
