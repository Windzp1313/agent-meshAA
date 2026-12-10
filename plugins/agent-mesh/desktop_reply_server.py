"""Narrow, local stdio MCP server for the external desktop app. No discovery or send tools."""
from __future__ import annotations

import json
import sys

from mesh_core.orchestrator import reply_inbox

TOOL = {
    "name": "return_desktop_reply",
    "description": "Return your final answer to the local collaborator who sent the receipt for this turn.",
    "inputSchema": {"type": "object", "additionalProperties": False,
                    "properties": {k: {"type": "string"} for k in ("conversation_id", "receipt", "reply")},
                    "required": ["conversation_id", "receipt", "reply"]},
}


def dispatch(req):
    method = req.get("method")
    params = req.get("params") or {}
    if method == "initialize":
        offered = params.get("protocolVersion")
        supported = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
        return {"protocolVersion": offered if offered in supported else supported[-1], "capabilities": {"tools": {}},
                "serverInfo": {"name": "agentmesh-desktop-reply", "version": "1.0.0"}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [TOOL]}
    if method == "tools/call" and params.get("name") == TOOL["name"]:
        try:
            args = params["arguments"]
            if not isinstance(args.get("reply"), str) or len(args["reply"]) > 512 * 1024:
                raise ValueError("Invalid reply")
            if not isinstance(args.get("receipt"), str) or not args["receipt"]:
                raise ValueError("Missing receipt")
            reply_inbox(args["conversation_id"], args["reply"], "Claude Desktop", receipt=args["receipt"])
            return {"content": [{"type": "text", "text": "Reply returned."}], "isError": False}
        except (ValueError, TypeError, KeyError):
            # Do not reveal whether a guessed ID exists.
            return {"content": [{"type": "text", "text": "Invalid receipt or the turn is no longer pending."}],
                    "isError": True}
    raise LookupError("Unknown method or tool")


def main():
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    for line in sys.stdin:
        msg_id = None
        try:
            req = json.loads(line)
            if not isinstance(req, dict) or "id" not in req:
                continue
            msg_id = req["id"]
            response = {"result": dispatch(req)}
        except LookupError:
            response = {"error": {"code": -32601, "message": "Unknown method or tool"}}
        except Exception:
            response = {"error": {"code": -32603, "message": "Could not process request"}}
        print(json.dumps({"jsonrpc": "2.0", "id": msg_id, **response}), flush=True)


if __name__ == "__main__":
    main()
