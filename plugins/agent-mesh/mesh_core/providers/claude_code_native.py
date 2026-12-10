"""Use the official Windows Claude Code composer in its selected project pane."""
import json
import os
import re
import subprocess
from pathlib import Path

from .desktop_composer import _pwsh


_MARKER = re.compile(r'\[mesh:[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}:[0-9a-f]{24}\]\Z')


def _anchor(value):
    return (value or "").splitlines()[-1] if value else ""


def _code(action, *, workspace="", anchor="", **args):
    pwsh = _pwsh() if os.name == "nt" else None
    if not pwsh:
        return {"ok": False, "error": "Code 桌面控件需要 Windows 和 PowerShell 7。"}
    anchor = _anchor(anchor)
    if anchor and not _MARKER.fullmatch(anchor):
        return {"ok": False, "error": "缺少可核实的原 Code 会话标记。"}
    job = {"action": action, "workspace": workspace, "anchor": anchor, **args}
    try:
        proc = subprocess.run(
            [pwsh, "-NoProfile", "-NonInteractive", "-File", str(Path(__file__).with_name("windows_claude_code.ps1"))],
            input=json.dumps(job), capture_output=True, encoding="utf-8", timeout=45,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        result = json.loads(proc.stdout) if proc.returncode == 0 else {}
        if isinstance(result, dict) and isinstance(result.get("ok"), bool):
            return result
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return {"ok": False, "error": "无法核实 Code 桌面操作。请检查原窗口，勿重复发送。"}


def apply_code_settings(prompt, model, effort, require_previous=False, *, workspace="", anchor=""):
    return _code("apply", workspace=workspace, anchor=anchor, prompt=prompt, model=model or "",
                 level=effort or "", require_previous=bool(require_previous))


def submit_code_draft(prompt, selected, *, workspace="", anchor=""):
    result = _code("send", workspace=workspace, anchor=anchor, prompt=prompt,
                   expected_model=selected.get("model") or "", expected_level=selected.get("thinking_level") or "")
    return result.get("sent") is True


def fill_code_followup(prompt, anchor, *, workspace=""):
    return _code("fill", workspace=workspace, anchor=anchor, prompt=prompt).get("ok") is True


def restore_code_settings(anchor, selected, defaults, *, workspace=""):
    return _code("restore", workspace=workspace, anchor=anchor, expected_model=selected.get("model") or "",
                 expected_level=selected.get("thinking_level") or "", model=defaults.get("model") or "",
                 level=defaults.get("thinking_level") or "")


def scan_code_picker():
    """Read available models and the current model's efforts without changing selection."""
    return _code("catalog")
