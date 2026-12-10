"""Read a verified final answer from the requested local Desktop Code project."""
from __future__ import annotations

from datetime import datetime
import json
import mmap
import os
from pathlib import Path
import re

_UUID = r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}"
_MARKER = re.compile(r"\[mesh:" + _UUID + r":[a-f0-9]{24}\]\Z")
_MAX_LINE = 8 * 1024 * 1024
_MAX_REPLY = 512 * 1024
_UNKNOWN = {"status": "unverified"}


def _time(stamp):
    if not stamp:
        return None
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except (AttributeError, OverflowError, ValueError, OSError):
        return None


def _possible_files(workspace, session_id, since):
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    directory = config / "projects" / re.sub(r"[^a-zA-Z0-9]", "-", workspace)
    if not directory.is_dir() or directory.is_symlink():
        return []
    if session_id:
        return [directory / (session_id + ".jsonl")]
    # Desktop may run multiple sessions in a folder. Never guess from newest alone.
    candidates = []
    for p in directory.glob("*.jsonl"):
        if re.fullmatch(_UUID, p.stem) and (since is None or p.stat().st_mtime >= since - 5):
            candidates.append(p)
            if len(candidates) > 64:
                return []  # Avoid an unbounded search, without selecting an ambiguous subset.
    return candidates


def _human_text(row):
    message = row.get("message") or {}
    if (row.get("type") != "user" or message.get("role") != "user" or row.get("isMeta")
            or row.get("isSidechain") or row.get("clientPlatform") != "desktop_app"
            or row.get("origin", {}).get("kind") != "human"):
        return None
    text = message.get("content")
    if isinstance(text, list):
        if len(text) != 1 or not isinstance(text[0], dict) or text[0].get("type") != "text":
            return None
        text = text[0].get("text")
    return text.replace("\r\n", "\n") if isinstance(text, str) else None


def _exact_draft(row, draft):
    text = _human_text(row)
    if text == draft:
        return True
    if text is None:
        return False
    # Desktop Code can wrap URI-prefilled text in a single paste. The ID is opaque.
    # Match both tags and the entire original draft.
    match = re.fullmatch(r'\n\n<pasted_content id="([A-Za-z0-9_-]{1,64})">\n(.*)\n</pasted_content id="\1">\n', text, re.DOTALL)
    return bool(match and match[2] == draft)


def _same_session(row, session_id, workspace):
    return (row.get("sessionId") == session_id
            and row.get("entrypoint") in ("claude-desktop", "claude-desktop-3p")
            and os.path.normcase(os.path.normpath(row.get("cwd") or "")) == os.path.normcase(workspace)
            and not row.get("isSidechain"))


def _marked_rows(data, marker, draft, sid, workspace, since):
    """Only decode lines containing the literal marker while locating the dispatch."""
    offset = 0
    while (pos := data.find(marker, offset)) >= 0:
        start = data.rfind(b"\n", 0, pos) + 1
        end = data.find(b"\n", pos)
        if end < 0:  # The writer has not committed this line yet.
            break
        offset = end + 1
        if end - start > _MAX_LINE:
            continue
        row = json.loads(data[start:end])
        if not isinstance(row, dict) or not _exact_draft(row, draft) or not _same_session(row, sid, workspace):
            continue
        if since is not None and (_time(row.get("timestamp")) or 0) < since - 5:
            continue
        if re.fullmatch(_UUID, row.get("uuid") or ""):
            yield offset, row["uuid"]


def _after(data, offset, anchor, sid, workspace):
    """Follow parentUuid links; tool results and side branches cannot supply an answer."""
    parents = {anchor: None}
    assistant_rows = {}
    final_node = None
    completed = None
    while offset < len(data):
        end = data.find(b"\n", offset)
        if end < 0:
            break
        if end - offset > _MAX_LINE:
            offset = end + 1
            continue
        row = json.loads(data[offset:end])
        offset = end + 1
        if not isinstance(row, dict) or not _same_session(row, sid, workspace):
            continue
        parent = row.get("parentUuid")
        if parent not in parents or not re.fullmatch(_UUID, row.get("uuid") or ""):
            continue
        kind = row.get("type")
        if kind == "user":
            content = (row.get("message") or {}).get("content")
            if not isinstance(content, list) or not content or not all(
                isinstance(block, dict) and block.get("type") == "tool_result" for block in content
            ):
                break  # A later prompt, including one from an unknown origin, starts its own turn.
        if row["uuid"] in parents:
            return dict(_UNKNOWN)
        parents[row["uuid"]] = parent
        if kind != "assistant":
            continue
        message = row.get("message") or {}
        blocks = message.get("content")
        if not isinstance(blocks, list) or message.get("role") != "assistant":
            continue
        key = message.get("id")
        if final_node is not None:
            previous = parent
            while previous and previous != final_node:
                previous = parents.get(previous)
            if previous is None:
                return dict(_UNKNOWN)  # Never choose between divergent final responses.
        completed = None
        if (not isinstance(key, str) or not key or row.get("isApiErrorMessage")
                or row.get("isMeta") or message.get("stop_reason") != "end_turn"):
            continue
        if any(not isinstance(b, dict) or b.get("type") not in ("text", "thinking", "redacted_thinking") for b in blocks):
            continue
        parts = [b["text"] for b in blocks if b.get("type") == "text" and isinstance(b.get("text"), str)]
        if not parts:
            continue
        assistant_rows.setdefault(key, []).extend(parts)
        answer = "\n".join(assistant_rows[key]).strip()
        if 0 < len(answer) <= _MAX_REPLY:
            final_node = row["uuid"]
            completed = {"status": "completed", "session_id": sid, "reply": answer}
    return completed or {"status": "running", "session_id": sid}


def read_code_turn(workspace, draft, *, session_id="", started_at=""):
    """Read only the matching project/session; this never opens, sends to or resumes Code."""
    if not isinstance(workspace, str) or not os.path.isabs(workspace) or not isinstance(draft, str):
        return dict(_UNKNOWN)
    workspace = os.path.normpath(workspace)
    draft = draft.replace("\r\n", "\n")
    marker = _MARKER.search(draft)
    if not marker or (session_id and not re.fullmatch(_UUID, session_id)):
        return dict(_UNKNOWN)
    since = _time(started_at)
    if started_at and since is None:
        return dict(_UNKNOWN)
    answers = []
    try:
        for path in _possible_files(workspace, session_id, since):
            if path.is_symlink() or not path.is_file() or not path.stat().st_size:
                continue
            with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
                for offset, anchor in _marked_rows(data, marker[0].encode("ascii"), draft, path.stem, workspace, since):
                    if answers:
                        return dict(_UNKNOWN)
                    answers.append(_after(data, offset, anchor, path.stem, workspace))
    except (OSError, ValueError, TypeError, AttributeError):
        return dict(_UNKNOWN)
    return answers[0] if len(answers) == 1 else dict(_UNKNOWN)
