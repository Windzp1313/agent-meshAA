import { getLang } from "./i18n.js";
import { callTool, notify } from "./rpc.js";
import { el, withBusy } from "./state.js";

export function desktopActions(conv, refresh) {
  if (!["claude_desktop", "codex_desktop"].includes(conv.provider)) return null;
  const box = el("div", { className: "inbox-card" });
  const zh = getLang() === "zh";
  const name = conv.provider === "claude_desktop" ? "Claude Desktop" : "Codex Desktop";
  const code = conv.provider === "claude_desktop" && conv.desktop_mode === "code";
  const bound = Boolean(conv.desktop_url || conv.desktop_thread_id);
  const tip = zh
    ? (bound ? "已绑定客户端聊天，可以在客户端里继续提问。" : "在客户端发出首条消息后，可以在这里绑定自己的聊天链接。请勿使用公开分享链接。")
    : (bound ? "This chat is linked. You can continue in the desktop app." : "After sending the first message, you can link your own chat here. Public share links are not supported.");
  const codeTip = zh ? "在 Claude Desktop 的 Code 历史中打开原项目会话。已完成的回复会从该项目的本机会话记录中读取。"
    : "Open the original project session in Claude Desktop’s Code history. Completed replies are read from that project’s local session record.";
  box.appendChild(el("div", { className: "project-sub" }, code ? codeTip : tip));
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
  if (!code || conv.status !== "completed") actions.appendChild(open);
  if (conv.status === "completed") {
    const restore = el("button", {type: "button", className: "ghost sm"},
      zh ? "恢复默认模型和思考等级" : "Restore default model and effort");
    restore.addEventListener("click", () => withBusy(restore, async () => {
      const result = await callTool("mesh_restore_desktop_defaults", {conversation_id: conv.conversation_id});
      const restored = result.desktop_restore_status === "restored";
      await notify(result.desktop_restore_note || (restored
        ? (zh ? "已核实桌面设置已恢复。" : "Verified the restored desktop settings.")
        : (zh ? "未能确认恢复，请核对原聊天。" : "Could not verify restoration. Check the original chat.")));
      await refresh();
    }));
    actions.appendChild(restore);
  }
  if (conv.provider === "claude_desktop" && conv.desktop_can_retry === true) {
    const restore = el("input", {type: "checkbox"});
    const label = el("label");
    label.append(restore, zh ? " 回复后恢复项目默认模型及思考等级" : " Restore project model and effort after reply");
    const retry = el("button", {type: "button", className: "primary sm"},
      zh ? "重试发送原草稿" : "Retry sending original draft");
    retry.addEventListener("click", () => withBusy(retry, async () => {
      const args = {conversation_id: conv.conversation_id, restore_after_reply: restore.checked};
      if (Number.isInteger(conv.last_step_index)) args.expected_step = conv.last_step_index;
      try {
        const result = await callTool("mesh_retry_desktop_draft", args);
        await notify(result.instruction || (zh ? "请查看原聊天的发送状态。" : "Check delivery in the original chat."));
      } finally {
        await refresh();
      }
    }));
    actions.append(label, retry);
  }
  if (!bound && !code) {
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
