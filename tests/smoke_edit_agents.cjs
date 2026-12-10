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
      const projects = {test: {display_name:"Test", workspace_path:"/work", collaborators,
        controller:{account_id:"controller-offline", account_number:1, label:"Controller"}}};
      window.addEventListener("message", ({source, data:m}) => {
        if (!m.method) return;
        let r = {};
        if (m.method === "ui/initialize") r = {locale: "zh-CN"};
        if (m.method === "tools/call") {
          const {name, arguments:a} = m.params;
          if (name === "mesh_list_projects") r = {projects};
          if (name === "mesh_list_models") r = {models: {f:{name:"Fable", model_id:"fable", thinking_level:"max"}}};
          if (name === "mesh_list_efforts") r = {models:{},suggested:["high","xhigh","max"]};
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
      if (type === "claude_desktop") await page.fill("#claude_desktop-model", "claude-fable-5-2");
      await click("confirm-add-agent-btn");
    }
    await edit(4);
    await page.uncheck("#codex_desktop-auto-send");
    await click("confirm-add-agent-btn");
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
    assert.equal(saved[5].type, "claude_desktop");
    assert.equal(saved[5].desktop_auto_send, false);
    assert.equal(saved[5].model, "claude-fable-5-2");
    assert.equal(await host.evaluate(() => window.saved.controller.account_id), "controller-offline");
    assert.deepEqual(errors, []);
    console.log("Browser passed: literal efforts, edit/cancel, persisted settings, offline entries and both standalone desktops.");
  } finally {
    await browser.close();
  }
}
main().catch((err) => {console.error(err); process.exitCode = 1;});
