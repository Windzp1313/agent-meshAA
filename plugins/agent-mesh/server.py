#!/usr/bin/env python3
"""
Agent Mesh MCP Server (v1.0.0)
Speaks newline-delimited JSON-RPC 2.0 over UTF-8 stdin/stdout with zero external dependencies.
Dispatches tool calls concurrently on a thread pool so long-running wait calls never block
UI interactions, inbox replies, or task cancellation.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import sys
import threading
from pathlib import Path
from typing import Any

# Ensure sibling mesh_core package is importable regardless of current working directory
sys.path.insert(0, str(Path(__file__).resolve().parent))
from mesh_core import efforts
import mesh_core as engine  # noqa: E402

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "agent-mesh", "version": engine.VERSION}

ACTIVE_PROJECT_DIR: str = ""
_STDOUT_LOCK = threading.Lock()


def resolve_text_input(text: str | None, file_path: str | None, label: str) -> str:
    if text and text.strip():
        return text.strip()
    if file_path and file_path.strip():
        safe_path = engine.resolve_safe_project_file(
            file_path=file_path.strip(),
            active_project_dir=ACTIVE_PROJECT_DIR,
            label=label,
        )
        content = safe_path.read_text(encoding="utf-8", errors="replace").strip()
        if not content:
            raise RuntimeError(f"{label}_file is empty: {safe_path.name}")
        return content
    raise RuntimeError(f"Provide either '{label}' or '{label}_file'.")


TOOLS: list[dict[str, Any]] = [
    {
        "name": "mesh_list_efforts",
        "description": "List detected and user-configured thinking levels by model. An explicit desktop refresh may open its model picker.",
        "inputSchema": {"type": "object", "required": ["provider"], "properties": {
            "provider": {"type": "string", "enum": list(efforts.PROVIDERS)},
            "refresh": {"type": "boolean"},
            "desktop_mode": {"type": "string", "enum": ["code", "chat"]}
        }, "additionalProperties": False},
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "mesh_save_efforts",
        "description": "Save per-model effort options. Empty levels resets automatic discovery.",
        "inputSchema": {"type": "object", "required": ["provider", "model", "levels"], "properties": {
            "provider": {"type": "string", "enum": list(efforts.PROVIDERS)},
            "model": {"type": "string"},
            "desktop_mode": {"type": "string", "enum": ["code", "chat"]},
            "levels": {"type": "object", "additionalProperties": {"type": "string"}}
        }, "additionalProperties": False},
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "mesh_health",
        "description": "Check Agent Mesh engine status, active workspace directory, Codex and optional Antigravity connectivity, pending relay inbox count, and counts of configured projects and models.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "mesh_list_projects",
        "description": "List all configured collaboration projects and every AI collaborator attached to each project (API models, Codex, desktop assistant instances, and Antigravity).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "mesh_discover_projects",
        "description": "Discover local workspace projects, Codex projects and models, available desktop assistant profiles, and optional Antigravity projects for the panel UI.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "refresh": {"type": "boolean", "description": "Set true to rescan all sources bypassing cache."},
            },
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "mesh_save_project",
        "description": "Create or update a collaboration project with a primary controller profile and one or more selected AI collaborators.",
        "inputSchema": {
            "type": "object",
            "required": ["key", "collaborators"],
            "properties": {
                "key": {"type": "string", "description": "Unique project key."},
                "display_name": {"type": "string", "description": "Friendly display name."},
                "workspace_path": {"type": "string", "description": "Workspace folder path."},
                "controller": {"type": "object", "description": "Optional primary controller metadata."},
                "collaborators": {
                    "type": "array",
                    "description": "List of collaborator entries (openai_compat, codex, antigravity, or desktop assistant profile).",
                    "items": {"type": "object"},
                },
            },
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "mesh_bind_project",
        "description": "Quickly bind a project key to an Antigravity project UUID.",
        "inputSchema": {
            "type": "object",
            "required": ["key", "project_id"],
            "properties": {
                "key": {"type": "string", "description": "Short project identifier."},
                "project_id": {"type": "string", "description": "Target Antigravity project UUID."},
                "display_name": {"type": "string", "description": "Optional friendly project name."},
                "workspace_path": {"type": "string", "description": "Optional workspace folder path."},
                "default_model": {"type": "string", "description": "Optional default model tier or ID."},
            },
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "mesh_unbind_project",
        "description": "Remove a saved collaboration project by its key.",
        "inputSchema": {
            "type": "object",
            "required": ["key"],
            "properties": {
                "key": {"type": "string", "description": "Project key to remove."},
            },
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "mesh_list_models",
        "description": "List saved reusable API model configurations (without exposing secret keys).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "mesh_save_model",
        "description": "Create or update a reusable API model configuration with HTTPS or local loopback base URL, model ID, thinking level, and optional API key.",
        "inputSchema": {
            "type": "object",
            "required": ["api_base", "model_id"],
            "properties": {
                "key": {"type": "string", "description": "Optional unique model key."},
                "name": {"type": "string", "description": "Friendly model display name."},
                "api_base": {"type": "string", "description": "API base URL (https:// or http://127.0.0.1 / localhost)."},
                "model_id": {"type": "string", "description": "Model identifier sent to the API."},
                "api_key": {"type": "string", "description": "Optional API key (leave empty when editing to keep existing key)."},
                "thinking_level": {
                    "type": "string",
                    "description": "Reasoning or thinking effort level.",
                },
                "system_prompt": {"type": "string", "description": "Optional default system instructions."},
            },
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "mesh_delete_model",
        "description": "Delete a saved API model configuration by key.",
        "inputSchema": {
            "type": "object",
            "required": ["key"],
            "properties": {
                "key": {"type": "string", "description": "Model key to remove."},
            },
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "mesh_create_conversation",
        "description": "Start a conversation with a project collaborator. Desktop targets can open an app and may require confirmation. For a short native desktop question set wait_seconds=20 to collect its reply here. Call mesh_wait_reply only if still pending. If the original draft was verified unsent, retry with mesh_retry_desktop_draft instead of creating another conversation. Use 'target' to choose a specific collaborator when a project has multiple AI members.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Concise task prompt (use prompt_file for prompts longer than 3000 bytes)."},
                "wait_seconds": {"type": "integer", "minimum": 0, "maximum": 25, "description": "Collect a confirmed native desktop reply in this call. Use 20 for short questions. Omit or use 0 for parallel dispatch."},
                "prompt_file": {"type": "string", "description": "Relative path inside the active workspace folder to a UTF-8 file containing a longer prompt (max 512 KiB)."},
                "title": {"type": "string", "description": "Short task conversation title."},
                "project": {"type": "string", "description": "Optional project key. Omit to auto-match the active project directory."},
                "target": {"type": "string", "description": "Optional collaborator selector when a project has multiple collaborators (e.g. 'codex', model name/key, 'antigravity', or '#2')."},
                "project_id": {"type": "string", "description": "Optional explicit Antigravity project UUID override."},
                "thinking_level": {"type": "string", "description": "Initial effort. See mesh_list_efforts."},
                "desktop_mode": {"type": "string", "enum": ["code","chat"], "description": "External desktop collaborator only. Code works in the selected project folder. Chat is for ordinary questions. Omit to use the saved mode."},
                "desktop_reply_mode": {"type": "string", "enum": ["native","mcp"], "description": "Default native reads the completed response. Use mcp only when explicitly requested for Chat."},
                "restore_after_reply": {"type": "boolean", "description": "For desktop collaborators, restore defaults after the reply. Defaults to true when this call overrides model or effort. Pass false only to keep the override."},
                "model": {"type": "string", "description": "Optional model override."},
                "profile": {"type": "string", "description": "Optional profile name."},
            },
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "mesh_send_message",
        "description": "Send a follow-up message to an existing conversation ID. For a short native desktop follow-up set wait_seconds=20. If still pending, call mesh_wait_reply with after_step=previous_step_index.",
        "inputSchema": {
            "type": "object",
            "required": ["conversation_id"],
            "properties": {
                "conversation_id": {"type": "string", "description": "Target conversation UUID."},
                "message": {"type": "string", "description": "Follow-up message text (use message_file for messages longer than 3000 bytes)."},
                "wait_seconds": {"type": "integer", "minimum": 0, "maximum": 25, "description": "Collect a confirmed native desktop reply in this call. Use 20 for short questions. Omit or use 0 for parallel dispatch."},
                "message_file": {"type": "string", "description": "Relative path inside the active workspace folder to a UTF-8 file containing a longer message (max 512 KiB)."},
                "model": {"type": "string", "description": "Optional model on the same provider. Desktop targets verify selections in the native composer."},
                "thinking_level": {"type": "string", "description": "Override reasoning effort for the next turn."},
                "restore_after_reply": {"type": "boolean", "description": "For desktop collaborators, defaults to true for a one-turn override. Pass false only if requested."},
                "scope": {"type": "string", "enum": ["turn", "conversation"], "description": "Default turn. Use conversation only when asked to change later turns too."},
                "title": {"type": "string", "description": "Optional short message title."},
            },
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "mesh_restore_desktop_defaults",
        "description": "Restore model and effort in a verified completed desktop chat. This action never sends a message. Use it if a requested restore was missed.",
        "inputSchema": {"type": "object", "required": ["conversation_id"], "additionalProperties": False,
                        "properties": {"conversation_id": {"type": "string"}}},
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "mesh_wait_reply",
        "description": "Wait for the latest reply on a conversation. Returns when the turn completes, pauses for approval or relay, is cancelled, or reaches timeout_seconds. If should_poll is false, report instruction and do not wait again until the desktop state changes.",
        "inputSchema": {
            "type": "object",
            "required": ["conversation_id"],
            "properties": {
                "conversation_id": {"type": "string", "description": "Target conversation UUID."},
                "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 120, "description": "Max seconds to wait before returning current progress (default 25)."},
                "after_step": {"type": "integer", "description": "Optional step index from previous_step_index to wait for a newer turn."},
            },
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "mesh_cancel_conversation",
        "description": "Cancel a currently running background conversation task and terminate its active worker process or request.",
        "inputSchema": {
            "type": "object",
            "required": ["conversation_id"],
            "properties": {
                "conversation_id": {"type": "string", "description": "Target conversation UUID to cancel."},
            },
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "mesh_get_history",
        "description": "Read full recent turns, reasoning, execution status, and latest reply of a conversation.",
        "inputSchema": {
            "type": "object",
            "required": ["conversation_id"],
            "properties": {
                "conversation_id": {"type": "string", "description": "Target conversation UUID."},
                "last_n": {"type": "integer", "minimum": 1, "maximum": 100, "description": "Number of recent turns to return (default 30)."},
            },
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "mesh_list_conversations",
        "description": "List collaboration conversations with optional project, date (YYYY-MM-DD), collaborator, search query, and pagination (default 10 per page).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "description": "Optional project key filter."},
                "date": {"type": "string", "description": "Optional date filter in YYYY-MM-DD format."},
                "collaborator": {"type": "string", "description": "Optional collaborator ID, type, or model filter."},
                "q": {"type": "string", "description": "Optional keyword search across titles and previews."},
                "page": {"type": "integer", "minimum": 1, "description": "Page number starting at 1."},
                "page_size": {"type": "integer", "minimum": 1, "maximum": 100, "description": "Items per page (default 10)."},
            },
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "mesh_bind_desktop_chat",
        "description": "Bind a local session to the real desktop chat link copied by the user.",
        "inputSchema": {"type": "object", "required": ["conversation_id", "url"], "additionalProperties": False,
                        "properties": {"conversation_id": {"type": "string"}, "url": {"type": "string"}}},
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "mesh_retry_desktop_draft",
        "description": "Retry one pending desktop relay draft in its visible composer. Requires auto-send. Never opens a chat or repeats an uncertain submission.",
        "inputSchema": {"type": "object", "required": ["conversation_id"], "additionalProperties": False,
                        "properties": {"conversation_id": {"type": "string"},
                                       "expected_step": {"type": "integer", "minimum": 0},
                                       "restore_after_reply": {"type": "boolean", "description": "Restore project model and effort after the reply."}}},
    },
    {
        "name": "mesh_open_desktop_chat",
        "description": "Reopen a desktop chat or its pending draft without resending the message.",
        "inputSchema": {"type": "object", "required": ["conversation_id"], "additionalProperties": False,
                        "properties": {"conversation_id": {"type": "string"}}},
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "mesh_panel_inbox",
        "description": "List pending replies for the local collaboration panel.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "mesh_panel_reply",
        "description": "Return a reply from the panel for the exact pending turn.",
        "inputSchema": {"type": "object", "required": ["conversation_id", "reply", "expected_step"],
                        "additionalProperties": False, "properties": {
                            "conversation_id": {"type": "string"}, "reply": {"type": "string"},
                            "expected_step": {"type": "integer", "minimum": 0}}},
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "mesh_check_inbox",
        "description": "Check pending collaboration invitations waiting for a desktop assistant profile to pick up and reply.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "account": {"type": "string", "description": "Optional instance number or label filter (e.g. '#2')."},
            },
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "mesh_reply_inbox",
        "description": "Submit a reply to a pending collaboration invitation conversation so the requesting assistant receives the answer.",
        "inputSchema": {
            "type": "object",
            "required": ["conversation_id", "reply"],
            "properties": {
                "conversation_id": {"type": "string", "description": "Pending invitation conversation UUID."},
                "reply": {"type": "string", "description": "Reply content to send back."},
                "responder": {"type": "string", "description": "Optional responder label."},
            },
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
]


def _desktop_wait_seconds(args):
    seconds = args.get("wait_seconds", 0)
    if type(seconds) is not int or not 0 <= seconds <= 25:
        raise ValueError("wait_seconds must be an integer from 0 to 25.")
    return seconds


def _collect_desktop_reply(dispatch, seconds):
    code_sent = (dispatch.get("provider") == "claude_desktop" and dispatch.get("desktop_mode") == "code"
                 and dispatch.get("sent") is True)
    codex_sent = (dispatch.get("provider") == "codex_desktop"
                  and dispatch.get("desktop_delivery") in ("submitted", "queued"))
    if not seconds or not (code_sent or codex_sent):
        return dispatch
    cid = dispatch["conversation_id"]
    previous = dispatch["previous_step_index"]
    try:
        result = engine.wait_reply(cid, timeout_seconds=seconds, after_step=previous)
    except Exception:
        # A read error after dispatch must not invite a second send.
        return {**dispatch, "done": False, "instruction": "已提交。请用原会话 ID 查询本轮回复，不要重发。"}
    if result.get("done") and result.get("last_step_index", -1) > previous + 2:
        return {**dispatch, "done": False, "should_poll": False,
                "instruction": "会话已出现后续消息。请查看本轮的历史记录，不要重发。"}
    output = {**dispatch, **result}
    if result.get("done"):
        output["instruction"] = "本轮已结束。请使用返回的状态、回复和设置恢复结果。"
    return output


def handle_tool_call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "mesh_health":
        return engine.get_health(ACTIVE_PROJECT_DIR)

    if name == "mesh_list_projects":
        return engine.list_projects(ACTIVE_PROJECT_DIR)

    if name == "mesh_discover_projects":
        return engine.discover_resources(
            force_refresh=bool(args.get("refresh")),
            active_project_dir=ACTIVE_PROJECT_DIR,
        )

    if name == "mesh_save_project":
        return engine.save_project(args, active_project_dir=ACTIVE_PROJECT_DIR)

    if name == "mesh_bind_project":
        return engine.save_project(
            {
                "key": args["key"],
                "project_id": args["project_id"],
                "display_name": args.get("display_name") or args["key"],
                "workspace_path": args.get("workspace_path") or ACTIVE_PROJECT_DIR,
                "default_model": args.get("default_model") or "",
            },
            active_project_dir=ACTIVE_PROJECT_DIR,
        )

    if name == "mesh_unbind_project":
        return engine.delete_project(str(args["key"]))

    if name == "mesh_list_efforts":
        provider = args["provider"]
        models = efforts.catalog(provider, args.get("refresh", False), desktop_mode=args.get("desktop_mode"))
        labels = efforts.ag_labels() if provider == "antigravity" else {}
        if provider == "codex_desktop":
            labels = efforts.codex_desktop_labels()
        return {"ok": True, "models": models, "labels": labels, "suggested": efforts.SUGGESTED[provider]}
    if name == "mesh_save_efforts":
        return efforts.save_options(args["provider"], args["model"], args["levels"], desktop_mode=args.get("desktop_mode"))

    if name == "mesh_list_models":
        return engine.list_models()

    if name == "mesh_save_model":
        return engine.save_model(args)

    if name == "mesh_delete_model":
        return engine.delete_model(str(args["key"]))

    if name == "mesh_create_conversation":
        prompt = resolve_text_input(args.get("prompt"), args.get("prompt_file"), "prompt")
        seconds = _desktop_wait_seconds(args)
        result = engine.create_conversation(
            prompt=prompt,
            title=args.get("title"),
            project=args.get("project"),
            target=args.get("target"),
            project_id=args.get("project_id"),
            project_dir=ACTIVE_PROJECT_DIR or None,
            model=args.get("model"),
            profile=args.get("profile"),
            thinking_level=args.get("thinking_level"),
            desktop_mode=args.get("desktop_mode"), desktop_reply_mode=args.get("desktop_reply_mode"),
            restore_after_reply=args.get("restore_after_reply"),
        )
        return _collect_desktop_reply(result, seconds)

    if name == "mesh_send_message":
        conv_id = engine.validate_conversation_id(str(args["conversation_id"]))
        message = resolve_text_input(args.get("message"), args.get("message_file"), "message")
        seconds = _desktop_wait_seconds(args)
        result = engine.send_message(
            conversation_id=conv_id,
            message=message,
            model=args.get("model"), thinking_level=args.get("thinking_level"), scope=args.get("scope", "turn"),
            restore_after_reply=args.get("restore_after_reply"),
            title=args.get("title"),
            project_dir=ACTIVE_PROJECT_DIR or None,
        )
        return _collect_desktop_reply(result, seconds)

    if name == "mesh_restore_desktop_defaults":
        return engine.restore_desktop_defaults(args["conversation_id"])

    if name == "mesh_wait_reply":
        return engine.wait_reply(
            conversation_id=engine.validate_conversation_id(str(args["conversation_id"])),
            timeout_seconds=int(args.get("timeout_seconds", 25)),
            after_step=int(args.get("after_step", -1)),
        )

    if name == "mesh_cancel_conversation":
        return engine.cancel_conversation(
            conversation_id=engine.validate_conversation_id(str(args["conversation_id"])),
        )

    if name == "mesh_get_history":
        return engine.get_history(
            conversation_id=engine.validate_conversation_id(str(args["conversation_id"])),
            last_n=int(args.get("last_n", 30)),
        )

    if name == "mesh_list_conversations":
        return engine.list_conversations(
            project=args.get("project"),
            date=args.get("date"),
            collaborator=args.get("collaborator"),
            q=args.get("q"),
            page=int(args.get("page", 1)),
            page_size=int(args.get("page_size", 10)),
        )

    if name == "mesh_bind_desktop_chat":
        return engine.desktop_chat_action(args["conversation_id"], str(args["url"]))
    if name == "mesh_retry_desktop_draft":
        return engine.retry_desktop_draft(args["conversation_id"], args.get("restore_after_reply") is True,
                                          args.get("expected_step"))
    if name == "mesh_open_desktop_chat":
        return engine.desktop_chat_action(args["conversation_id"])
    if name == "mesh_panel_inbox":
        return engine.check_inbox(include_desktop=True)
    if name == "mesh_panel_reply":
        return engine.reply_inbox(args["conversation_id"], args["reply"], "panel",
                                  panel=True, expected_step=int(args["expected_step"]))
    if name == "mesh_check_inbox":
        return engine.check_inbox(account=args.get("account"))

    if name == "mesh_reply_inbox":
        return engine.reply_inbox(
            conversation_id=engine.validate_conversation_id(str(args["conversation_id"])),
            reply_text=str(args["reply"]),
            responder=str(args.get("responder") or ""),
        )

    raise RuntimeError(f"Unknown tool: {name}")


def send_json(obj: dict[str, Any]) -> None:
    line = json.dumps(obj, ensure_ascii=False) + "\n"
    with _STDOUT_LOCK:
        sys.stdout.write(line)
        sys.stdout.flush()


def _execute_tool_call(req_id: Any, tool_name: str, tool_args: dict[str, Any]) -> None:
    try:
        result = handle_tool_call(tool_name, tool_args)
        send_json(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, indent=2)}],
                    "isError": False,
                },
            }
        )
    except Exception as exc:
        send_json(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Error: {exc}"}],
                    "isError": True,
                },
            }
        )


def handle_request(msg: dict[str, Any], executor: concurrent.futures.ThreadPoolExecutor) -> None:
    req_id = msg.get("id")
    method = msg.get("method", "")
    params = msg.get("params") or {}

    if req_id is None:
        return

    if method == "initialize":
        send_json(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": params.get("protocolVersion", PROTOCOL_VERSION),
                    "capabilities": {"tools": {}},
                    "serverInfo": SERVER_INFO,
                },
            }
        )
        return

    if method == "ping":
        send_json({"jsonrpc": "2.0", "id": req_id, "result": {}})
        return

    if method == "tools/list":
        send_json({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}})
        return

    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        tool_args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        executor.submit(_execute_tool_call, req_id, tool_name, tool_args)
        return

    send_json(
        {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
    )


def main() -> None:
    global ACTIVE_PROJECT_DIR
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--project-dir", default="")
    known, _ = parser.parse_known_args()
    ACTIVE_PROJECT_DIR = known.project_dir.strip()
    if ACTIVE_PROJECT_DIR == "${PROJECT_DIR}":
        ACTIVE_PROJECT_DIR = ""

    engine.ensure_dirs()

    with concurrent.futures.ThreadPoolExecutor(max_workers=16, thread_name_prefix="mesh-rpc") as executor:
        for raw in sys.stdin:
            raw = raw.strip()
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError as exc:
                sys.stderr.write(f"Invalid JSON-RPC input: {exc}\n")
                sys.stderr.flush()
                continue
            if isinstance(msg, dict):
                handle_request(msg, executor)


if __name__ == "__main__":
    main()
