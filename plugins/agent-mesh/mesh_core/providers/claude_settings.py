"""Discover and apply the choices actually offered by the local desktop picker."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess

from ..storage import STATE_DIR, StateLock, load_json_file, save_json_file
from .desktop_composer import _pwsh

CACHE = STATE_DIR / "claude_desktop_models.json"


def _picker(**job) -> dict:
    pwsh = _pwsh() if os.name == "nt" else None
    if not pwsh:
        return {"ok": False, "error": "当前客户端无法通过 Windows 模型选择器确认设置。"}
    path = Path(__file__).with_name("windows_claude_settings.ps1")
    try:
        run = subprocess.run(
            [pwsh, "-NoProfile", "-NonInteractive", "-File", str(path)],
            input=json.dumps(job), encoding="utf-8", capture_output=True,
            timeout=45, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        data = json.loads(run.stdout)
        if run.returncode == 0 and isinstance(data, dict):
            return data
    except (ValueError, OSError, subprocess.TimeoutExpired):
        pass
    return {"ok": False, "error": "Claude 模型选择器未返回可核实的结果。请检查客户端中的草稿。"}


def desktop_catalog(refresh=False) -> dict:
    with StateLock():
        previous = load_json_file(CACHE)
    if not refresh:
        return previous
    result = _picker(action="catalog")
    if not result.get("ok") or not result.get("models"):
        raise ValueError(result.get("error") or "未能扫描 Claude Desktop。请打开 Claude 的聊天输入框后重试。")
    order = ("off", "auto", "adaptive", "minimal", "low", "medium", "high", "extra", "xhigh", "max", "ultra")
    models = {}
    unscanned = set(result.get("unscanned") or [])
    for model, levels in sorted(result["models"].items()):
        if model in unscanned:
            models[model] = previous.get(model, {})
        else:
            models[model] = {k: levels[k] for k in sorted(
                levels, key=lambda k: order.index(k) if k in order else len(order)
            )}
    with StateLock():
        save_json_file(CACHE, models)
    return models


def apply_settings(prompt, model, effort, require_previous=False):
    return _picker(action="apply", prompt=prompt, model=model or "", level=effort or "",
                   require_previous=bool(require_previous))


def restore_settings(conversation_id, receipt, selected, defaults):
    """Restore only in the visible, empty composer of the identified sent turn."""
    return _picker(
        action="restore",
        cid=conversation_id,
        receipt=receipt,
        expected_model=selected.get("model") or "",
        expected_level=selected.get("thinking_level") or "",
        model=defaults.get("model") or "",
        level=defaults.get("thinking_level") or "",
    )


def read_visible_reply(conversation_id, receipt):
    """Read only a completed plain-text response to the identified visible user turn."""
    return _picker(action="read_reply", cid=conversation_id, receipt=receipt)


def restore_completed_settings(conversation_id, digest, prompt, reply, selected, defaults):
    return _picker(
        action="restore", completed=True, cid=conversation_id,
        receipt_digest=digest, dispatched_prompt=prompt, completed_reply=reply,
        expected_model=selected.get("model") or "", expected_level=selected.get("thinking_level") or "",
        model=defaults.get("model") or "", level=defaults.get("thinking_level") or "",
    )
