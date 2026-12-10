import { getLang } from "./i18n.js";
import { callTool, notify } from "./rpc.js";
import { el, withBusy } from "./state.js";

export function desktopActions(conv, refresh) {
  if (!["claude_desktop", "codex_desktop"].includes(conv.provider)) return null;
  const box = el("div", { className: "inbox-card" });
  const zh = getLang() === "zh";
  const name = conv.provider === "claude_desktop" ? "Claude Desktop" : "Codex Desktop";
  const bound = Boolean(conv.desktop_url || conv.desktop_thread_id);
  const tip = zh
    ? (bound ? "已绑定客户端聊天，可以在客户端里继续提问。" : "在客户端发出首条消息后，可以在这里绑定自己的聊天链接。请勿使用公开分享链接。")
    : (bound ? "This chat is linked. You can continue in the desktop app." : "After sending the first message, you can link your own chat here. Public share links are not supported.");
  box.appendChild(el("div", { className: "project-sub" }, tip));
  if (conv.desktop_note) box.appendChild(el("div", {className: "project-sub"}, conv.desktop_note));
  const actions = el("div", { className: "inbox-reply-actions" });
  const open = el("button", { type: "button", className: "ghost sm" }, (zh ? "打开 " : "Open ") + name);
  const manual = el("textarea", {className: "hidden", readonly: "", "aria-label": zh ? "待发送的消息" : "Message to send"});
  const copy = el("button", {type: "button", className: "hidden ghost sm"}, zh ? "复制完整草稿" : "Copy full draft");
  copy.addEventListener("click", () => withBusy(copy, async () => {
    manual.focus();
    manual.select();
    if (!document.execCommand("copy")) await notify(zh ? "已选中草稿，按 Ctrl+C 即可复制。" : "Draft selected. Press Ctrl+C to copy.");
  }));
  open.addEventListener("click", () => withBusy(open, async () => {
    const result = await callTool("mesh_open_desktop_chat", { conversation_id: conv.conversation_id });
    const draft = result.desktop_draft || result.manual_prompt || result.draft;
    if (typeof draft === "string" && draft) {
      manual.value = draft;
      manual.classList.remove("hidden");
      copy.classList.remove("hidden");
    }
    if (result.ok === false && !draft) throw new Error(result.instruction || result.error || result.message || (zh ? "打开失败" : "Could not open"));
    await notify(result.instruction || result.note || (zh ? "请在客户端核对聊天和发送状态。" : "Check the chat and its delivery status in the desktop app."));
  }));
  actions.appendChild(open);
  if (!bound) {
    const field = el("input", {type: "text", placeholder: name === "Claude Desktop" ? "https://claude.ai/chat/…" : "codex://threads/…",
      "aria-label": zh ? "客户端聊天链接或会话 ID" : "Desktop chat link or ID"});
    const bind = el("button", {type: "button", className: "ghost sm"}, zh ? "绑定聊天" : "Link chat");
    bind.addEventListener("click", () => withBusy(bind, async () => {
      await callTool("mesh_bind_desktop_chat", {conversation_id: conv.conversation_id, url: field.value.trim()});
      await refresh();
    }));
    actions.append(field, bind);
  }
  box.append(actions, manual, copy);
  return box;
}
