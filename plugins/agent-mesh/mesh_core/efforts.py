"""Per-model effort options for the picker and for turn validation."""

from __future__ import annotations

import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from .discovery import read_codex_config, resolve_codex_home
from .storage import STATE_DIR, StateLock, load_json_file, save_json_file

PROVIDERS = ("codex", "antigravity", "openai_compat", "claude_instance", "codex_desktop", "claude_desktop")
PROFILE_FILE = STATE_DIR / "model_efforts.json"
LEVEL = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
MODEL_ID = re.compile(r"[\w./:+@-]{1,200}")
SUGGESTED = {
    "codex": ["minimal", "low", "medium", "high", "xhigh"],
    "openai_compat": ["minimal", "low", "medium", "high", "xhigh", "max"],
    "claude_instance": ["low", "medium", "high", "max"],
    "antigravity": [],
    "codex_desktop": [],
    "claude_desktop": [],
}


def _codex_entries():
    cfg = read_codex_config()
    cache = resolve_codex_home() / "models_cache.json"
    paths = [cache]
    if cfg.get("model_catalog_json"):
        paths.append(Path(cfg["model_catalog_json"]).expanduser())
    entries = {}
    for path in paths:
        data = load_json_file(path)
        for row in data.get("models", []):
            if not isinstance(row, dict):
                continue
            model = row.get("slug") or row.get("id")
            if model:
                entries[model] = row
    return entries


def codex_catalog(*, desktop=False):
    return {
        model: {
            r["effort"]: r["effort"]
            for r in (row.get("supported_reasoning_levels") or [])
            if isinstance(r, dict) and r.get("effort")
        }
        for model, row in _codex_entries().items()
        if (desktop and row.get("visibility") != "hide") or (not desktop and isinstance(row.get("supported_reasoning_levels"), list))
    }


def codex_desktop_labels():
    return {model: row.get("display_name") or model for model, row in _codex_entries().items()
            if row.get("visibility") != "hide"}


def codex_defaults(model, effort):
    """Resolve inherited settings before a temporary turn changes the upstream thread."""
    cfg = read_codex_config()
    model = model or cfg.get("model")
    row = _codex_entries().get(model, {})
    effort = effort or cfg.get("model_reasoning_effort") or row.get("default_reasoning_level")
    if not model or not effort:
        raise ValueError("Select an explicit conversation model and effort before using a one-turn override.")
    resolve_effort("codex", model, effort)
    return {"model": model, "thinking_level": effort}


_ag_lock = threading.Lock()
_ag_updated = float("-inf")
_ag_models = {}
_ag_labels = {}


def parse_ag_models(output):
    result = {}
    labels = {}
    for line in output.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2 or not MODEL_ID.fullmatch(parts[0]) or parts[0].lower() == "fetching":
            continue
        slug, label = parts
        # Only group a returned variant when both its ID and display name identify the level.
        match = re.search(r"\(([\w-]+)\)\s*$", label)
        level = match.group(1).lower() if match else ""
        # Orchestrator (Neon) also ends with "-neon"; that is a planner, not an effort.
        if level in {"minimal", "low", "medium", "high", "xhigh", "max", "ultra"} and slug.endswith(
            "-" + level
        ):
            base = slug[: -len(level) - 1]
            result.setdefault(base, {})[level] = slug
            labels[base] = label[: match.start()].strip()
        else:
            result.setdefault(slug, {})
            labels[slug] = label
    return result, labels


def ag_catalog(refresh=False):
    global _ag_models, _ag_labels, _ag_updated
    with _ag_lock:
        if refresh or time.monotonic() - _ag_updated > 300:
            exe = shutil.which("agy")
            if exe:
                try:
                    run = subprocess.run(
                        [exe, "models"],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=12,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    if run.returncode == 0:
                        _ag_models, _ag_labels = parse_ag_models(run.stdout)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            _ag_updated = time.monotonic()
        return _ag_models.copy()


def ag_labels():
    with _ag_lock:
        return dict(_ag_labels)


def catalog(provider, refresh=False, *, desktop_mode=None):
    if provider not in PROVIDERS:
        raise ValueError("Unknown provider")
    detected = {}
    if provider in ("codex", "codex_desktop"):
        detected = codex_catalog(desktop=provider == "codex_desktop")
    elif provider == "claude_desktop":
        if desktop_mode == "code":
            from .providers.claude_code_native import scan_code_picker
            from .storage import STATE_DIR
            cache = STATE_DIR / "claude_code_desktop_models.json"
            with StateLock():
                detected = load_json_file(cache)
            if refresh:
                selection = scan_code_picker()
                if not selection.get("ok"):
                    raise ValueError(selection.get("error") or "请先在 Claude Desktop 显示 Code 输入框。")
                skipped = set(selection.get("unscanned", []))
                detected = {k: detected.get(k, {}) if k in skipped else v
                            for k, v in selection["models"].items()}
                with StateLock():
                    save_json_file(cache, detected)
        else:
            from .providers.claude_settings import desktop_catalog
            detected = desktop_catalog(refresh=refresh)
    elif provider == "antigravity":
        detected = ag_catalog(refresh)
    with StateLock():
        key = "claude_desktop:code" if provider == "claude_desktop" and desktop_mode == "code" else provider
        custom = load_json_file(PROFILE_FILE).get(key, {})
    return {**detected, **custom}


def save_options(provider, model, levels, *, desktop_mode=None):
    if provider not in PROVIDERS or not isinstance(model, str) or not MODEL_ID.fullmatch(model):
        raise ValueError("Select a provider and a valid model ID")
    if not isinstance(levels, dict) or len(levels) > 64:
        raise ValueError("Expected a map of up to 64 effort options")
    for level, value in levels.items():
        if not isinstance(level, str) or not LEVEL.fullmatch(level) or not isinstance(value, str):
            raise ValueError("Invalid effort level")
        if provider == "antigravity":
            if not MODEL_ID.fullmatch(value):
                raise ValueError("Each Antigravity level needs its actual model ID")
        elif value != level:
            raise ValueError("Use the effort value itself for this provider")
    with StateLock():
        profiles = load_json_file(PROFILE_FILE)
        key = "claude_desktop:code" if provider == "claude_desktop" and desktop_mode == "code" else provider
        options = profiles.setdefault(key, {})
        if levels:
            options[model] = dict(levels)
        else:
            options.pop(model, None)
        save_json_file(PROFILE_FILE, profiles)
    return {"ok": True}


def resolve_effort(provider, model, level, *, desktop_mode=None):
    """Return the provider's wire value. Empty means no explicit override."""
    if provider in ("codex_desktop", "claude_desktop") and model and (
        not isinstance(model, str) or len(model) > 200 or not model.isprintable()
    ):
        raise ValueError("Invalid desktop model name or ID")
    if not level:
        return ""
    if not isinstance(level, str) or not LEVEL.fullmatch(level):
        raise ValueError("Invalid thinking_level")
    key = model
    if provider == "codex" and not key:
        key = read_codex_config().get("model", "")
    options = (catalog(provider, desktop_mode="code") if desktop_mode == "code" else catalog(provider)).get(key)
    if provider in ("codex_desktop", "claude_desktop") and level == "mid" and "mid" not in (options or {}):
        level = "medium"
    if provider in ("codex_desktop", "claude_desktop") and not options:
        # A picker can expose efforts only after switching models. The native
        # composer must verify a requested level before sending a desktop turn.
        return level
    if options is None:
        options = {v: v for v in SUGGESTED[provider]}
    if level not in options:
        raise ValueError(
            f"{provider}/{key or '(default)'}: unsupported effort {level!r}. "
            f"Available: {', '.join(options) or '(default only)'}. Edit model levels in the panel."
        )
    return options[level]
