"""One-use receipts for answers returned from an external desktop chat."""
from __future__ import annotations

import hmac
import secrets

from ..security import validate_conversation_id
from ..storage import CONVS_FILE, StateLock, load_api_session, load_json_file, save_api_session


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
            receipt = {"step": step, "token": secrets.token_urlsafe(24)}
            sess["desktop_receipt"] = receipt
            save_api_session(cid, sess)
    return (prompt + "\n\n[Agent Mesh] Answer normally in this chat. If the local "
            "return_desktop_reply tool is available, also return your final answer with "
            f"conversation_id={cid} and receipt={receipt['token']}. Do not include the receipt in the answer.")


def valid_receipt(sess: dict, token: str) -> bool:
    receipt = sess.get("desktop_receipt") or {}
    expected = receipt.get("token")
    return (isinstance(token, str) and token.isascii() and isinstance(expected, str)
            and receipt.get("step") == len(sess.get("turns") or []) - 1
            and hmac.compare_digest(token, expected))
