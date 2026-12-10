# Agent Mesh

Multi-AI background orchestration hub (`kind: "host"`).

## What It Does

- **Custom OpenAI-Compatible APIs**: Configure reusable reasoning/chat models (DeepSeek, OpenAI, Ollama, OpenRouter, etc.) with editable, per-model reasoning efforts and per-turn or conversation-wide overrides. Only `https://` endpoints (and local loopback `http://127.0.0.1` / `localhost` / `[::1]`) are accepted. API keys are isolated in `~/.agent-mesh/secrets.json` (created with `0600` permissions on POSIX and restricted to the current user via ACL on Windows) and never returned in tool responses.
- **Local Codex CLI**: Auto-discovers installed Codex CLI, projects, and models across Windows, macOS, and Linux; dispatches headless multi-turn tasks via official `codex app-server --stdio` (with `codex exec` fallback). Defaults to safe `read-only` sandbox mode; switch to `workspace-write` explicitly when edits are desired.
- **Multi-Instance Desktop Collaboration**: Supports multi-profile collaboration with an in-panel **Relay Inbox** (`mesh_check_inbox` / `mesh_reply_inbox`) and optional direct CLI execution via `AGENT_MESH_CLAUDE_BIN` + `AGENT_MESH_CLAUDE_CONFIG_ROOT`.
- **Optional Antigravity Integration**: Auto-detects an optional localhost Antigravity Sidecar bridge (`127.0.0.1:18765`) when present; stays fully online without Antigravity.
- **Paginated History, Safe Markdown & Task Cancellation**: Filter conversations by project, date (`YYYY-MM-DD`), collaborator, or search query (10 per page), read formatted replies and reasoning traces, and cancel running tasks anytime (`mesh_cancel_conversation`).

## Desktop chats

Use **Edit** beside a saved collaborator, apply its changes, then save the project. API collaborators can inherit a model’s effort or set their own. The panel preserves literal effort labels, including `xhigh` and `max`.

Add **Codex Desktop** or **Claude Desktop** to dispatch to the actual app. These modes open a window. Windows can optionally submit through the verified composer. Choose a model and effort in the project editor, or inherit the client settings. Desktop dispatch applies requested settings to the matched composer and checks them before automatic submission. If the controls cannot be verified the draft stays available for review. A manual handoff keeps the complete draft available in the panel. In Chat mode, use **Sessions** or **Relay Inbox** to bind the private chat link. In Code mode, open the original session from the Code history. API chats and CLI chats keep their original providers.

Codex Desktop can match the native turn and retrieve its final reply using a read-only history client. For a project with a local working directory, Claude Desktop defaults to **Code**. The official desktop link opens that directory. Confirm the workspace in Claude when prompted. Code replies are read from the matching completed local turn, including multiline text and code blocks. No reply connector is required. Follow-ups use the same marked session. If the original session cannot be verified, display it in the Code tab before trying again.

For short Codex Desktop and Claude Code questions, pass `wait_seconds: 20` to `mesh_create_conversation` or `mesh_send_message` to collect the native reply in that call. For concurrent dispatch, omit the option or use zero. A longer turn keeps its conversation ID and can be polled with `mesh_wait_reply`.

For an outstanding Code turn, opening its history also checks the original project for a finished reply. If the plugin cannot find the marked user turn within 12 seconds of recording submission, it asks you to check the original desktop window. A matched turn can keep generating for longer. For a pending Codex draft, show the original composer and use **Retry sending original draft** when available. The plugin checks native history before invoking Send.

Choose **Chat** for ordinary conversations. Its default reply mode reads a verifiable final plain-text message from the visible chat. When a rich message cannot be read, you can record the answer in the relay inbox. For future Chat turns, **MCP** is an explicit alternative that uses the local `desktop_reply_server.py`; Claude may ask permission to run its `return_desktop_reply` tool. Existing pending callback drafts remain compatible. The plugin never approves workspace trust or tool permissions on your behalf.

## Runtime & Dependencies

- Pure **Python 3 standard library** (`python3`), zero external runtime packages downloaded at startup, zero telemetry.

## Security & Data Flow

- Local state is stored in `~/.agent-mesh` (overridable via `AGENT_MESH_STATE_DIR`) with atomic lockfiles and log rotation.
- `prompt_file` / `message_file` inputs are strictly confined to the active workspace directory (blocking `..` traversal, symlink escapes, and files over 512 KiB).
- Network requests are sent **only** to user-configured API base URLs or localhost (`127.0.0.1`) optional bridge endpoints.
- Source repository: https://github.com/pomelopaw/agent-mesh
