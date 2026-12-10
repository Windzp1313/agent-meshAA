"""Restore a requested project default after the matching native reply."""
from hashlib import sha256

from ..security import validate_conversation_id
from ..storage import (
    CONVS_FILE, PROJECTS_FILE, StateLock, load_api_session, load_json_file,
    save_api_session, save_json_file,
)


def _project_defaults(record):
    project = load_json_file(PROJECTS_FILE).get(record["project_key"], {})
    member = next((m for m in project.get("collaborators", [])
                   if m.get("type") == "claude_desktop" and m.get("id") == record["collaborator_id"]), None)
    if member is None:
        raise ValueError("The desktop collaborator is no longer in the project.")
    return {k: member.get(k, "") for k in ("model", "thinking_level")}


def request_project_restore(cid):
    with StateLock():
        rec = load_json_file(CONVS_FILE).get(cid, {})
        session = load_api_session(cid)
        if rec.get("provider") != "claude_desktop" or session.get("status") != "waiting_relay":
            raise ValueError("The desktop turn is no longer pending.")
        session["restore_after_reply"] = {
            "step": len(session["turns"]) - 1,
            "defaults": _project_defaults(rec),
        }
        save_api_session(cid, session)


def prepare_restore(cid, selected, previous):
    with StateLock():
        session = load_api_session(cid)
        step = len(session.get("turns") or []) - 1
        receipt = session.get("desktop_receipt") or {}
        if step >= 0 and receipt.get("token") and receipt.get("step") == step:
            # Keep the observed picker and a digest to identify the chat after the one-use receipt is consumed.
            session["desktop_last_dispatch"] = {
                "step": step, "previous": previous, "selected": selected,
                "receipt_digest": sha256(receipt["token"].encode("ascii")).hexdigest(),
            }
        job = session.get("restore_after_reply")
        if not job or job["step"] != step:
            if session.get("desktop_last_dispatch", {}).get("step") == step and step >= 0:
                save_api_session(cid, session)
            return
        defaults = {k: v or previous.get(k, "") for k, v in job["defaults"].items()}
        if not defaults["model"] or not receipt.get("token") or receipt.get("step") != job["step"]:
            raise ValueError("Cannot establish the original settings and desktop turn.")
        job.update(defaults=defaults, selected=selected, token=receipt["token"], status="waiting")
        save_api_session(cid, session)


def finish_restore(cid):
    # The reply connector and wait_reply may both observe completion.
    with StateLock():
        session = load_api_session(cid)
        job = session.get("restore_after_reply")
        if (not job or session.get("status") != "completed"
                or len(session["turns"]) != job["step"] + 2):
            return {}
        if job.get("status") != "waiting":
            return {"desktop_restore_status": job.get("status", "unverified"),
                    "desktop_restore_note": job.get("note", "")}
        job["status"] = "restoring"
        save_api_session(cid, session)
    from .claude_settings import restore_settings
    record = load_json_file(CONVS_FILE).get(cid, {})
    if record.get("desktop_mode") == "code":
        from .claude_code_native import restore_code_settings
        result = restore_code_settings(session.get("desktop_prompt", ""), job["selected"], job["defaults"],
                                       workspace=record.get("workspace_path", ""))
    else:
        result = restore_settings(cid, job["token"], job["selected"], job["defaults"])
    status = "restored" if result.get("ok") else "unverified"
    note = result.get("error", "")
    with StateLock():
        session = load_api_session(cid)
        current = session.get("restore_after_reply", {})
        if current.get("token") == job["token"] and current.get("step") == job["step"]:
            current.update(status=status, note=note)
            current.pop("token", None)
            if status == "restored" and len(session["turns"]) == job["step"] + 2:
                records = load_json_file(CONVS_FILE)
                record = records.get(cid, {})
                if record.get("status") == "completed" and record.get("step_count") == len(session["turns"]):
                    record.update(job["defaults"])
                    save_json_file(CONVS_FILE, records)
            save_api_session(cid, session)
    return {"desktop_restore_status": status, "desktop_restore_note": note}


def restore_completed_defaults(conversation_id):
    """Explicit settings-only recovery; never open, submit, or edit a desktop chat."""
    cid = validate_conversation_id(conversation_id)
    with StateLock():
        record = load_json_file(CONVS_FILE).get(cid, {})
        session = load_api_session(cid)
        turns = session.get("turns") or []
        if (record.get("provider") != "claude_desktop" or record.get("status") != "completed"
                or session.get("status") != "completed" or len(turns) != record.get("step_count")
                or len(turns) < 2 or turns[-2].get("role") != "user" or turns[-1].get("role") != "assistant"
                or turns[-1].get("responder") not in ("Claude Desktop", "Claude Desktop (visible chat)", "Claude Desktop (Code)")):
            raise ValueError("需要已收到客户端回复的原 Claude 聊天。")
        step = len(turns) - 2
        job = session.get("restore_after_reply") or {}
        dispatch = session.get("desktop_last_dispatch") or {}
        dispatch = dispatch if dispatch.get("step") == step else {}
        if not dispatch and (record.get("desktop_submitted") is not True or step != 0):
            raise ValueError("缺少本轮桌面发送记录，无法核实原聊天。")
        selected = dispatch.get("selected") or {k: session.get(k, "") for k in ("model", "thinking_level")}
        defaults = job.get("defaults") if job.get("step") == step else None
        defaults = defaults or _project_defaults(record)
        defaults = {k: v or dispatch.get("previous", {}).get(k, "") for k, v in defaults.items()}
        if not selected.get("model") or not defaults.get("model"):
            raise ValueError("无法确定发送时或要恢复的模型。")
    from .claude_settings import restore_completed_settings
    if record.get("desktop_mode") == "code":
        from .claude_code_native import restore_code_settings
        result = restore_code_settings(session.get("desktop_prompt", ""), selected, defaults,
                                       workspace=record.get("workspace_path", ""))
    else:
        result = restore_completed_settings(cid, dispatch.get("receipt_digest", ""), turns[-2]["content"],
                                            turns[-1]["content"], selected, defaults)
    if not result.get("ok"):
        return {"ok": False, "desktop_restore_status": "unverified", "desktop_restore_note": result.get("error", "")}
    with StateLock():
        records = load_json_file(CONVS_FILE)
        record = records.get(cid, {})
        session = load_api_session(cid)
        if record.get("status") != "completed" or session.get("turns") != turns:
            raise ValueError("聊天已变化，未改动保存的会话设置。")
        record.update(defaults)
        session["restore_after_reply"] = {"step": step, "status": "restored", "defaults": defaults}
        save_json_file(CONVS_FILE, records)
        save_api_session(cid, session)
    return {"ok": True, "desktop_restore_status": "restored",
            "desktop_previous_settings": result["previous"], "desktop_selected_settings": result["selected"]}
