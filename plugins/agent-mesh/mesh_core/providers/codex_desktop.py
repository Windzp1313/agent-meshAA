"""Compose in the actual Codex desktop app. The history client never starts or resumes a thread."""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlencode

from ..discovery import resolve_codex_cli
from ..efforts import _codex_entries, resolve_effort
from ..security import validate_conversation_id
from ..storage import (
    CONVS_FILE,
    TURN_EVENT,
    VERSION,
    StateLock,
    load_api_session,
    load_json_file,
    save_api_session,
    save_json_file,
    utc_now,
)
from .base import ProviderAdapter, ProviderMeta, read_local_session_summary
from .desktop_composer import _pwsh, fill_codex_followup, submit_visible_draft

_GUIDE = "Open the desktop chat, review the draft, then send. If it is not prefilled, paste desktop_prompt. You can return the reply manually."
_TRACKING: set[tuple[str, str]] = set()
_TRACK_LOCK = threading.Lock()


def thread_id(value: str) -> str:
    return validate_conversation_id(str(value).strip().removeprefix("codex://threads/"))


def _url(tid: str) -> str:
    return "codex://threads/" + thread_id(tid)


def _open(url: str) -> None:
    if os.name == "nt":
        os.startfile(url)
    else:
        subprocess.run(
            ["open" if sys.platform == "darwin" else "xdg-open", url],
            check=True,
            timeout=8,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def _new_url(workspace: str, prompt: str) -> str:
    params = {"prompt": prompt}
    if workspace:
        p = Path(workspace)
        if not p.is_absolute() or not p.is_dir():
            raise ValueError(
                "The Codex Desktop workspace must be an existing local absolute directory."
            )
        params["path"] = str(p.resolve())
    return "codex://new?" + urlencode(params)


def bind_desktop_chat(conversation_id: str, url: str) -> dict:
    cid, tid = validate_conversation_id(conversation_id), thread_id(url)
    with StateLock():
        records = load_json_file(CONVS_FILE)
        rec = records.get(cid, {})
        if rec.get("provider") != "codex_desktop":
            raise ValueError("This is not a Codex Desktop conversation.")
        if rec.get("codex_thread_id") and rec["codex_thread_id"] != tid:
            raise ValueError(
                "This conversation is already bound to another Codex Desktop chat."
            )
        rec.update(codex_thread_id=tid, desktop_url=_url(tid), desktop_thread_id=tid)
        save_json_file(CONVS_FILE, records)
    return {"ok": True, "desktop_url": _url(tid), "conversation_id": cid}


def open_desktop_chat(rec: dict) -> dict:
    if rec.get("provider") != "codex_desktop":
        raise ValueError("This is not a Codex Desktop conversation.")
    tid = rec.get("codex_thread_id")
    if not tid:
        return {
            "ok": False,
            "desktop_draft": rec.get("desktop_prompt", ""),
            "instruction": "尚未获得聊天 ID。在已打开的 Codex Desktop 中核对草稿并发送，或复制客户端聊天链接来绑定。",
        }
    _open(_url(tid))
    result = {"ok": True, "desktop_url": _url(tid), "instruction": "已打开原聊天。"}
    if rec.get("status") == "waiting_relay":
        result.update(
            desktop_draft=rec.get("desktop_prompt", ""),
            instruction="请先检查是否已发送，再决定是否粘贴草稿。",
        )
    return result


def _binary() -> str:
    exe = shutil.which("codex.exe") if os.name == "nt" else resolve_codex_cli()
    if not exe and os.name == "nt":
        # The Desktop process inherits a different PATH than a GUI-launched plugin.
        import winreg

        candidates = []
        key_path = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as products:
                for i in range(winreg.QueryInfoKey(products)[0]):
                    name = winreg.EnumKey(products, i)
                    if not (
                        name.startswith("OpenAI.Codex_")
                        and name.endswith("__2p2nqsd0c76g0")
                    ):
                        continue
                    with winreg.OpenKey(products, name) as app:
                        path = Path(winreg.QueryValueEx(app, "PackageRootFolder")[0])
                        candidates.append(path / "app/resources/codex.exe")
        except OSError:
            pass
        if os.environ.get("APPDATA"):
            npm = Path(os.environ["APPDATA"]) / "npm/node_modules/@openai/codex"
            candidates.extend(
                npm.glob("node_modules/@openai/codex-win32-*/vendor/*/bin/codex.exe")
            )
        exe = next((str(p) for p in candidates if p.is_file()), None)
    if not exe:
        raise RuntimeError(
            "Codex app-server is unavailable for reading desktop history."
        )
    return exe


class _History:
    """Small read-only client for the official paginated app-server history protocol."""

    def __enter__(self):
        self.process = subprocess.Popen(
            [_binary(), "app-server", "--stdio"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.lines = queue.Queue()
        self.seq = 0

        def read():
            try:
                for line in self.process.stdout:
                    self.lines.put(line)
            finally:
                self.lines.put(None)

        threading.Thread(target=read, daemon=True).start()
        try:
            self.call(
                "initialize",
                {
                    "clientInfo": {"name": "mesh_history_reader", "version": VERSION},
                    "capabilities": {"experimentalApi": True},
                },
            )
            self.write({"method": "initialized"})
        except Exception:
            self.__exit__(None, None, None)
            raise
        return self

    def write(self, request):
        self.process.stdin.write(json.dumps({"jsonrpc": "2.0", **request}) + "\n")
        self.process.stdin.flush()

    def call(self, method, params):
        if method not in {"initialize", "thread/list", "thread/turns/list"}:
            raise ValueError("Unsupported history operation")
        self.seq += 1
        self.write({"id": self.seq, "method": method, "params": params})
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            line = self.lines.get(timeout=max(0.01, deadline - time.monotonic()))
            if line is None:
                raise RuntimeError("Codex history client closed.")
            msg = json.loads(line)
            if msg.get("id") == self.seq:
                if "error" in msg:
                    raise RuntimeError(f"Codex history request failed ({method}).")
                return msg["result"]
        raise TimeoutError("Codex history request timed out.")

    def __exit__(self, *args):
        self.process.kill()
        self.process.wait(timeout=4)
        self.process.stdin.close()
        self.process.stdout.close()


def _marked_body(text, marker):
    # The Windows editor serializes Shift+Enter as a Markdown hard line break.
    line, separator, body = text.replace("\r\n", "\n").partition("\n")
    if separator and line in {marker, marker + "\\"}:
        return body
    return None


def _matching_result(turns, marker, expected_body=None):
    matches = []
    for turn in turns:
        for item in turn.get("items") or []:
            if item.get("type") != "userMessage":
                continue
            for chunk in item.get("content") or []:
                if chunk.get("type") != "text":
                    continue
                body = _marked_body(chunk.get("text", ""), marker)
                if body is None or (expected_body is not None and body not in {expected_body, expected_body + "\n"}):
                    continue
                matches.append(turn)
    if len(matches) != 1:
        return "", ""
    turn = matches[0]
    status = turn.get("status")
    # A separate app-server process labels an active writer's unfinished rollout
    # "interrupted" even while the desktop is still producing its answer.
    if status == "failed" or (status == "interrupted" and turn.get("completedAt") is not None):
        return "error", (turn.get("error") or {}).get("message") or f"Codex turn {status}."
    if status == "completed":
        messages = [
            i["text"] for i in turn.get("items") or []
            if i.get("type") == "agentMessage" and i.get("text")
            and i.get("phase") in (None, "final_answer")
        ]
        if messages:
            return "completed", messages[-1]
    return "running", ""


def recover_interrupted_reply(cid, step, marker):
    """Repair an older synthetic interruption only against its exact native user turn."""
    cid = validate_conversation_id(cid)
    if not marker.startswith("[mesh-") or not marker.endswith("]"):
        raise ValueError("Invalid desktop turn marker.")
    validate_conversation_id(marker[6:-1])
    with StateLock():
        rec = load_json_file(CONVS_FILE).get(cid, {})
        turns = load_api_session(cid).get("turns") or []
        if (rec.get("provider") != "codex_desktop" or not rec.get("codex_thread_id")
                or rec.get("status") == "cancelled" or step < 0 or step + 1 >= len(turns)):
            return False
        user, assistant = turns[step:step + 2]
        if (user.get("role") != "user" or user.get("desktop_turn_marker") not in (None, marker)
                or assistant.get("role") != "assistant" or assistant.get("content") != "Codex turn interrupted."):
            return False
        if step + 2 == len(turns) and rec.get("desktop_turn_marker") != marker:
            return False
        tid = rec["codex_thread_id"]
    with _History() as api:
        native = api.call("thread/turns/list", {"threadId": tid, "limit": 100, "itemsView": "full"})["data"]
    status, reply = _matching_result(native, marker, expected_body=user["content"].replace("\r\n", "\n"))
    if status != "completed":
        return False
    with StateLock():
        records = load_json_file(CONVS_FILE)
        rec = records.get(cid, {})
        session = load_api_session(cid)
        current = session.get("turns") or []
        if (rec.get("provider") != "codex_desktop" or rec.get("codex_thread_id") != tid
                or rec.get("status") == "cancelled" or current[step:step + 2] != [user, assistant]):
            return False
        current[step]["desktop_turn_marker"] = marker
        current[step + 1]["content"] = reply
        if len(current) == step + 2 and rec.get("desktop_turn_marker") == marker:
            rec.update(status="completed", fully_idle=True, updated_at=utc_now(),
                       desktop_note="已在原 Codex 聊天中核实并取回本轮回复。")
            rec.pop("error", None)
            session.update(status="completed", error=None)
        if not any(t.get("role") == "assistant" for t in current[step + 2:]):
            rec["latest_reply_preview"] = reply[:300]
        save_api_session(cid, session)
        save_json_file(CONVS_FILE, records)
    with TURN_EVENT:
        TURN_EVENT.notify_all()
    return True


def _sync_state(cid, marker, status, *, tid="", reply="", note="", delivery=""):
    """Check the pending turn under the same lock as the transcript commit."""
    with StateLock():
        records = load_json_file(CONVS_FILE)
        rec = records.get(cid, {})
        if rec.get("desktop_turn_marker") != marker or rec.get("status") not in {
            "waiting_relay",
            "running",
        }:
            return False
        if tid and rec.get("codex_thread_id") not in (None, "", tid):
            return False
        sess = load_api_session(cid)
        if tid:
            rec.update(
                codex_thread_id=tid, desktop_url=_url(tid), desktop_thread_id=tid
            )
        if status:
            rec.update(status=status, fully_idle=status in {"completed", "error"})
            sess["status"] = status
        if delivery:
            rec["desktop_delivery"] = delivery
        if note:
            rec["desktop_note"] = note
        if reply:
            turns = sess.setdefault("turns", [])
            turns.append(
                {
                    "role": "assistant",
                    "content": reply,
                    "created_at": utc_now(),
                    "step_index": len(turns),
                }
            )
            rec.update(
                step_count=len(turns),
                latest_reply_preview=reply[:300],
                updated_at=utc_now(),
            )
            if status == "error":
                sess["error"] = rec["error"] = reply
            elif status == "completed":
                rec["desktop_note"] = "已在原 Codex 聊天中核实并取回本轮回复。"
                rec.pop("error", None)
                sess["error"] = None
        save_api_session(cid, sess)
        save_json_file(CONVS_FILE, records)
    with TURN_EVENT:
        TURN_EVENT.notify_all()
    return True


def _watch(rec):
    cid, marker = rec["conversation_id"], rec["desktop_turn_marker"]
    key = (cid, marker)
    with _TRACK_LOCK:
        if key in _TRACKING:
            return
        _TRACKING.add(key)

    def worker():
        try:
            with _History() as api:
                tid = rec.get("codex_thread_id", "")
                observed = False
                deadline = time.monotonic() + 300
                while time.monotonic() < deadline:
                    with StateLock():
                        current = load_json_file(CONVS_FILE).get(cid, {})
                    if current.get("desktop_turn_marker") != marker or current.get(
                        "status"
                    ) not in {"waiting_relay", "running"}:
                        return
                    tid = current.get("codex_thread_id") or tid
                    if not tid:
                        params = {
                            "limit": 40,
                            "sortKey": "created_at",
                            "currentAccountOnly": True,
                            "useStateDbOnly": True,
                        }
                        if rec.get("workspace_path"):
                            params["cwd"] = rec["workspace_path"]
                        entries = api.call("thread/list", params).get("data", [])
                        matches = [
                            t["id"]
                            for t in entries
                            if t.get("preview", "").startswith(marker)
                        ]
                        if len(matches) == 1:
                            tid = thread_id(matches[0])
                    if tid:
                        turns = api.call(
                            "thread/turns/list",
                            {"threadId": tid, "limit": 16, "itemsView": "full"},
                        ).get("data", [])
                        status, reply = _matching_result(turns, marker)
                        if status and (reply or not observed):
                            if not _sync_state(
                                cid, marker, status, tid=tid, reply=reply
                            ):
                                return
                            observed = True
                            if reply:
                                if status == "completed":
                                    from .codex_restore import finish_restore
                                    finish_restore(cid)
                                return
                    time.sleep(3)
            _sync_state(
                cid,
                marker,
                "waiting_relay",
                note="Desktop reply has not been confirmed. Check the original chat before resending.",
            )
        except Exception:
            _sync_state(
                cid,
                marker,
                "waiting_relay",
                note="Could not read the desktop reply. Use the original chat and relay the reply.",
            )
        finally:
            with _TRACK_LOCK:
                _TRACKING.discard(key)

    threading.Thread(target=worker, daemon=True).start()


def configure_codex_draft(prompt, anchor, submit, model, effort):
    """Set and verify choices in the exact native draft. Never fall back to an unverified send."""
    pwsh = _pwsh() if os.name == "nt" else None
    if not pwsh:
        return {}
    labels = {k: str(v.get("display_name") or k) for k, v in _codex_entries().items()}
    if model:
        labels.setdefault(model, model)
    request = {"app": "codex", "prompt": prompt, "anchor": anchor, "submit": submit,
               "codex_settings": True, "model": model, "effort": effort, "known_models": labels, "seconds": 14}
    script = Path(__file__).with_name("windows_composer.ps1")
    try:
        proc = subprocess.run([pwsh, "-NoProfile", "-NonInteractive", "-File", str(script)],
                              input=json.dumps(request), encoding="utf-8", capture_output=True,
                              timeout=22, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        result = json.loads(proc.stdout) if proc.returncode == 0 else {}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}
    if isinstance(result, dict) and result.get("reason") in {"focus", "picker"}:
        return {"reason": result["reason"]}
    if (not isinstance(result, dict) or result.get("applied") is not True
            or result.get("delivery") not in ({"draft", "submitted"} if submit else {"draft"})):
        return {}
    return result


class CodexDesktopAdapter(ProviderAdapter):
    meta = ProviderMeta("codex_desktop", "Codex Desktop", "codex", True, False)

    def normalize_collaborator(self, raw, project_workspace, models_map, instances):
        return self.clean_collaborator_input(raw, 0, project_workspace)

    def clean_collaborator_input(self, raw, idx, project_workspace):
        return {
            "type": "codex_desktop",
            "model": str(raw.get("model") or "").strip(),
            "thinking_level": str(raw.get("thinking_level") or "").strip(),
            "id": str(raw.get("id") or f"codex_desktop:{idx+1}"),
            "label": str(raw.get("label") or "Codex Desktop"),
            "workspace_path": str(raw.get("workspace_path") or project_workspace or ""),
            "desktop_auto_send": raw.get("desktop_auto_send", True) is True,
        }

    def start_conversation(
        self, proj, collab, prompt, title, project_dir, model, profile
    ):
        now = utc_now()
        rec = {
            "provider": "codex_desktop",
            "_restore_after_reply": bool(collab.get("_restore_after_reply")),
            "model": model or collab.get("model") or "",
            "thinking_level": collab.get("thinking_level") or "",
            "conversation_id": str(uuid.uuid4()),
            "project_key": proj["key"],
            "collaborator_id": collab["id"],
            "collaborator_label": collab["label"],
            "title": title or f"{proj['display_name']} · Codex Desktop",
            "created_at": now,
            "desktop_auto_send": collab.get("desktop_auto_send", True) is True,
            "workspace_path": collab.get("workspace_path")
            or proj.get("workspace_path")
            or project_dir
            or "",
        }
        return self._dispatch(rec, prompt, new=True)

    def send_followup(self, conversation_id, rec, message, title, project_dir):
        return self._dispatch(rec, message, new=False)

    def _dispatch(self, rec, prompt, *, new):
        model = str(rec.get("model") or "")
        effort = resolve_effort("codex_desktop", model, rec.get("thinking_level") or "")
        receipt = {}
        marker = f"[mesh-{uuid.uuid4()}]"
        draft = marker + "\n" + prompt
        cid = validate_conversation_id(rec["conversation_id"])
        tid = rec.get("codex_thread_id")
        if not new and not tid:
            raise ValueError("Bind the original desktop chat link before following up.")
        url = _new_url(rec.get("workspace_path", ""), draft) if new else _url(tid)
        max_uri = 2048 if os.name == "nt" else 8192
        long_draft = new and len(url) > max_uri
        if long_draft:
            url = _new_url(rec.get("workspace_path", ""), "")
        with StateLock():
            records = load_json_file(CONVS_FILE)
            current = records.get(cid, rec)
            if not new and current.get("status") in {"running", "waiting_relay"}:
                raise ValueError("The previous desktop turn is still pending.")
            sess = load_api_session(cid)
            turns = sess.setdefault("turns", [])
            previous = len(turns) - 1
            anchor = current.get("desktop_turn_marker", "")
            turns.append(
                {
                    "role": "user",
                    "content": prompt,
                    "desktop_turn_marker": marker,
                    "step_index": len(turns),
                    "created_at": utc_now(),
                }
            )
            sess.update(status="waiting_relay", error=None)
            current.update(
                status="waiting_relay",
                fully_idle=False,
                updated_at=utc_now(),
                step_count=len(turns),
                last_prompt=prompt[:500],
                desktop_turn_marker=marker,
                desktop_prompt=draft,
                desktop_note=_GUIDE,
            )
            current.pop("error", None)
            records[cid] = current
            save_api_session(cid, sess)
            save_json_file(CONVS_FILE, records)
        note, delivery = _GUIDE, "manual"
        auto = current.get("desktop_auto_send", True)
        try:
            if len(url) <= max_uri:
                _open(url)
            if long_draft:
                note = "内容超出桌面链接的长度限制。请在指定工作目录的 Codex Desktop 新聊天里粘贴完整草稿。"
            elif model or effort:
                receipt = configure_codex_draft(draft, "" if new else anchor, auto, model, effort)
                delivery = receipt.get("delivery", "manual")
                if not receipt.get("applied"):
                    note = "未能在 Codex Desktop 核实指定的模型与思考等级，未自动发送。请在原聊天核对设置与完整草稿。"
                    if receipt.get("reason") == "focus":
                        note = "Windows 未将 Codex Desktop 切到前台，插件没有发送。请打开目标草稿，再重试。"
                elif delivery == "draft":
                    note = "已在 Codex Desktop 切换并核实模型和思考等级。请核对草稿后发送。"
            elif new:
                delivery = (
                    "submitted"
                    if auto and submit_visible_draft("codex", draft)
                    else "draft"
                )
            elif os.name == "nt":
                delivery = fill_codex_followup(draft, anchor, auto)
            elif auto:
                # The official queue addresses the exact existing thread. Never resume it in a second writer.
                queued = subprocess.run(
                    [_binary(), "queue", "--thread", tid, "--message", draft],
                    capture_output=True,
                    timeout=15,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if queued.returncode == 0:
                    delivery = "queued"
        except (OSError, subprocess.SubprocessError):
            note = "Desktop launch or delivery could not be confirmed. Check the original chat before sending manually."
        status = "running" if delivery in {"submitted", "queued"} else "waiting_relay"
        if delivery == "submitted":
            note = "Invoked Send in the verified desktop composer. Waiting for the matching native reply."
        elif delivery == "queued":
            note = "Queued for the original chat. Delivery is confirmed only when its turn appears in desktop history."
        if rec.get("_restore_after_reply") and receipt.get("applied") and delivery == "submitted":
            from .codex_restore import remember_restore
            selected = receipt.get("selected") or {"model": model, "thinking_level": effort}
            remember_restore(cid, marker, selected, receipt["previous"])
        _sync_state(cid, marker, status, note=note, delivery=delivery)
        _watch(current)
        return {
            "ok": True,
            "provider": "codex_desktop",
            "mode": "desktop",
            "conversation_id": cid,
            "status": status,
            "previous_step_index": previous,
            "desktop_delivery": delivery,
            "desktop_settings_applied": bool(receipt.get("applied")),
            "desktop_previous_settings": receipt.get("previous") or {},
            "desktop_note": note,
            "instruction": note,
            "desktop_url": _url(tid) if tid else None,
            **({"desktop_draft": draft} if status == "waiting_relay" else {}),
        }

    def read_transcript(
        self, rec, conversation_id, last_n=20, include_full_latest=True
    ):
        if rec.get("desktop_turn_marker") and rec.get("status") in {
            "running",
            "waiting_relay",
        }:
            _watch(rec)
        return read_local_session_summary(conversation_id, last_n=last_n)
