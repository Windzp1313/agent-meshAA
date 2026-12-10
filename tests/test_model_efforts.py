"""Offline regression tests; no production state or provider accounts are used."""

import contextlib
import json
import os
import sys
import tempfile
import threading
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
TEMP = tempfile.TemporaryDirectory()
os.environ["AGENT_MESH_STATE_DIR"] = str(Path(TEMP.name) / "mesh")
os.environ["CODEX_HOME"] = str(Path(TEMP.name) / "codex")
sys.path[:0] = [str(ROOT / "plugins/agent-mesh"), str(ROOT / "sidecar")]
import bridge_sidecar
import server
from mesh_core import efforts
from mesh_core import orchestrator as engine
from mesh_core.providers import antigravity, codex
from mesh_core.providers.openai_compat import OpenAICompatAdapter
from mesh_core.storage import CONVS_FILE, ensure_dirs, load_json_file, save_json_file

call = server.handle_tool_call


def tearDownModule():
    TEMP.cleanup()


@contextlib.contextmanager
def serving(http):
    worker = threading.Thread(target=http.serve_forever, daemon=True)
    worker.start()
    try:
        yield "http://127.0.0.1:" + str(http.server_port)
    finally:
        http.shutdown()
        http.server_close()
        worker.join()


class RecordingAPI(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append(body)
        if body.get("reasoning_effort") == "rejected":
            self.send_error(422, "unsupported effort")
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"choices":[{"message":{"content":"ok"}}]}')


class ModelEfforts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ensure_dirs()
        home = Path(os.environ["CODEX_HOME"])
        home.mkdir()
        (home / "config.toml").write_text('model = "test-model"\n', encoding="utf-8")
        (home / "models_cache.json").write_text(
            json.dumps(
                {
                    "models": [
                        {
                            "slug": "test-model",
                            "default_reasoning_level": "low",
                            "supported_reasoning_levels": [{"effort": level} for level in ("low", "ultra")],
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )

    def test_discovered_levels_and_custom_reset(self):
        provider, model = "codex", "test-model"

        def available():
            return call("mesh_list_efforts", {"provider": provider})["models"][model]

        self.assertEqual(available(), {"low": "low", "ultra": "ultra"})
        args = {"provider": provider, "model": model, "levels": {"max": "max"}}
        call("mesh_save_efforts", args)
        self.assertEqual(available(), {"max": "max"})
        with self.assertRaisesRegex(ValueError, "Available: max"):
            efforts.resolve_effort(provider, model, "ultra")
        call("mesh_save_efforts", dict(args, levels={}))
        self.assertIn("ultra", available())

    def test_codex_turn_and_conversation_scopes(self):
        cid = str(uuid.uuid4())
        upstream = str(uuid.uuid4())
        record = {"provider": "codex", "model": "", "thinking_level": "", "codex_thread_id": upstream}
        save_json_file(CONVS_FILE, {cid: record})

        def run(**options):
            engine.send_message(cid, "test", **options)

        with patch.object(codex.threading, "Thread") as worker:
            run(thinking_level="ultra")
            self.assertEqual(worker.call_args.kwargs["args"][3:6], (upstream, "", "ultra"))
            run()
            self.assertEqual(worker.call_args.kwargs["args"][3:6], (upstream, "test-model", "low"))
            run(model="test-model", thinking_level="ultra", scope="conversation")
            run()
            self.assertEqual(worker.call_args.kwargs["args"][3:6], (upstream, "test-model", "ultra"))
            with self.assertRaisesRegex(ValueError, "unsupported effort"):
                run(thinking_level="unknown")

    def test_codex_desktop_options_exclude_hidden_and_keep_effortless_models(self):
        entries = {
            "one": {"display_name": "One", "supported_reasoning_levels": [{"effort": "max"}]},
            "private": {"visibility": "hide", "supported_reasoning_levels": [{"effort": "low"}]},
            "fast": {"visibility": "list"},
        }
        with patch.object(efforts, "_codex_entries", return_value=entries):
            data = call("mesh_list_efforts", {"provider": "codex_desktop"})
            self.assertEqual(data["models"], {"one": {"max": "max"}, "fast": {}})
            self.assertEqual(data["labels"], {"one": "One", "fast": "fast"})
            self.assertIn("private", efforts.catalog("codex"))
            call("mesh_save_efforts", {"provider":"codex_desktop", "model":"local", "levels":{"custom":"custom"}})
            self.assertEqual(efforts.resolve_effort("codex_desktop", "local", "custom"), "custom")
            self.assertNotIn("local", efforts.catalog("codex"))

    def test_one_turn_desktop_defaults_and_mid_alias(self):
        for provider in ("claude_desktop", "codex_desktop"):
            collab = {"id": "one", "type": provider, "model": "native", "thinking_level": "high"}
            adapter = engine.get_provider(provider)
            with (self.subTest(provider=provider),
                  patch.object(engine, "resolve_project_and_collaborator", return_value=({"key": "test"}, collab)),
                  patch.object(efforts, "catalog", return_value={"temporary": {"medium": "medium"}}),
                  patch.object(adapter, "start_conversation", side_effect=lambda **kw: {"ok": True}) as start):
                args = {"prompt": "test", "model": "temporary", "thinking_level": "mid"}
                result = call("mesh_create_conversation", args)
                self.assertTrue(result["restore_after_reply"])
                self.assertEqual(start.call_args.kwargs["collab"]["thinking_level"], "medium")
                self.assertTrue(start.call_args.kwargs["collab"]["_restore_after_reply"])
                self.assertFalse(call("mesh_create_conversation", dict(args, restore_after_reply=False))["restore_after_reply"])
                self.assertFalse(call("mesh_create_conversation", {"prompt": "default"})["restore_after_reply"])
        with patch.object(efforts, "catalog", return_value={"native": {"mid": "mid"}}):
            self.assertEqual(efforts.resolve_effort("codex_desktop", "native", "mid"), "mid")

    def test_desktop_followup_scopes_and_failed_selection(self):
        for provider in ("codex_desktop", "claude_desktop"):
            with self.subTest(provider=provider):
                cid = str(uuid.uuid4())
                save_json_file(CONVS_FILE, {cid: {"provider": provider, "model": "", "thinking_level": ""}})
                before = {"model": "native-model", "thinking_level": "low"}
                adapter = engine.get_provider(provider)
                with patch.object(efforts, "catalog", return_value={}), patch.object(adapter, "send_followup") as send:
                    send.return_value = {"ok": True, "desktop_settings_applied": True,
                                         "desktop_previous_settings": before}
                    engine.send_message(cid, "temporary", model="custom", thinking_level="max")
                    self.assertTrue(send.call_args.kwargs["rec"]["_require_desktop_previous"])
                    self.assertEqual(load_json_file(CONVS_FILE)[cid]["desktop_restore"], before)
                    engine.send_message(cid, "another temporary", thinking_level="high")
                    self.assertEqual(load_json_file(CONVS_FILE)[cid]["desktop_restore"], before)
                    engine.send_message(cid, "normal turn")
                    self.assertEqual(send.call_args.kwargs["rec"]["model"], "native-model")
                    self.assertEqual(send.call_args.kwargs["rec"]["thinking_level"], "low")
                    self.assertNotIn("desktop_restore", load_json_file(CONVS_FILE)[cid])
                    send.return_value = {"ok": True, "desktop_settings_applied": False}
                    engine.send_message(cid, "could not switch", model="unknown", scope="conversation")
                    self.assertEqual(load_json_file(CONVS_FILE)[cid]["model"], "")
                    send.return_value = {"ok": True, "desktop_settings_applied": True}
                    engine.send_message(cid, "keep change", model="native-model", thinking_level="high",
                                        scope="conversation")
                    engine.send_message(cid, "next")
                    self.assertEqual(send.call_args.kwargs["rec"]["thinking_level"], "high")
                    self.assertEqual(send.call_args.kwargs["rec"]["model"], "native-model")

    def test_project_api_effort_inherits_or_overrides_model(self):
        adapter = OpenAICompatAdapter()
        model = {"f": {"model_id": "model-f", "thinking_level": "high"}}
        entry = {"id": "pinned", "type": "openai_compat", "model_ref": "f"}
        for override, expected in [("", "high"), ("max", "max"), ("", "high")]:
            entry["effort_override"] = override
            saved = adapter.clean_collaborator_input(entry, 0, "")
            entry = adapter.normalize_collaborator(saved, "", model, [])
            self.assertEqual(entry["thinking_level"], expected)
            self.assertEqual(entry["id"], "pinned")
            self.assertEqual(model["f"]["thinking_level"], "high")

    def test_openai_compatible_wire_payload(self):
        http = ThreadingHTTPServer(("127.0.0.1", 0), RecordingAPI)
        http.calls = []
        with serving(http) as url:
            call(
                "mesh_save_efforts",
                {
                    "provider": "openai_compat",
                    "model": "new",
                    "levels": {"deep": "deep", "rejected": "rejected"},
                },
            )
            call(
                "mesh_save_model",
                {"key": "test", "model_id": "old", "api_base": url, "thinking_level": "low"},
            )
            collab = {
                "id": "model:test",
                "type": "openai_compat",
                "model_ref": "test",
                "model_id": "old",
                "thinking_level": "low",
            }
            with patch.object(
                engine,
                "resolve_project_and_collaborator",
                return_value=({"key": "test", "display_name": "test"}, collab),
            ):
                created = call(
                    "mesh_create_conversation", {"prompt": "one", "model": "new", "thinking_level": "deep"}
                )
            cid = created["conversation_id"]

            def wait(after=-1):
                engine.wait_reply(cid, timeout_seconds=6, after_step=after)

            def follow(**params):
                r = call("mesh_send_message", dict(conversation_id=cid, message="next", **params))
                wait(r["previous_step_index"])

            wait()
            follow(model="old", thinking_level="medium")
            follow()
            follow(model="old", thinking_level="high", scope="conversation")
            follow()
            follow(model="new", thinking_level="rejected")
            self.assertEqual(
                [(r["model"], r["reasoning_effort"]) for r in http.calls],
                [
                    ("new", "deep"),
                    ("old", "medium"),
                    ("new", "deep"),
                    ("old", "high"),
                    ("old", "high"),
                    ("new", "rejected"),
                ],
            )
            self.assertEqual(len(http.calls[4]["messages"]), 9)
            self.assertEqual(load_json_file(CONVS_FILE)[cid]["status"], "error")

    def test_antigravity_model_families_and_orchestrators(self):
        catalog = """gemini-4-carbon-medium  Gemini 4 Carbon (Medium)
gemini-4-hydrogen-xhigh  Gemini 4 Hydrogen (XHigh)
claude-opus-5-5-low  Claude Opus 5.5 (Low)
claude-sonnet-5-5-high  Claude Sonnet 5.5 (High)
gemini-pro-orchestrator-neon  Orchestrator (Neon)
gemini-pro-orchestrator  Orchestrator (Carbon)"""
        models, labels = efforts.parse_ag_models(catalog)
        self.assertEqual(labels["claude-opus-5-5"], "Claude Opus 5.5")
        self.assertEqual(models["claude-sonnet-5-5"], {"high": "claude-sonnet-5-5-high"})
        self.assertEqual(set(models["gemini-4-carbon"]), {"medium"})
        self.assertEqual(set(models["gemini-4-hydrogen"]), {"xhigh"})
        self.assertEqual(models["gemini-pro-orchestrator-neon"], {})
        self.assertEqual(labels["gemini-pro-orchestrator"], "Orchestrator (Carbon)")

    def test_antigravity_uses_real_ids_and_requires_capable_sidecar(self):
        models, _ = efforts.parse_ag_models("neon-low\tNeon (Low)\nneon-xhigh\tNeon (XHigh)\nother\tOther")
        self.assertEqual(models["neon"]["xhigh"], "neon-xhigh")
        cid = str(uuid.uuid4())
        save_json_file(
            CONVS_FILE, {cid: {"provider": "antigravity", "model": "neon", "thinking_level": "low"}}
        )
        with (
            patch.object(efforts, "ag_catalog", return_value=models),
            patch.object(antigravity, "ag_bridge_request") as bridge,
        ):
            bridge.return_value = {"ok": True}
            with self.assertRaisesRegex(RuntimeError, "restart"):
                engine.send_message(cid, "next", thinking_level="xhigh")
            bridge.side_effect = lambda method, *a, **kw: {"ok": True, "supports_followup_model": True}
            engine.send_message(cid, "next", thinking_level="xhigh")
            self.assertEqual(bridge.call_args.kwargs["body"]["model"], "neon-xhigh")
            engine.send_message(cid, "next")
            self.assertEqual(bridge.call_args.kwargs["body"]["model"], "neon-low")
            self.assertFalse(load_json_file(CONVS_FILE)[cid]["restore_model"])

    def test_sidecar_model_override_arguments(self):
        http = bridge_sidecar.SidecarServer(("127.0.0.1", 0), "test-token")
        cid = str(uuid.uuid4())
        with (
            serving(http) as url,
            patch.object(bridge_sidecar, "resolve_agentapi_cmd_prefix", return_value=["agentapi"]),
            patch.object(bridge_sidecar, "run_cmd", return_value={"ok": True}) as run,
        ):
            for body in ({"message": "test"}, {"message": "test", "model": "neon-xhigh"}):
                req = Request(
                    url + "/conversations/" + cid + "/messages",
                    data=json.dumps(body).encode(),
                    headers={"Authorization": "Bearer test-token", "Content-Type": "application/json"},
                )
                with urlopen(req, timeout=4) as res:
                    self.assertTrue(json.load(res)["ok"])
                switches = ["--as-user", "--model=neon-xhigh"] if "model" in body else []
                self.assertEqual(run.call_args.args[0], ["agentapi", "send-message", *switches, cid, "test"])
