"""One-use receipts for answers returned from an external desktop chat."""
from __future__ import annotations

from hashlib import sha256
import hmac
import secrets

from ..security import validate_conversation_id
from ..storage import CONVS_FILE, StateLock, load_api_session, load_json_file, save_api_session


def native_marker(conversation_id: str, token: str) -> str:
    """Public correlation label; its digest cannot authorize a callback."""
    cid = validate_conversation_id(conversation_id)
    digest = sha256(token.encode("ascii")).hexdigest()
    return f"[mesh:{cid}:{digest[:24]}]"


def reply_anchor(conversation_id: str, mode: str) -> str:
    cid = validate_conversation_id(conversation_id)
    return f"[mesh:{cid}:" if mode == "native" else f"conversation_id={cid} and receipt="


def with_reply_request(conversation_id: str, prompt: str) -> str:
    cid = validate_conversation_id(conversation_id)
    with StateLock():
        rec = load_json_file(CONVS_FILE).get(cid, {})
        sess = load_api_session(cid)
        turns = sess.get("turns") or []
        if (rec.get("provider") != "claude_desktop" or sess.get("status") != "waiting_relay"
                or not turns or turns[-1].get("role") != "user" or turns[-1].get("content") != prompt):
            raise ValueError("This desktop turn is no longer pending.")
        step = len(turns) - 1
        receipt = sess.get("desktop_receipt") or {}
        if receipt.get("step") != step:
            mode = rec.get("desktop_reply_mode", sess.get("last_reply_mode", "native"))
            if mode not in {"native", "mcp"}:
                raise ValueError("Unknown desktop reply mode.")
            receipt = {"step": step, "token": secrets.token_urlsafe(24), "mode": mode}
            sess["desktop_receipt"] = receipt
            save_api_session(cid, sess)
    # A pending receipt from a previous release predates 'mode' and already has a callback draft.
    if receipt.get("mode", "mcp") == "native":
        return prompt + "\n\n" + native_marker(cid, receipt["token"])
    return (prompt + "\n\n[Agent Mesh] Answer normally in this chat. If the local "
            "return_desktop_reply tool is available, also return your final answer with "
            f"conversation_id={cid} and receipt={receipt['token']}. Do not include the receipt in the answer.")


def valid_receipt(sess: dict, token: str, *, native_read: bool = False) -> bool:
    receipt = sess.get("desktop_receipt") or {}
    if receipt.get("mode") == "native" and not native_read:
        return False
    expected = receipt.get("token")
    return (isinstance(token, str) and token.isascii() and isinstance(expected, str)
            and receipt.get("step") == len(sess.get("turns") or []) - 1
            and hmac.compare_digest(token, expected))
