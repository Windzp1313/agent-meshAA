import { getLang, t } from "./i18n.js";
import { callTool } from "./rpc.js";
import { isExternalDesktop } from "./providers.js";
import { el, state, withBusy } from "./state.js";

const catalogs = {};
const fields = {
  codex: ["sub-codex-model", "sub-codex-thinking"],
  codex_desktop: ["codex_desktop-model", "codex_desktop-thinking"],
  claude_desktop: ["claude_desktop-model", "claude_desktop-thinking"],
  antigravity: ["sub-ag-model", "sub-ag-thinking"],
  claude_instance: ["sub-claude-model", "sub-claude-thinking"],
  openai_compat: ["m-id", "m-thinking"],
};

const byId = (id) => document.getElementById(id);
const local = (zh, en) => getLang() === "zh" ? zh : en;

function effortArgs(provider, mode) {
  return provider === "claude_desktop"
    ? {provider, desktop_mode: mode || byId("claude_desktop-mode").value}
    : {provider};
}

function catalogKey({provider, desktop_mode}) {
  return desktop_mode ? provider + ":" + desktop_mode : provider;
}

export function syncClaudeModes() {
  const code = byId("claude_desktop-mode").value === "code";
  const reply = byId("claude_desktop-reply-mode");
  if (code) reply.value = "native";
  reply.disabled = code;
  byId("claude_desktop-reply-hint").textContent = t(code ? "desktop_code_hint"
    : reply.value === "mcp" ? "desktop_chat_mcp_hint" : "desktop_chat_native_hint");
}

export function desktopModel(type) {
  const selected = byId(type + "-model").value;
  return selected === "__custom__" ? byId(type + "-custom-model").value.trim() : selected;
}

export function desktopEffort(type) {
  const selected = byId(type + "-thinking").value;
  return selected === "__custom__" ? byId(type + "-custom-effort").value.trim() : selected;
}

export function populateDesktopSettings(type, model, level) {
  const catalog = catalogs[catalogKey(effortArgs(type))] || {};
  const models = Object.keys(catalog.models || {});
  const select = byId(type + "-model");
  select.replaceChildren(el("option", {value: ""}, t("desktop_follow")));
  for (const id of models) select.appendChild(el("option", {value: id}, catalog.labels?.[id] || id));
  select.appendChild(el("option", {value: "__custom__"}, t("desktop_model_custom")));
  const custom = model === "__custom__" || (model && !models.includes(model));
  select.value = custom ? "__custom__" : model;
  byId(type + "-custom-wrap").classList.toggle("hidden", !custom);
  byId(type + "-custom-model").value = custom && model !== "__custom__" ? model : "";
  syncEffort(type, level);
  byId(type + "-scan-status").textContent = catalog.note || (!models.length
    ? local("暂无模型列表。打开客户端后点击检测，或手动输入模型 ID。",
            "No model list yet. Open the app and detect models, or enter a model ID.")
    : local("可选模型数 ", "Available models ") + models.length);
}

function selectedModel(provider) {
  if (isExternalDesktop(provider)) return desktopModel(provider);
  let model = byId(fields[provider][0]).value.trim();
  if (provider === "codex" && !model) model = state.codexDefaultModel;
  if (provider === "antigravity" && model === "__custom__") model = byId("sub-ag-custom-model").value.trim();
  return model;
}

export async function loadEfforts(refresh = false) {
  await Promise.all(Object.keys(fields).map(async (provider) => {
    if (isExternalDesktop(provider)) {
      // The explicit per-app scan below is the only action that may operate its menus.
      const modes = provider === "claude_desktop" ? ["code", "chat"] : [null];
      await Promise.all(modes.map(async mode => {
        const args = effortArgs(provider, mode);
        const key = catalogKey(args);
        if (!catalogs[key]) {
          const cached = await callTool("mesh_list_efforts", {...args, refresh: false}).catch(() => ({}));
          catalogs[key] ??= cached;
        }
      }));
    } else {
      catalogs[provider] = await callTool("mesh_list_efforts", {provider, refresh});
    }
  }));
  const ag = byId("sub-ag-model");
  const custom = ag.querySelector('option[value="__custom__"]');
  const selected = ag.value;
  for (const option of Array.from(ag.options)) {
    if (option.dataset.discovered) option.remove();
  }
  for (const model of Object.keys(catalogs.antigravity.models)) {
    if (!Array.from(ag.options).some((o) => o.value === model)) {
      const name = catalogs.antigravity.labels?.[model] || model;
      const option = el("option", {value: model}, name);
      option.dataset.discovered = "1";
      ag.insertBefore(option, custom);
    }
  }
  ag.value = selected;
  state.discoveredCodexModels = [...new Set([...state.discoveredCodexModels, ...Object.keys(catalogs.codex.models)])];
  for (const provider of Object.keys(fields)) {
    if (isExternalDesktop(provider)) {
      const selected = desktopModel(provider) || byId(provider + "-model").value;
      populateDesktopSettings(provider, selected, desktopEffort(provider));
    } else syncEffort(provider);
  }
}

function fillLevels(field, levels, previous, defaultLabel, keepSaved) {
  field.replaceChildren(el("option", {value: ""}, defaultLabel));
  const options = keepSaved && previous && !levels.includes(previous) ? [...levels, previous] : levels;
  for (const level of options) field.appendChild(el("option", {value: level}, level));
  field.value = options.includes(previous) ? previous : "";
}

export function syncApiCollaboratorEffort(profile, preferred = "") {
  const data = catalogs.openai_compat || {};
  const configured = data.models?.[profile?.model_id];
  const levels = configured ? Object.keys(configured) : data.suggested || [];
  const suffix = profile?.thinking_level ? " (" + profile.thinking_level + ")" : "";
  fillLevels(byId("sub-api-thinking"), levels, preferred, t("follow_default") + suffix, true);
}

export function syncEffort(provider, preferred) {
  const field = byId(fields[provider][1]);
  const model = selectedModel(provider);
  const data = catalogs[catalogKey(effortArgs(provider))] || {};
  const configured = Object.hasOwn(data.models || {}, model) ? data.models[model] : null;
  const levels = configured ? Object.keys(configured) : (data.suggested || []);
  const previous = preferred === undefined ? field.value : preferred;
  fillLevels(field, levels, previous, t(isExternalDesktop(provider) ? "desktop_follow" : "follow_default"), preferred !== undefined);
  if (isExternalDesktop(provider)) {
    if (!levels.length) {
      field.appendChild(el("option", {value: "__custom__"}, t("desktop_effort_custom")));
    }
    byId(provider + "-custom-effort-wrap").classList.toggle("hidden", field.value !== "__custom__");
    byId(provider + "-custom-effort").value = "";
  }
  const hint = byId(field.id + "-hint");
  if (hint) hint.textContent = configured || !levels.length ? "" : local("建议档位，以模型服务实际支持为准。", "Suggested values; support depends on the provider.");
  const editor = byId(field.id + "-levels");
  if (editor) {
    editor.value = levels.map((key) => provider === "antigravity" ? key + "=" + (configured?.[key] || "") : key).join(", ");
    editor.disabled = !model;
    editor.parentElement.querySelector("button").disabled = !model;
  }
}

export function bindEffortEditors() {
  byId("claude_desktop-mode").addEventListener("change", () => {
    syncClaudeModes();
    populateDesktopSettings("claude_desktop", "", "");
  });
  byId("claude_desktop-reply-mode").addEventListener("change", syncClaudeModes);
  for (const [provider, [modelId, effortId]] of Object.entries(fields)) {
    const select = byId(effortId);
    const details = el("details");
    const summary = el("summary", {}, local("编辑此模型的档位", "Edit efforts for this model"));
    const label = el("label", {for: effortId + "-levels"}, provider === "antigravity"
      ? local("每项填写 档位=实际模型 ID，用逗号分隔", "Comma-separated level=actual-model-id pairs")
      : local("用逗号分隔档位，例如 low, medium, high, xhigh, max", "Separate levels with commas, e.g. low, medium, high, xhigh, max"));
    const input = el("input", {id: effortId + "-levels"});
    const save = el("button", {type: "button", className: "ghost sm"}, local("保存档位（留空恢复自动）", "Save levels (empty resets)"));
    details.append(summary, label, input, save);
    const hint = el("small", {id: effortId + "-hint"});
    const after = isExternalDesktop(provider) ? byId(provider + "-custom-effort-wrap") : select;
    after.after(hint, details);
    if (isExternalDesktop(provider)) {
      select.addEventListener("change", () => {
        const custom = select.value === "__custom__";
        byId(provider + "-custom-effort-wrap").classList.toggle("hidden", !custom);
        if (custom) byId(provider + "-custom-effort").focus();
      });
      const scan = byId(provider + "-scan");
      scan.addEventListener("click", () => withBusy(scan, async () => {
        byId(provider + "-scan-status").textContent = t("scanning_btn");
        const args = effortArgs(provider);
        const key = catalogKey(args);
        try {
          catalogs[key] = await callTool("mesh_list_efforts", {...args, refresh: true});
        } finally {
          if (catalogKey(effortArgs(provider)) === key) {
            const selected = desktopModel(provider) || byId(modelId).value;
            populateDesktopSettings(provider, selected, desktopEffort(provider));
          }
        }
      }));
      byId(provider + "-custom-model").addEventListener("input", () => syncEffort(provider, ""));
    }
    const update = () => {
      if (isExternalDesktop(provider)) byId(provider + "-custom-wrap").classList.toggle("hidden", byId(modelId).value !== "__custom__");
      syncEffort(provider, "");
    };
    byId(modelId).addEventListener("input", update);
    byId(modelId).addEventListener("change", update);
    if (provider === "antigravity") byId("sub-ag-custom-model").addEventListener("input", update);
    save.addEventListener("click", () => withBusy(save, async () => {
      const model = selectedModel(provider);
      const levels = Object.create(null);
      for (const entry of input.value.split(/[,，\n]+/).map((s) => s.trim()).filter(Boolean)) {
        const parts = entry.split("=").map((s) => s.trim());
        const key = parts[0];
        if (!key || parts.length !== (provider === "antigravity" ? 2 : 1) || Object.hasOwn(levels, key)) {
          throw new Error(local("档位重复或格式错误", "Duplicate or invalid effort entry"));
        }
        levels[key] = parts[1] || (provider === "antigravity" ? "" : key);
      }
      const args = effortArgs(provider);
      const key = catalogKey(args);
      await callTool("mesh_save_efforts", {...args, model, levels});
      catalogs[key] = await callTool("mesh_list_efforts", args);
      if (catalogKey(effortArgs(provider)) === key) syncEffort(provider);
      details.open = false;
    }));
  }
}
