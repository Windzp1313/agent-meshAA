"""Register only the reply tool in a chosen Claude Desktop profile."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from datetime import datetime

NAME = "agentmesh1-reply"


def register(config: Path, plugin: Path) -> str:
    config = config.resolve()
    server = (plugin / "desktop_reply_server.py").resolve(strict=True)
    entry = {"command": sys.executable, "args": ["-B", "-X", "utf8", str(server)]}
    original = config.read_bytes() if config.exists() else None
    data = json.loads(original) if original is not None else {}
    servers = data.setdefault("mcpServers", {})
    if servers.get(NAME) == entry:
        return "already registered"
    if NAME in servers:
        raise ValueError(f"An existing {NAME} registration has different settings.")
    servers[NAME] = entry
    config.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(dir=config.parent, delete=False) as stream:
        staging = Path(stream.name)
        stream.write((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    try:
        if (config.read_bytes() if config.exists() else None) != original:
            raise ValueError("Desktop settings changed while preparing the registration.")
        if original is not None:
            shutil.copymode(config, staging)
            backup = config.with_name(config.name + ".before-agentmesh1-" + datetime.now().strftime("%Y%m%d%H%M%S%f") + ".bak")
            shutil.copy2(config, backup)
        staging.replace(config)
    finally:
        staging.unlink(missing_ok=True)
    return "registered"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--plugin-dir", type=Path, required=True)
    args = parser.parse_args()
    print(f"{NAME}: {register(args.config, args.plugin_dir)}")
