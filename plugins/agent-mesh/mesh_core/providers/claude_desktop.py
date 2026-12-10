"""Hand off ordinary chats to the official Claude Desktop URI handler.

https://support.claude.com/en/articles/14729294-open-claude-desktop-with-a-link
The handler can prefill a new chat, or navigate to a known chat. Neither sends
a message or gives the caller a transcript.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import uuid
from typing import Any
from urllib.parse import quote, urlencode
from pathlib import Path

from ..security import validate_conversation_id
from ..storage import (
    CONVS_FILE,
    TURN_EVENT,
    StateLock,
    load_api_session,
    load_json_file,
    save_api_session,
    save_json_file,
    utc_now,
)
from .base import ProviderAdapter, ProviderMeta
from .claude_restore import prepare_restore, request_project_restore
from .claude_settings import apply_settings
from .desktop_composer import fill_claude_followup, submit_visible_draft
from .desktop_receipt import with_reply_request

NEW_CODE = "claude://code/new"
NEW_CHAT = "claude://claude.ai/new"
CHAT_PREFIX = "claude://claude.ai/chat/"
PRIVATE_CHAT = re.compile(r"(?:https|claude)://claude\.ai/chat/([0-9a-fA-F-]{36})/?\Z")


def _option(source, key, accepted, default):
    value = source.get(key, default)
    if value not in accepted:
        raise ValueError(f"Invalid {key}.")
    return value


def _chat_link(value: str) -> str:
    match = PRIVATE_CHAT.fullmatch(value.strip())
    if not match:
        raise ValueError(
            "Use the private https://claude.ai/chat/<UUID> link, not a public share link."
        )
    return CHAT_PREFIX + validate_conversation_id(match.group(1)).lower()


def bind_desktop_chat(conversation_id: str, url: str) -> dict[str, Any]:
    cid = validate_conversation_id(conversation_id)
    link = _chat_link(url)
    with StateLock():
        convs = load_json_file(CONVS_FILE)
        rec = convs.get(cid)
        if not rec or rec.get("provider") != "claude_desktop":
            raise ValueError("This conversation does not belong to Claude Desktop.")
        if rec.get("desktop_mode") == "code":
            raise ValueError("A Code session is matched by its project and marked turn. Chat links cannot bind it.")
        if rec.get("desktop_url") and rec["desktop_url"] != link:
            raise ValueError(
                "This conversation is already bound to a different Claude chat."
            )
        rec.update(desktop_url=link, updated_at=utc_now())
        save_json_file(CONVS_FILE, convs)
    return {"ok": True, "conversation_id": cid, "desktop_url": link}


def _launch(link: str) -> None:
    # Construct links locally, then ask the OS to open its registered handler.
    if sys.platform == "win32":
        os.startfile(link)
    else:
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        subprocess.run([opener, link], check=True, timeout=10, capture_output=True)


def open_desktop_chat(
    rec: dict[str, Any], *, _dispatch: bool = False, _visible_retry: bool = False
) -> dict[str, Any]:
    """Opening again never triggers submission. Only a configured dispatch may send."""
    if rec.get("provider") != "claude_desktop":
        raise ValueError("Expected a Claude Desktop conversation.")
    cid = validate_conversation_id(rec["conversation_id"])
    with StateLock():
        session = load_api_session(cid)
    turns = session.get("turns") or []
    pending = bool(
        turns
        and turns[-1]["role"] == "user"
        and session.get("status") == "waiting_relay"
    )
    prompt = with_reply_request(cid, turns[-1]["content"]) if pending else ""
    code = rec.get("desktop_mode") == "code"
    workspace = rec.get("workspace_path", "")
    previous_draft = session.get("previous_desktop_prompt", "")
    if code and not Path(workspace).is_absolute():
        raise ValueError("Code 模式需要项目的绝对工作目录。")
    if pending and code:
        with StateLock():
            current = load_api_session(cid)
            if current.get("turns") != turns or current.get("status") != "waiting_relay":
                raise ValueError("The pending desktop turn changed.")
            if current.get("desktop_prompt") != prompt:
                current["desktop_prompt"] = prompt
                save_api_session(cid, current)
    expected = str(session.get("model") or "")
    effort = str(session.get("thinking_level") or "")
    result = {"ok": True, "desktop_opened": False, "prefilled": False, "sent": False,
              "desktop_settings_applied": False}
    if not _dispatch and prompt:
        result["desktop_draft"] = prompt
    bound = None if code else rec.get("desktop_url")
    if _visible_retry:
        link = None
        result["prefilled"] = True  # The picker must verify the complete visible draft.
        instruction = "仅重试当前可见的原草稿。"
    elif bound:
        link = _chat_link(bound)
        instruction = "已请求打开原聊天。如有待发送消息，请从插件复制完整草稿，在客户端粘贴并发送。"
    elif _dispatch and pending and len(turns) > 1:
        # Some desktop profiles have no private chat URL. Only a visible transcript
        # containing this earlier dispatch's unique marker may receive a follow-up.
        link = None
        instruction = "请切回原来的 Claude 聊天，从插件复制完整草稿并发送。"
    elif not pending or len(turns) != 1 or rec.get("desktop_submitted"):
        result["instruction"] = ("请从 Claude Desktop 的 Code 历史中打开原项目会话。" if code else
                                 "请回到原来的 Claude 桌面聊天。可绑定该聊天的私人链接，或从插件复制完整草稿再手动粘贴。")
        return result
    else:
        link = NEW_CODE + "?" + urlencode({"folder": workspace}) if code else NEW_CHAT
        # Never let Claude's 14k-character limit or Windows' encoded command-line
        # length silently change a longer message.
        candidate = (link + "&q=" if code else NEW_CHAT + "?q=") + quote(prompt, safe="")
        if len(prompt) < 14000 and (sys.platform != "win32" or len(candidate) < 30000):
            link = candidate
            result["prefilled"] = True
        instruction = (
            "已请求打开草稿。在 Claude Desktop 选择模型并发送。"
            if result["prefilled"]
            else "消息较长，已请求打开空白聊天。请从插件复制完整草稿，在客户端粘贴并发送。"
        )
    try:
        if link:
            _launch(link)
    except (OSError, subprocess.SubprocessError):
        return {
            **result,
            "ok": False,
            "prefilled": False,
            "instruction": "系统未能打开 Claude Desktop。请手动打开客户端，从插件复制完整草稿；草稿仍保留。",
        }
    result["desktop_opened"] = bool(link)
    if _dispatch and pending:
        if len(turns) > 1 and not _visible_retry:
            # Fill the uniquely identified original chat first, without sending.
            # Both the picker and the send guard must later match this exact draft.
            if code:
                from .claude_code_native import fill_code_followup
                result["prefilled"] = bool(previous_draft and fill_code_followup(prompt, previous_draft, workspace=workspace))
            else:
                from .desktop_receipt import reply_anchor
                anchor = reply_anchor(cid, session.get("previous_reply_mode", "mcp"))
                action = fill_claude_followup(prompt, anchor, False, "")
                result["prefilled"] = action == "draft"
            result["desktop_opened"] = bool(link) or result["prefilled"]
            if result["prefilled"]:
                instruction = "已在原 Claude 聊天中填入追问。"
        if result["prefilled"]:
            selected_model, selected_effort = expected, effort
            if expected or effort or rec.get("desktop_auto_send") is True:
                if code:
                    from .claude_code_native import apply_code_settings
                    choice = apply_code_settings(prompt, expected, effort, session.get("require_previous"),
                                                 workspace=workspace, anchor=previous_draft)
                else:
                    choice = apply_settings(prompt, expected, effort, session.get("require_previous"))
                if not choice.get("ok"):
                    detail = choice.get("error") or "无法核实所选模型或思考等级。"
                    result["instruction"] = f"草稿尚未发送。{detail}"
                    return result
                selected = choice["selected"]
                selected_model, selected_effort = selected["model"], selected["thinking_level"]
                result.update(desktop_settings_applied=True, desktop_previous_settings=choice["previous"],
                              desktop_selected_settings=selected)
                instruction = f"已在 Claude Desktop 选择 {selected_model} {selected_effort}。"
            if rec.get("desktop_auto_send") is True:
                prepare_restore(cid, selected, choice["previous"])
                with StateLock():
                    records = load_json_file(CONVS_FILE)
                    item = records.get(cid, {})
                    current = load_api_session(cid)
                    phase = "retry_preparing" if _visible_retry else "preparing"
                    still_pending = (item.get("desktop_delivery_phase") == phase
                                     and item.get("status") == "waiting_relay"
                                     and item.get("desktop_auto_send") is True
                                     and item.get("desktop_submitted") is False
                                     and current.get("status") == "waiting_relay"
                                     and current.get("turns") == turns)
                    if still_pending:
                        # A timeout or a crash after this point must never enable a second send.
                        item["desktop_delivery_phase"] = "invoking"
                        save_json_file(CONVS_FILE, records)
                if code:
                    from .claude_code_native import submit_code_draft
                    sent = still_pending and submit_code_draft(prompt, selected, workspace=workspace, anchor=previous_draft)
                else:
                    sent = still_pending and submit_visible_draft("claude", prompt, expected_model=selected_model,
                                                                 expected_effort=selected_effort)
                if sent:
                    result["sent"] = True
                    instruction += " 已通过客户端发送，等待回传。"
                else:
                    instruction += " 未能核实完整草稿、发送按钮或当前设置，插件没有确认发送。"
            else:
                instruction += " 请在客户端确认并发送。"
    result["instruction"] = instruction
    return result


def _finish_delivery(cid, step_count, handoff):
    with StateLock():
        records = load_json_file(CONVS_FILE)
        rec = records.get(cid, {})
        phase = rec.get("desktop_delivery_phase")
        if (rec.get("status") != "waiting_relay" or rec.get("step_count") != step_count
                or phase not in {"preparing", "retry_preparing", "invoking"}):
            return
        if handoff["sent"]:
            phase = "submitted"
        elif phase == "invoking":
            phase = "uncertain"
        else:
            phase = "ready"
        rec.update(desktop_delivery_phase=phase, desktop_submitted=bool(handoff["sent"]), updated_at=utc_now(),
                   desktop_note=handoff.get("instruction", ""))
        save_json_file(CONVS_FILE, records)


def can_retry_desktop_draft(rec):
    phase = rec.get("desktop_delivery_phase")
    # Older picker failures returned before the Send helper was called.
    legacy_picker_failure = phase is None and str(rec.get("desktop_note", "")).startswith("草稿尚未发送。")
    return (rec.get("provider") == "claude_desktop" and rec.get("status") == "waiting_relay"
            and rec.get("desktop_auto_send") is True and rec.get("desktop_submitted") is False
            and (phase == "ready" or legacy_picker_failure))


def retry_desktop_draft(conversation_id: str, restore_after_reply: bool = False,
                        expected_step: int | None = None) -> dict[str, Any]:
    cid = validate_conversation_id(conversation_id)
    with StateLock():
        records = load_json_file(CONVS_FILE)
        rec = records.get(cid, {})
        session = load_api_session(cid)
        turns = session.get("turns") or []
        if (rec.get("provider") != "claude_desktop" or rec.get("status") != "waiting_relay"
                or session.get("status") != "waiting_relay" or not turns
                or turns[-1].get("role") != "user" or len(turns) != rec.get("step_count")):
            raise ValueError("这条 Claude Desktop 会话没有可重试的待发草稿。")
        if rec.get("desktop_auto_send") is not True:
            raise ValueError("此会话未开启自动发送。")
        if expected_step is not None and expected_step != len(turns) - 1:
            raise ValueError("待发草稿已改变，请刷新后核对。")
        if not can_retry_desktop_draft(rec):
            raise ValueError("无法确认可以重试。请核对原聊天，避免重复发送。")
        rec["desktop_delivery_phase"] = "retry_preparing"
        save_json_file(CONVS_FILE, records)
    try:
        if restore_after_reply:
            request_project_restore(cid)
        handoff = open_desktop_chat(rec, _dispatch=True, _visible_retry=True)
    except Exception:
        # Mark a failure after invocation as uncertain even when the helper raised.
        _finish_delivery(cid, len(turns), {"sent": False, "instruction": "重试中断，请检查原聊天。"})
        raise
    _finish_delivery(cid, len(turns), handoff)
    return {**handoff, "conversation_id": cid}


def _queue(
    rec: dict[str, Any],
    prompt: str,
    *,
    new: bool,
) -> dict[str, Any]:
    cid = validate_conversation_id(rec["conversation_id"])
    now = utc_now()
    with StateLock():
        convs = load_json_file(CONVS_FILE)
        item = rec if new else convs.get(cid)
        if not item or item.get("provider") != "claude_desktop":
            raise ValueError("Expected a Claude Desktop conversation.")
        if not new and item.get("status") == "waiting_relay":
            raise ValueError("上一条消息仍待回传。请先在插件登记客户端的回复。")
        sess = load_api_session(cid)
        turns = sess.setdefault("turns", [])
        previous_step = len(turns) - 1
        sess["previous_desktop_prompt"] = sess.pop("desktop_prompt", "")
        sess["previous_reply_mode"] = sess.get("last_reply_mode", "mcp")
        sess["last_reply_mode"] = rec.get("desktop_reply_mode", "native")
        turns.append(
            {
                "role": "user",
                "content": prompt,
                "created_at": now,
                "step_index": len(turns),
            }
        )
        sess.update(status="waiting_relay", error=None, model=rec.get("model") or "",
                    thinking_level=rec.get("thinking_level") or "",
                    require_previous=bool(rec.get("_require_desktop_previous")))
        item.update(
            status="waiting_relay",
            updated_at=now,
            last_prompt=prompt[:500],
            fully_idle=False,
            desktop_submitted=False,
            desktop_delivery_phase="preparing",
            step_count=len(turns),
        )
        convs[cid] = item
        save_api_session(cid, sess)
        save_json_file(CONVS_FILE, convs)
    with TURN_EVENT:
        TURN_EVENT.notify_all()
    try:
        if rec.get("_restore_after_reply"):
            request_project_restore(cid)
        handoff = open_desktop_chat(item, _dispatch=True)
    except Exception:
        _finish_delivery(cid, len(turns), {"sent": False, "instruction": "发送流程中断，请检查原聊天。"})
        raise
    _finish_delivery(cid, len(turns), handoff)
    return {
        **handoff,
        "desktop_mode": item.get("desktop_mode", "chat"),
        "desktop_reply_mode": item.get("desktop_reply_mode", "native"),
        "ok": True,
        "queued": True,
        "provider": "claude_desktop",
        "mode": "desktop_relay",
        "status": "waiting_relay",
        "conversation_id": cid,
        "previous_step_index": previous_step,
        "project_key": item["project_key"],
        "collaborator_id": item["collaborator_id"],
        "desktop_url": item.get("desktop_url", ""),
    }


class ClaudeDesktopAdapter(ProviderAdapter):
    meta = ProviderMeta(
        "claude_desktop", "Claude Desktop", "claude", supports_cancel=False
    )

    def clean_collaborator_input(self, raw, idx, project_workspace):
        return {
            "type": self.meta.type_id,
            "id": str(raw.get("id") or "claude-desktop"),
            "desktop_mode": _option(raw, "desktop_mode", {"code", "chat"}, "code" if project_workspace else "chat"),
            "desktop_reply_mode": _option(raw, "desktop_reply_mode", {"native", "mcp"}, "native"),
            "model": str(raw.get("model") or "").strip(),
            "thinking_level": str(raw.get("thinking_level") or "").strip().lower(),
            "desktop_auto_send": raw.get("desktop_auto_send") is True,
            "label": str(raw.get("label") or "Claude Desktop").strip()
            or "Claude Desktop",
        }

    def normalize_collaborator(self, raw, project_workspace, models_map, instances):
        return self.clean_collaborator_input(raw, 0, project_workspace)

    def start_conversation(
        self, proj, collab, prompt, title, project_dir, model, profile
    ):
        workspace = proj.get("workspace_path") or project_dir or ""
        mode = _option(collab, "desktop_mode", {"code", "chat"}, "code" if workspace else "chat")
        if mode == "code" and collab.get("desktop_reply_mode", "native") != "native":
            raise ValueError("Code 模式使用项目会话记录回传。MCP 回传可在 Chat 模式中选择。")
        if mode == "code" and (not Path(workspace).is_absolute() or not Path(workspace).is_dir()):
            raise ValueError("Code 模式需要已存在的本机项目目录。请检查协作项目的工作目录。")
        return _queue(
            {
                "conversation_id": str(uuid.uuid4()),
                "provider": self.meta.type_id,
                "desktop_mode": mode,
                "desktop_reply_mode": _option(collab, "desktop_reply_mode", {"native", "mcp"}, "native"),
                "workspace_path": workspace if mode == "code" else "",
                "project_key": proj["key"],
                "collaborator_id": collab["id"],
                "collaborator_label": collab["label"],
                "model": model or collab.get("model") or "",
                "thinking_level": collab.get("thinking_level") or "",
                "desktop_auto_send": collab.get("desktop_auto_send") is True,
                "_restore_after_reply": bool(collab.get("_restore_after_reply")),
                "title": title or collab["label"],
                "created_at": utc_now(),
                "latest_reply_preview": "",
            },
            prompt,
            new=True,
        )

    def send_followup(self, conversation_id, rec, message, title, project_dir):
        return _queue(dict(rec, conversation_id=conversation_id), message, new=False)
