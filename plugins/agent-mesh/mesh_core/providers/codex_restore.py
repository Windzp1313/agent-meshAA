"""Restore Codex Desktop's observed picker after the matching turn finishes."""
import json
import os
import re
import subprocess
from pathlib import Path

from ..efforts import codex_desktop_labels
from ..security import validate_conversation_id
from ..storage import (
    CONVS_FILE, PROJECTS_FILE, StateLock, load_api_session, load_json_file, save_api_session, save_json_file,
)
from .desktop_composer import _pwsh


MARKER = re.compile(r"\[mesh-[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\]")
FIELDS = ("model", "thinking_level")


def remember_restore(cid, marker, selected, previous):
    """Store the original native values before waiting for the reply."""
    if not MARKER.fullmatch(marker) or not all(selected.get(k) and previous.get(k) for k in FIELDS):
        return
    with StateLock():
        rec = load_json_file(CONVS_FILE).get(cid, {})
        if rec.get("provider") != "codex_desktop" or rec.get("desktop_turn_marker") != marker:
            return
        session = load_api_session(cid)
        project = load_json_file(PROJECTS_FILE).get(rec.get("project_key"), {})
        member = next((c for c in project.get("collaborators", []) if c.get("type") == "codex_desktop"
                       and c.get("id") == rec.get("collaborator_id")), {})
        session["codex_picker_restore"] = {
            "marker": marker, "selected": {k: selected[k] for k in FIELDS},
            "defaults": {k: member.get(k) or previous[k] for k in FIELDS}, "status": "waiting",
        }
        save_api_session(cid, session)


def _restore_picker(prompt, job):
    pwsh = _pwsh() if os.name == "nt" else None
    if pwsh:
        labels = codex_desktop_labels()
        for model in (job["selected"]["model"], job["defaults"]["model"]):
            labels.setdefault(model, model)
        request = {"prompt": prompt, "anchor": job["marker"], "expected": job["selected"],
                   "defaults": job["defaults"], "known_models": labels}
        try:
            proc = subprocess.run(
                [pwsh, "-NoProfile", "-NonInteractive", "-File", str(Path(__file__).with_name("windows_codex_restore.ps1"))],
                input=json.dumps(request), encoding="utf-8", capture_output=True, timeout=22,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode == 0:
                result = json.loads(proc.stdout)
                if isinstance(result, dict) and result.get("ok") is True and result.get("selected") == job["defaults"]:
                    return {"ok": True}
                if isinstance(result, dict) and result.get("reason") == "access_confirmation":
                    return {"ok": False, "note": "回复已收到。Codex 正在等待你选择 Ultra 与完整访问权限的组合。"
                            "请在客户端自行处理确认，然后在原聊天重试恢复，勿重发消息。"}
                if isinstance(result, dict) and result.get("reason") == "changed":
                    return {"ok": False, "note": "桌面当前选项已改变，已保留现有选择。"}
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return {"ok": False, "note": "未能在原 Codex 聊天核实模型和等级。请显示原聊天并保留空白输入框，再重试恢复。"}


def finish_restore(cid, *, retry=False):
    cid = validate_conversation_id(cid)
    with StateLock():
        rec = load_json_file(CONVS_FILE).get(cid, {})
        session = load_api_session(cid)
        job = session.get("codex_picker_restore") or {}
        marker = rec.get("desktop_turn_marker") or ""
        turns = session.get("turns", [])
        prompt = rec.get("desktop_prompt") or ""
        if not (rec.get("provider") == "codex_desktop" and rec.get("status") == "completed"
                and session.get("status") == "completed" and len(turns) >= 2 and len(turns) == rec.get("step_count")
                and turns[-1].get("role") == "assistant" and turns[-2].get("role") == "user"
                and MARKER.fullmatch(marker) and job.get("marker") == marker
                and prompt == marker + "\n" + turns[-2].get("content", "")):
            return ({"desktop_restore_status": "unverified",
                     "desktop_restore_note": "缺少当前轮次发送前的桌面设置快照，不能安全恢复。"} if retry else {})
        state = job.get("status")
        if state != "waiting" and not (retry and state == "unverified"):
            return {"desktop_restore_status": state, "desktop_restore_note": job.get("note", "")}
        job["status"] = "restoring"
        save_api_session(cid, session)
    result = _restore_picker(prompt, job)
    state = "restored" if result["ok"] else "unverified"
    with StateLock():
        records = load_json_file(CONVS_FILE)
        rec = records.get(cid, {})
        session = load_api_session(cid)
        current = session.get("codex_picker_restore") or {}
        if (rec.get("status") == "completed" and rec.get("desktop_turn_marker") == marker
                and current.get("marker") == marker and current.get("status") == "restoring"):
            current.update(status=state, note=result.get("note", ""))
            if state == "restored":
                rec.update(job["defaults"])
                rec.pop("desktop_restore", None)
                save_json_file(CONVS_FILE, records)
            save_api_session(cid, session)
    return {"desktop_restore_status": state, "desktop_restore_note": result.get("note", "")}
