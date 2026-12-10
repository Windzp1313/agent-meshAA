"""Submit a prefilled draft only through its own desktop accessibility controls."""

import json
import os
import shutil
import subprocess
from pathlib import Path


def _pwsh() -> str | None:
    found = shutil.which("pwsh.exe")
    if found:
        return found
    candidates = (
        [Path(os.environ["ProgramFiles"]) / "PowerShell" / "7" / "pwsh.exe"]
        if os.environ.get("ProgramFiles")
        else []
    )
    candidates.append(
        Path.home()
        / ".cache/codex-runtimes/codex-primary-runtime/dependencies/native/powershell/pwsh.exe"
    )
    return next((str(p) for p in candidates if p.is_file()), None)


def submit_visible_draft(
    app: str, prompt: str, *, timeout: int = 8, expected_model: str = "", expected_effort: str = ""
) -> bool:
    return _composer(app, prompt, timeout, expected_model=expected_model, expected_effort=expected_effort) == "submitted"


def fill_codex_followup(prompt: str, anchor: str, submit: bool) -> str:
    if not anchor:
        return "manual"
    return _composer("codex", prompt, 8, anchor=anchor, submit=submit)


def fill_claude_followup(
    prompt: str, anchor: str, submit: bool, expected_model: str = ""
) -> str:
    if not anchor:
        return "manual"
    return _composer(
        "claude", prompt, 8, anchor=anchor, submit=submit, expected_model=expected_model
    )


def _composer(app: str, prompt: str, timeout: int, **options) -> str:
    if os.name != "nt" or app not in {"codex", "claude"} or not prompt:
        return "manual"
    pwsh = _pwsh()
    if not pwsh:
        return "manual"
    helper = Path(__file__).with_name("windows_composer.ps1")
    try:
        res = subprocess.run(
            [pwsh, "-NoProfile", "-NonInteractive", "-File", str(helper)],
            input=json.dumps(
                {"app": app, "prompt": prompt, "seconds": timeout, **options}
            ),
            encoding="utf-8",
            capture_output=True,
            timeout=timeout + 5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return "manual"
    result = res.stdout.strip()
    return (
        result if res.returncode == 0 and result in {"submitted", "draft"} else "manual"
    )
