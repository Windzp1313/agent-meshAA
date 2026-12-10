"""Exercise the actual installed Codex CLI against a loopback Responses API."""

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from time import time
from unittest.mock import Mock, patch

p = pathlib.Path.cwd()
sys.path.insert(0, str(p / "plugins/agent-mesh"))


class Responses(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_error(404)

    def do_POST(self):
        b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.captured.append((self.path, b.get("model"), (b.get("reasoning") or {}).get("effort")))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        rid = "resp_" + uuid.uuid4().hex
        mid = "msg_" + uuid.uuid4().hex
        item = {
            "id": mid,
            "type": "message",
            "role": "assistant",
            "status": "completed",
            "content": [{"type": "output_text", "text": "OK", "annotations": []}],
        }
        response = {
            "id": rid,
            "object": "response",
            "created_at": int(time()),
            "status": "in_progress",
            "model": b.get("model"),
            "output": [],
        }
        events = [
            {"type": "response.created", "response": response},
            {
                "type": "response.output_item.added",
                "output_index": 0,
                "item": dict(item, status="in_progress", content=[]),
            },
            {
                "type": "response.output_text.delta",
                "item_id": mid,
                "output_index": 0,
                "content_index": 0,
                "delta": "OK",
            },
            {"type": "response.output_item.done", "output_index": 0, "item": item},
            {
                "type": "response.completed",
                "response": dict(
                    response,
                    status="completed",
                    output=[item],
                    usage={"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
                ),
            },
        ]
        for seq, event in enumerate(events):
            event["sequence_number"] = seq
            self.wfile.write(("event: " + event["type"] + "\ndata: " + json.dumps(event) + "\n\n").encode())
        self.wfile.flush()


with tempfile.TemporaryDirectory() as d:
    root = pathlib.Path(d)
    home = root / "codex"
    home.mkdir()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Responses)
    srv.captured = []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    os.environ.update(
        CODEX_HOME=str(home),
        AGENT_MESH_STATE_DIR=str(root / "mesh"),
        HTTP_PROXY="http://127.0.0.1:9",
        HTTPS_PROXY="http://127.0.0.1:9",
        NO_PROXY="127.0.0.1,localhost",
        OPENAI_API_KEY="test-only",
    )
    (home / "config.toml").write_text(
        f'model_provider = "test"\nmodel = "gpt-6.2-astra"\n[model_providers.test]\nname = "loopback"\nbase_url = "http://127.0.0.1:{srv.server_port}/v1"\nwire_api = "responses"\nsupports_websockets = false\nrequires_openai_auth = false\n',
        encoding="utf-8",
    )
    from mesh_core.discovery import resolve_codex_cli
    from mesh_core.providers.codex import _run_codex_via_app_server

    h = Mock()
    h.cancel_event = threading.Event()
    try:
        tid = ""
        requested = []
        original_popen = subprocess.Popen

        def recording_popen(*args, **kwargs):
            proc = original_popen(*args, **kwargs)
            write = proc.stdin.write

            def record(line):
                message = json.loads(line)
                if message.get("method") == "turn/start":
                    requested.append((message["params"]["model"], message["params"]["effort"]))
                return write(line)

            proc.stdin.write = record
            return proc

        for model, effort in [("gpt-6.2-astra", "max"), ("gpt-6.2-sol", "low"), ("gpt-6.2-sol", "ultra")]:
            with patch.object(subprocess, "Popen", side_effect=recording_popen):
                ok, newtid, reply, _, error = _run_codex_via_app_server(
                    resolve_codex_cli(), d, "Reply OK", tid, model, effort, "read-only", h, timeout=20
                )
            print(
                "ok",
                ok,
                "same thread",
                not tid or tid == newtid,
                "reply",
                reply[:50],
                "error",
                str(error)[:450],
                flush=True,
            )
            assert ok and newtid and (not tid or newtid == tid) and not error and reply == "OK"
            tid = newtid
        print("Captured only on loopback:", srv.captured)
        assert requested == [("gpt-6.2-astra", "max"), ("gpt-6.2-sol", "low"), ("gpt-6.2-sol", "ultra")]
        assert [(m, e) for _, m, e in srv.captured][:2] == requested[:2]
        assert len(srv.captured) == 3 and srv.captured[2][1] == requested[2][0]
        print("Model and effort received by the real app-server:", requested)
    finally:
        srv.shutdown()
        srv.server_close()
