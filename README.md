# Agent Mesh

> Multi-AI background orchestration plugin for **Claude Cage** (`>= 0.2.0`).  
> 多 AI 协作插件，支持后台执行和外部桌面聊天。桌面模式会打开客户端窗口。

---

## 核心特性 / Features

- **开箱即用的内置引擎 / Embedded Zero-Setup Backend**  
  纯 Python 3 标准库实现，模块化架构（`mesh_core/` + `providers/` 适配器注册表），多线程并发 MCP 服务，等待回复不阻塞 UI 与接力信箱。
- **自定义推理 API 模型 / Custom OpenAI-Compatible APIs**  
  在右上角「模型设置」集中管理 DeepSeek、OpenAI、OpenRouter、Ollama 等任意兼容接口（强制仅允许 `https://` 或本机回环地址）；支持按模型编辑可用思考等级并设置默认值。API Key 隔离存储于本机 `~/.agent-mesh/secrets.json`（POSIX `0600` 原子创建、Windows 当前用户 ACL 收紧）。
- **本机 Codex CLI / Local Codex CLI**
  跨平台自动发现本机 Codex CLI / Codex Desktop（含 Windows / macOS Homebrew / nvm / fnm / Linux）、项目列表与模型，通过 `codex app-server --stdio`（带 `codex exec` 回退）无鼠标后台执行。**默认安全模式为 `read-only`（只读审查）**，需修改代码时可按项目显式切换为 `workspace-write`。
- **多桌面实例协作与协作信箱 / Multi-Instance Relay Inbox**  
  主界面直达「协作信箱」实时角标，支持在面板内直接查看并回复待接力任务（`mesh_check_inbox` / `mesh_reply_inbox`），也支持通过环境变量配置本地 CLI 直接执行。
- **可选 Antigravity 桌面联动 / Optional Antigravity Integration**  
  自动探测本机可选的 Antigravity Sidecar 桥接服务；无需 Antigravity 时插件依然保持在线可用。
- **分页历史、安全 Markdown 与任务取消 / Paginated History & Task Cancel**  
  支持按项目、日期（`YYYY-MM-DD`）、协作 AI、关键词分页查询（每页 10 条），采用纯 DOM 安全 Markdown 渲染回复与折叠思考过程，并支持随时中止运行中的后台任务（`mesh_cancel_conversation`）。

---

## 使用独立桌面客户端

1. 打开项目的「编辑」。在已有协作者旁点「编辑」，修改后点「应用修改」，再保存项目。思考等级直接显示提供方的英文值，例如 `high`、`xhigh` 和 `max`。
2. 通过「添加协作 AI」分别添加 **Codex Desktop** 或 **Claude Desktop**。两者会打开本机客户端。原有 Codex、桌面实例和 API 模型仍可单独使用。给桌面协作者取容易区分的名称，派单时告诉主控该名称。
3. Codex Desktop 会在选择的工作区打开带标记的草稿。可在协作者设置里关闭自动发送。插件在能核实草稿、原生会话和最终回复时自动回传；无法核实时会保留草稿并提示。桌面端接续写入使用客户端，历史查询使用只读接口。
4. 在 Codex Desktop 和 Claude Desktop 的协作者设置中可以选择模型与思考等级，也可以选「跟随客户端」。Claude 的「检测客户端模型」会读取已打开客户端的模型菜单。派单时插件在目标草稿上选择并核对设置；无法确认时保留草稿。例如可给 Claude Desktop 选择 `claude-fable-5-2`，保留手动发送，先在客户端检查。切换账户、开启模型或计费由客户端管理。通过 API 协作者提交过的消息不会导入桌面历史。绑定链接时请用自己的 `https://claude.ai/chat/<UUID>`，不要提供公开分享链接。
5. 在「会话」详情或「协作信箱」可绑定或打开原聊天。如果自动回传不可用，可将客户端回复贴回信箱。「复制完整草稿」会保留用于关联这一轮的标记。桌面自动操作依赖 Windows 的可访问性控件、PowerShell 7 和已识别的应用。无法唯一确认时请在客户端操作。

Claude Desktop 需要加载本地回复工具才能把回答交还给主控。将以下命令的两个路径替换为**当前外部 Claude Desktop 使用的配置文件**和**实际已安装插件目录**。注册仅添加 `agentmesh1-reply`，工具只接受对应未完成轮次的一次性回执。保留现有配置并在变更前备份，重开 Claude Desktop 后生效。

```shell
python scripts/register_desktop_reply.py --config "<desktop-profile>/claude_desktop_config.json" --plugin-dir "<installed-plugin>"
```

运行 `python scripts/package_plugin.py --alias agentmesh1` 可同时生成原名和独立命名的插件包。两版共享项目数据，含新桌面协作者的项目请在新版编辑。

桌面链接的支持范围见 [Codex 桌面文档](https://learn.chatgpt.com/docs/app/commands) 和 [Claude Desktop 帮助](https://support.claude.com/en/articles/14729294-open-claude-desktop-with-a-link)。

## 界面预览 / Screenshots

| 插件详情（17 工具 · 3 权限 · 无设置） | 主界面（浅色模式 · 双行卡片 · 协作信箱入口） |
| --- | --- |
| ![Plugin Loaded](docs/screenshots/01-plugin-loaded.jpg) | ![Main Dashboard Light](docs/screenshots/02-main-dashboard-light.png) |

| 模型设置（深色模式 · HTTPS / 本机校验） | 创建协作项目（深色模式） |
| --- | --- |
| ![Model Settings Dark](docs/screenshots/03-model-settings-dark.png) | ![Create Project Dark](docs/screenshots/04-create-project-dark.png) |

| 添加 4 路 AI 协作者（弹窗内步进视图） | 协作信箱（待接力回复 · 深色模式） |
| --- | --- |
| ![Add Agent Step Dark](docs/screenshots/05-add-agent-step-dark.png) | ![Relay Inbox Dark](docs/screenshots/06-relay-inbox-dark.png) |

---

## 目录结构 / Repository Layout

```text
agent-mesh/
├── plugins/
│   └── agent-mesh/          # 可直接提交至 Lee-xeo/cage-plugins/plugins/agent-mesh/
│       ├── plugin.json
│       ├── i18n.json
│       ├── icon.svg
│       ├── README.md
│       ├── server.py
│       ├── mesh_core/
│       │   ├── security.py
│       │   ├── storage.py
│       │   ├── discovery.py
│       │   ├── orchestrator.py
│       │   └── providers/
│       │       ├── base.py
│       │       ├── openai_compat.py
│       │       ├── codex.py
│       │       ├── claude_instance.py
│       │       └── antigravity.py
│       └── view/
│           ├── index.html
│           ├── style.css
│           └── js/
│               ├── rpc.js
│               ├── i18n.js
│               ├── markdown.js
│               ├── state.js
│               ├── providers.js
│               ├── modals.js
│               └── main.js
├── sidecar/                 # 可选：Antigravity Sidecar 桥接脚本
│   ├── bridge_sidecar.py
│   └── sidecar.json
├── scripts/
│   ├── install_local.py     # 本地一键安装（自动探测 CageData）
│   └── package_plugin.py    # 规范校验 + 打包 dist/agent-mesh-*.zip
├── LICENSE
└── README.md
```

---

## 安装方式 / Installation

### 方式 1：从插件市场安装
在 Claude Cage 左侧栏打开 **插件 → 插件市场**，搜索 **`Agent Mesh`** 点击安装即可。

### 方式 2：本地一键安装 / Local Install
```bash
python scripts/install_local.py
```
脚本会自动探测本机 Cage 数据目录（Windows / macOS / Linux），将插件安装到 `<CageData>/plugins/agent-mesh` 并执行 MCP 自检。

---

## MCP 工具列表 / MCP Tools

| Tool | Visibility | Description |
|---|---|---|
| `mesh_health` | model, app | 检查引擎状态、当前工作目录、待处理信箱数与连通性 |
| `mesh_list_projects` | model, app | 列出所有已配置的协作项目及协作者 |
| `mesh_discover_projects` | app only | 面板 UI 专用：发现本地工作区、Codex、桌面实例与 Antigravity 项目 |
| `mesh_save_project` / `mesh_bind_project` / `mesh_unbind_project` | app only | 创建、更新或删除协作项目 |
| `mesh_list_models` | model, app | 列出已保存的 API 模型（不含明文 Key） |
| `mesh_save_model` / `mesh_delete_model` | app only | 保存或删除 API 模型配置 |
| `mesh_create_conversation` | model, app | 无鼠标后台发起新协作会话（支持 `target` 与工作区内 `prompt_file`） |
| `mesh_send_message` | model, app | 向已有会话发送追问消息（支持工作区内 `message_file`） |
| `mesh_wait_reply` | model, app | 并发等待并获取最新回复（不阻塞其他请求） |
| `mesh_cancel_conversation` | model, app | 取消运行中的后台任务并终止子进程/请求 |
| `mesh_get_history` | model, app | 读取完整多轮对话及思考过程 |
| `mesh_list_conversations` | model, app | 按项目、日期、协作者、关键词分页查询历史会话 |
| `mesh_check_inbox` / `mesh_reply_inbox` | model, app | 协作信箱查收与接力回复 |

---

## 模型与思考等级（1.1）

- 在协作者的模型选择框或 API 模型设置里先选模型，再选思考等级。「编辑此模型的档位」可添加或替换选项；清空后点保存恢复自动发现。自定义配置按提供方与模型 ID 保存在 `~/.agent-mesh/model_efforts.json`。编辑档位不会修改账号权限。
- Codex 从当前 Codex 配置指定的模型目录及 `models_cache.json` 读取每个模型支持的档位。Antigravity 从可用的 `agy models` 命令识别模型和变体；当 CLI 未安装或账号目录不匹配时，可手动填写形如 `high=gemini-4-neon-high, xhigh=gemini-4-neon-xhigh` 的映射。只有真实的模型 ID 会发给 Sidecar。兼容 API 支持自定义 `reasoning_effort` 值；若上游拒绝，不会丢掉这个参数后重试。原有的多实例接力模式仍由收件人处理。独立桌面协作者会核对原生选择器。主控可给 `mesh_create_conversation` 或 `mesh_send_message` 传 `model` 和 `thinking_level`；追问的 `scope=conversation` 会保存已核实的设置，`scope=turn` 只用于本轮，下一次插件派单恢复原设置。临时覆盖需要能确认原设置。
- 对主控说「在原来的 Codex 会话里，这一轮用 ultra」或「从下一轮起，这条会话都用这个模型和 high 档」。主控可先调用 `mesh_list_efforts`，再使用 `mesh_send_message` 的 `model`、`thinking_level` 与 `scope`（`turn` 或 `conversation`）。未指定时保留会话默认值。API 会话始终使用原来的服务地址和密钥。改变模型不会迁移到另一个提供方，也不会重启正在生成的轮次。
- 给已有 Antigravity 会话切换模型需要同步更新 Antigravity 托管的 `sidecar/bridge_sidecar.py` 并重启该 Sidecar。插件 ZIP 不含 Sidecar。若会话原本没有显式模型，先通过 `scope=conversation` 设置一个模型，以便临时切换后还原。
- 通过 `python -m unittest discover -s tests -v` 运行隔离的离线测试，再用 `python scripts/package_plugin.py` 验证并打包。现有 Codex 会话若被其他进程占用，必须先释放才可续聊。

## License

[MIT](LICENSE)
