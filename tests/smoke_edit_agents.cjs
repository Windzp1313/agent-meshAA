// Run with playwright-core on NODE_PATH and CHROME_BIN set to a Chromium executable.
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { chromium } = require("playwright-core");
const view = path.resolve(__dirname, "../plugins/agent-mesh/view");

async function main() {
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN, headless: true });
  try {
    const host = await browser.newPage({locale: "zh-CN"});
    host.setDefaultTimeout(5000);
    const errors = [];
    host.on("pageerror", (error) => errors.push(error.message));
    await host.route("http://mesh.test/**", async (route) => {
      const url = new URL(route.request().url());
      if (url.pathname === "/") {
        return route.fulfill({contentType:"text/html", body:'<iframe style="width:100vw;height:100vh" src="/index.html"></iframe>'});
      }
      const file = path.join(view, url.pathname);
      const type = {".js":"application/javascript", ".css":"text/css", ".html":"text/html"}[path.extname(file)];
      if (!type) return route.fulfill({status: 404});
      await route.fulfill({contentType: type, body: await fs.readFile(file)});
    });
    // Supply only the public panel messages. Never call an actual model or touch a real project.
    await host.addInitScript(() => {
      if (window.parent !== window) return;
      const collaborators = [
        {type:"openai_compat", id:"saved-api", model_ref:"f", label:"Fable"},
        {type:"codex", id:"saved-codex", label:"Server", workspace_path:"/work", model:"offline", thinking_level:"xhigh", sandbox_mode:"workspace-write"},
        {type:"antigravity", id:"saved-ag", label:"AG", project_id:"pid", model:"custom/old", thinking_level:"special"},
        {type:"claude_instance", id:"saved-instance", account_id:"in2", account_number:2, label:"#2", model:"opus", thinking_level:"max", workspace_path:"/work", has_code_access:true},
      ];
      window.desktopScans = [];
      window.retryCalls = [];
      window.restoreCalls = [];
      const projects = {test: {display_name:"Test", workspace_path:"/work", collaborators,
        controller:{account_id:"controller-offline", account_number:1, label:"Controller"}}};
      window.addEventListener("message", ({source, data:m}) => {
        if (!m.method) return;
        let r = {};
        if (m.method === "ui/initialize") r = {locale: "zh-CN"};
        if (m.method === "tools/call") {
          const {name, arguments:a} = m.params;
          if (name === "mesh_panel_inbox") {
            r = {pending: [{conversation_id:"draft-1", provider:"claude_desktop", title:"Pending",
              desktop_can_retry: window.retryCalls.length === 0, last_step_index:2},
              {conversation_id:"draft-2", provider:"claude_desktop", title:"Already submitted", desktop_can_retry:false}]};
          }
          if (name === "mesh_restore_desktop_defaults") {
            window.restoreCalls.push(a);
            r = {desktop_restore_status:"restored"};
          }
          if (name === "mesh_retry_desktop_draft") {
            window.retryCalls.push(a);
            r = {sent:true, instruction:"已发送"};
          }
          if (name === "mesh_list_projects") r = {projects};
          if (name === "mesh_list_models") r = {models: {f:{name:"Fable", model_id:"fable", thinking_level:"max"}}};
          if (name === "mesh_list_efforts") {
            if (["claude_desktop", "codex_desktop"].includes(a.provider)) {
              if (a.refresh) window.desktopScans.push([a.provider,a.desktop_mode]);
              r = a.provider === "codex_desktop"
                ? {models:{ "desktop-alpha": {low:"low",max:"max"}, "desktop-beta": {high:"high"} },labels:{"desktop-alpha":"Alpha"},suggested:[]}
                : a.desktop_mode === "chat" ? {models:{"chat-fixture": {max:"max"}},suggested:[]}
                : {models: a.refresh ? { "code-fixture": {low:"low",high:"high"} } : {},suggested:[]};
            } else r = {models:{},suggested:["high","xhigh","max"]};
          }
          if (name === "mesh_discover_projects") r = {workspace_projects:[{name:"Work",path:"/work"}]};
          if (name === "mesh_save_project") window.saved = projects[a.key] = a;
          r = {content:[{type:"text", text:JSON.stringify(r)}]};
        }
        source.postMessage({id:m.id,result:r}, "*");
      });
    });
    await host.goto("http://mesh.test/");
    const page = host.frames().find((f) => f.url().endsWith("/index.html"));
    const click = (id) => page.locator("#" + id).click();
    const list = page.locator("#draft-agent-list .agent-item");
    const edit = (index) => list.nth(index).getByRole("button", {name:"编辑"}).click();
    await page.locator("#project-list").getByRole("button", {name:"编辑"}).click();
    assert.match(await list.nth(0).textContent(), /max/);
    assert.match(await list.nth(1).textContent(), /xhigh/);
    await edit(1);
    assert.equal(await page.locator("#sub-codex-model").inputValue(), "offline");
    await page.selectOption("#sub-codex-thinking", "max");
    await click("cancel-add-agent-btn");
    assert.match(await list.nth(1).textContent(), /xhigh/);
    await edit(1);
    await page.selectOption("#sub-codex-thinking", "max");
    await click("confirm-add-agent-btn");
    assert.match(await list.nth(1).textContent(), /max/);
    await edit(0);
    await page.selectOption("#sub-api-thinking", "xhigh");
    await click("confirm-add-agent-btn");
    assert.match(await list.nth(0).textContent(), /xhigh/);
    await edit(2);
    assert.equal(await page.locator("#sub-ag-custom-model").inputValue(), "custom/old");
    assert.equal(await page.locator("#sub-ag-thinking").inputValue(), "special");
    await click("confirm-add-agent-btn");
    await edit(3);
    assert.equal(await page.locator("#sub-claude-model").inputValue(), "opus");
    await click("confirm-add-agent-btn");
    for (const type of ["codex_desktop", "claude_desktop"]) {
      await click("open-add-agent-btn");
      await page.locator('[data-provider="' + type + '"]').click();
      assert.equal(await page.isChecked("#" + type + "-auto-send"), type === "codex_desktop");
      await page.fill("#" + type + "-label", "My " + type);
      assert.equal(await page.locator("#" + type + "-model").inputValue(), "");
      assert.equal(await page.locator("#" + type + "-thinking").inputValue(), "");
      if (type === "codex_desktop") {
        await page.selectOption("#codex_desktop-model", "desktop-alpha");
        await page.selectOption("#codex_desktop-thinking", "max");
        await page.selectOption("#codex_desktop-model", "desktop-beta");
        assert.equal(await page.locator("#codex_desktop-thinking").inputValue(), "");
        assert.deepEqual(await page.locator("#codex_desktop-thinking option").evaluateAll(opts => opts.map(x => x.value)), ["","high"]);
        await page.selectOption("#codex_desktop-model", "desktop-alpha");
        await page.selectOption("#codex_desktop-thinking", "max");
      } else {
        assert.deepEqual(await host.evaluate(() => window.desktopScans), []);
        assert.equal(await page.locator("#claude_desktop-mode").inputValue(), "code");
        assert.equal(await page.locator("#claude_desktop-reply-mode").inputValue(), "native");
        assert.equal(await page.locator("#claude_desktop-reply-mode").isDisabled(), true);
        await page.selectOption("#claude_desktop-mode", "chat");
        assert.equal(await page.locator("#claude_desktop-reply-mode").isEnabled(), true);
        await page.selectOption("#claude_desktop-reply-mode", "mcp");
        await page.selectOption("#claude_desktop-model", "chat-fixture");
        await page.selectOption("#claude_desktop-mode", "code");
        assert.equal(await page.locator("#claude_desktop-reply-mode").inputValue(), "native");
        assert.equal(await page.locator("#claude_desktop-model").inputValue(), "");
        assert.equal(await page.locator('#claude_desktop-model option[value="chat-fixture"]').count(), 0);
        await page.selectOption("#claude_desktop-model", "__custom__");
        await page.fill("#claude_desktop-custom-model", "code-fixture");
        await page.selectOption("#claude_desktop-thinking", "__custom__");
        await page.fill("#claude_desktop-custom-effort", "high");
        await click("claude_desktop-scan");
        await page.waitForFunction(() => document.querySelector("#claude_desktop-model").value === "code-fixture");
        assert.equal(await page.locator("#claude_desktop-thinking").inputValue(), "high");
        assert.deepEqual(await host.evaluate(() => window.desktopScans), [["claude_desktop","code"]]);
      }
      await click("confirm-add-agent-btn");
    }
    await edit(4);
    assert.equal(await page.locator("#codex_desktop-thinking").inputValue(), "max");
    await page.uncheck("#codex_desktop-auto-send");
    await click("confirm-add-agent-btn");
    await edit(5);
    assert.equal(await page.locator("#claude_desktop-thinking").inputValue(), "high");
    await page.selectOption("#claude_desktop-mode", "chat");
    assert.equal(await page.locator('#claude_desktop-model option[value="code-fixture"]').count(), 0);
    await page.selectOption("#claude_desktop-reply-mode", "mcp");
    await click("cancel-add-agent-btn");
    assert.match(await list.nth(5).textContent(), /Code.*code-fixture.*high/);
    await click("save-project-btn");
    await host.waitForFunction(() => !!window.saved);
    const saved = await host.evaluate(() => window.saved.collaborators);
    assert.equal(saved.length, 6);
    assert.equal(saved[0].id, "saved-api");
    assert.equal(saved[0].effort_override, "xhigh");
    assert.equal(saved[1].id, "saved-codex");
    assert.equal(saved[1].thinking_level, "max");
    assert.equal(saved[1].sandbox_mode, "workspace-write");
    assert.equal(saved[1].label, "Server");
    assert.equal(saved[2].model, "custom/old");
    assert.equal(saved[3].workspace_path, "/work");
    assert.equal(saved[4].workspace_path, "/work");
    assert.equal(saved[4].desktop_auto_send, false);
    assert.equal(saved[4].model, "desktop-alpha");
    assert.equal(saved[4].thinking_level, "max");
    assert.equal(saved[5].type, "claude_desktop");
    assert.equal(saved[5].desktop_auto_send, false);
    assert.equal(saved[5].desktop_mode, "code");
    assert.equal(saved[5].desktop_reply_mode, "native");
    assert.equal(saved[5].model, "code-fixture");
    assert.equal(saved[5].thinking_level, "high");
    assert.equal(await host.evaluate(() => window.saved.controller.account_id), "controller-offline");
    await click("open-inbox-btn");
    const retry = page.getByRole("button", {name:"重试发送原草稿"});
    await retry.waitFor();
    assert.equal(await retry.count(), 1);
    assert.deepEqual(await host.evaluate(() => window.retryCalls), []);
    await page.getByLabel("回复后恢复项目默认模型及思考等级").check();
    await retry.click();
    await retry.waitFor({state:"detached"});
    assert.deepEqual(await host.evaluate(() => window.retryCalls),
      [{conversation_id:"draft-1", restore_after_reply:true, expected_step:2}]);
    await page.evaluate(async () => {
      const {desktopActions} = await import("./js/desktop-chat.js");
      const panel = desktopActions({provider:"claude_desktop", status:"completed", conversation_id:"finished"}, async () => {});
      document.body.append(panel);
      panel.querySelectorAll("button")[1].click();
    });
    await host.waitForFunction(() => window.restoreCalls.length === 1);
    assert.deepEqual(await host.evaluate(() => window.restoreCalls), [{conversation_id:"finished"}]);
    assert.equal(await host.evaluate(() => window.retryCalls.length), 1);
    assert.deepEqual(errors, []);
    console.log("Browser passed: project agents, Code/Chat modes, isolated model catalogs, reply preferences and desktop settings.");
  } finally {
    await browser.close();
  }
}
main().catch((err) => {console.error(err); process.exitCode = 1;});
