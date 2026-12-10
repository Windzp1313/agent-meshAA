"""Restore a requested project default after the matching native reply."""
from ..storage import (
    CONVS_FILE, PROJECTS_FILE, StateLock, load_api_session, load_json_file,
    save_api_session, save_json_file,
)


def request_project_restore(cid):
    with StateLock():
        rec = load_json_file(CONVS_FILE).get(cid, {})
        session = load_api_session(cid)
        if rec.get("provider") != "claude_desktop" or session.get("status") != "waiting_relay":
            raise ValueError("The desktop turn is no longer pending.")
        project = load_json_file(PROJECTS_FILE).get(rec["project_key"], {})
        member = next((m for m in project.get("collaborators", [])
                       if m.get("type") == "claude_desktop" and m["id"] == rec["collaborator_id"]), None)
        if member is None:
            raise ValueError("The desktop collaborator is no longer in the project.")
        session["restore_after_reply"] = {
            "step": len(session["turns"]) - 1,
            "defaults": {k: member.get(k, "") for k in ("model", "thinking_level")},
        }
        save_api_session(cid, session)


def prepare_restore(cid, selected, previous):
    with StateLock():
        session = load_api_session(cid)
        job = session.get("restore_after_reply")
        if not job or job["step"] != len(session["turns"]) - 1:
            return
        defaults = {k: v or previous.get(k, "") for k, v in job["defaults"].items()}
        receipt = session.get("desktop_receipt") or {}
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
