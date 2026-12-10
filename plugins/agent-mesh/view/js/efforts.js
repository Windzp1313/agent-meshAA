import { getLang, t } from "./i18n.js";
import { callTool } from "./rpc.js";
import { el, state, withBusy } from "./state.js";

const catalogs = {};
const fields = {
  codex: ["sub-codex-model", "sub-codex-thinking"],
  antigravity: ["sub-ag-model", "sub-ag-thinking"],
  claude_instance: ["sub-claude-model", "sub-claude-thinking"],
  openai_compat: ["m-id", "m-thinking"],
};

const byId = (id) => document.getElementById(id);
const local = (zh, en) => getLang() === "zh" ? zh : en;

function selectedModel(provider) {
  let model = byId(fields[provider][0]).value.trim();
  if (provider === "codex" && !model) model = state.codexDefaultModel;
  if (provider === "antigravity" && model === "__custom__") model = byId("sub-ag-custom-model").value.trim();
  return model;
}

export async function loadEfforts(refresh = false) {
  await Promise.all(Object.keys(fields).map(async (provider) => {
    catalogs[provider] = await callTool("mesh_list_efforts", {provider, refresh});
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
  for (const provider of Object.keys(fields)) syncEffort(provider);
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
  const data = catalogs[provider] || {};
  const configured = Object.hasOwn(data.models || {}, model) ? data.models[model] : null;
  const levels = configured ? Object.keys(configured) : (data.suggested || []);
  const previous = preferred === undefined ? field.value : preferred;
  fillLevels(field, levels, previous, t("follow_default"), preferred !== undefined);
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
    select.after(hint, details);
    const update = () => syncEffort(provider, "");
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
      await callTool("mesh_save_efforts", {provider, model, levels});
      catalogs[provider] = await callTool("mesh_list_efforts", {provider});
      syncEffort(provider);
      details.open = false;
    }));
  }
}
