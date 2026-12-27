<p align="right">
  <a href="README.md">English</a> · <strong>简体中文</strong>
</p>

<p align="center">
  <sub><strong><a href="https://agenttools.cc/">Local-First Agent Toolkit</a></strong> · <a href="templates/hub">Agent Hub 模板</a> · <strong>agent-sync</strong> · <a href="https://github.com/LittlePeter52012/agent-watchdog">agent-watchdog（监军）</a> · <a href="https://github.com/LittlePeter52012/skill-router">skill-router</a></sub>
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/readme/agent-sync-hero-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/readme/agent-sync-hero-light.svg">
  <img alt="agent-sync 将一个私有 Hub 连接到多个 AI 编程 Agent" src="assets/readme/agent-sync-hero-light.svg">
</picture>

<p align="center">
  <strong>用一个私有 Hub，统一同步多个 AI 编程 Agent 的 Skills、MCP 服务、规则与能力归属。</strong>
</p>

<p align="center">
  <a href="https://github.com/LittlePeter52012/agent-sync/actions/workflows/test.yml"><img alt="Tests" src="https://img.shields.io/github/actions/workflow/status/LittlePeter52012/agent-sync/test.yml?style=flat-square&label=tests"></a>
  <a href="https://github.com/LittlePeter52012/agent-sync/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/LittlePeter52012/agent-sync?style=flat-square&color=4f46e5"></a>
  <a href="LICENSE"><img alt="Apache-2.0 License" src="https://img.shields.io/badge/license-Apache--2.0-22c55e?style=flat-square"></a>
  <img alt="Python 3.10+ 仅标准库" src="https://img.shields.io/badge/python-3.10%2B%20stdlib%20only-0891b2?style=flat-square">
  <img alt="macOS 与 Linux" src="https://img.shields.io/badge/platform-macOS%20%C2%B7%20Linux-64748b?style=flat-square">
  <img alt="本地优先" src="https://img.shields.io/badge/design-local--first-0f766e?style=flat-square">
</p>

<p align="center">
  <a href="#为什么选择-agent-sync">为什么</a> ·
  <a href="#60-秒快速开始">快速开始</a> ·
  <a href="#支持的工具">支持工具</a> ·
  <a href="#工作原理">工作原理</a> ·
  <a href="#安全设计">安全设计</a> ·
  <a href="#命令参考">命令参考</a> ·
  <a href="ROADMAP.md">路线图</a> ·
  <a href="CHANGELOG.md">更新记录</a>
</p>

---

## 为什么选择 agent-sync

在 Claude Code 里刚配好一个 MCP 服务或 Skill，切到 Codex、Cursor 又得重新配置一遍。如果图省事直接整份复制配置文件，往往会遇到更棘手的问题：

- **路径与格式分散：** 每个 Agent 存放 Skills、MCP 定义与全局规则的位置和格式各不相同。
- **插件与配置撞车：** 某个产品自带插件已经提供了某项能力，同步时再注入一份就会重复加载。
- **隐私与凭据混杂：** 共享配置、本机绝对路径与 API 密钥不该混在同一个文件或公开仓库里。

`agent-sync` 把这些分散的配置收束成一个本地优先、可审计的配置控制平面。公开仓库只包含同步器本身（Bash + Python 3.10+ 标准库，**零第三方依赖**）；你期望的共享配置保存在独立的私有 Hub 中，各产品原生插件和本机凭据继续归各自产品管理。

## 与普通同步脚本有什么不同

| 维度 | `agent-sync` 的处理方式 |
|---|---|
| **Skills** | 按 Hub 明确白名单以符号链接分发到各受支持 Agent，不干扰原生插件目录 |
| **MCP 服务** | 合并共享定义，同时保留各工具专属服务与目标端已有本地密钥 |
| **全局规则** | 按受管区块精确注入，保留你在目标文件里写的其他指令 |
| **能力归属** | 为每个目标上的每项能力裁定唯一有效提供方，避免插件与 Hub 重复暴露 |
| **安全晋升** | 对已有本机配置排序，先用 `--dry-run` 预览完整变更，显式确认后才写入 |
| **漂移诊断** | 通过 `status`、`verify`、`doctor` 与 `fix --dry-run` 定位并修复配置漂移 |

> [!NOTE]
> `agent-sync` 是**配置控制平面**，不是第二套插件管理器。Claude Code、Codex、Cursor、Gemini、VS Code 等产品的原生扩展依然由原产品负责安装与认证。

## 60 秒快速开始

**环境要求：** macOS 或 Linux，Bash、Git 与 Python 3.10+。无需 `pip install`，仅使用 Python 标准库。

### 1. 安装 CLI 并初始化私有 Hub

```bash
git clone https://github.com/LittlePeter52012/agent-sync.git ~/.local/share/agent-sync
mkdir -p ~/.local/bin
ln -sf ~/.local/share/agent-sync/bin/agent-sync ~/.local/bin/agent-sync
export PATH="$HOME/.local/bin:$PATH"   # 如 ~/.local/bin 不在 PATH 中，可写入 shell 配置

agent-sync init
```

`init` 会在 `~/.config/agent-hub` 创建一个干净、空白的私有 Hub，不会自动启用本仓库中的演示 Skills、MCP、规则或 hooks。

### 2. 从已有配置导入（或从零开始）

**如果已有某个 Agent 配好了常用环境：**

```bash
agent-sync sources
# 将 TOOL 替换为上一步推荐的来源（如 claude、codex、cursor）
agent-sync sync --from TOOL --dry-run
agent-sync sync --from TOOL
agent-sync verify --strict --scope managed
```

执行 `agent-sync sources` 时的只读输出示例：

```text
Agent Sync MCP Sources
──────────────────────────────────────────────────────────────────────────────
Source                   Ready   MCP   Shared  Local  Findings
Claude                   yes     3     0       3      —

Recommended preview: agent-sync sync --from claude --dry-run
Promotion is always explicit; agent-sync never promotes by timestamp alone.
```

**如果完全从零开始：**

```bash
# 编辑 ~/.config/agent-hub/{manifest.yaml,skills/,mcp/shared-servers.json,rules/}
agent-sync all
agent-sync verify --strict --scope managed
```

> [!TIP]
> `sources` 完全只读；`sync --from` 在写入前会先预览 MCP 的新增、修改与删除清单，不会仅凭修改时间自动覆盖。`agent-sync sync` 负责从 Hub 分发到各目标，`agent-sync all` 执行完整的 Skills + MCP + Rules 同步及受管验证门禁，`agent-sync doctor --runtime` 用于更全面的本机健康诊断。

### 可选：让 Claude Code 协助操作

本仓库同时是一个 Claude Code 插件市场。安装后自带一个 Skill，会自动执行只读诊断，凡涉及写入文件的命令都会先向你确认：

```text
/plugin marketplace add LittlePeter52012/agent-sync
/plugin install agent-sync@agent-sync
```

## 支持的工具

| 使用端 | Skills | 共享 MCP | 受管规则 | 范围说明 |
|---|:---:|:---:|:---:|---|
| **Claude Code** | ✓ | ✓ | ✓ | 通过官方用户级 MCP CLI 写入 |
| **Codex / ChatGPT** | ✓ | ✓ | ✓ | 保留产品插件与工具专属 MCP |
| **Cursor** | ✓ | ✓ | — | 已审查的产品插件可接管对应能力 |
| **VS Code / Copilot** | ✓ | ✓ | ✓ | 覆盖现有 VS Code Profiles |
| **Gemini CLI** | ✓ | ✓ | ✓ | 使用官方 `~/.agents/skills` 别名 |
| **Gemini global** | ✓ | ✓ | ✓ | 独立的全局配置面 |
| **Antigravity App** | ✓ | ✓ | 共享 | 独立的 App 配置面 |
| **Antigravity CLI（`agy`）** | ✓ | ✓ | 共享 | Antigravity 自动化的首选接口 |
| **Antigravity IDE** | ✓ | ✓ | 共享 | 独立的 IDE 配置与扩展状态 |
| **OpenCode** | ✓ | ✓ | — | OpenCode 专属编排继续由产品管理 |
| **Hermes** | ✓ | — | — | 通过原生 `skills.external_dirs` 注册 `~/.hermes/hub-skills` |
| **Multica** | 白名单 | — | 白名单 | 仅作为可选、显式启用的控制平面适配器 |

*“共享”表示 Gemini / Antigravity 系列共用同一个受管理的全局规则面，不生成重复规则文件。*

## 工作原理

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/readme/agent-sync-arch-zh-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/readme/agent-sync-arch-zh-light.svg">
  <img alt="agent-sync 四阶段同步架构：本机配置发现与预览、私有 Hub、多端适配器合并、校验与漂移修复回环" src="assets/readme/agent-sync-arch-zh-light.svg">
</picture>

Hub 存放共享配置的期望状态；各目标适配器按产品原生格式翻译写入、保留目标自有字段，并校验最终落盘结果。

## 安全设计

| 保障项 | 具体行为 |
|---|---|
| **公开工具，私有状态** | 本仓库只包含通用代码与示例；个人 Skills、MCP 定义、规则与退役清单全部留在私有 Hub 中。 |
| **凭据留在本机** | Hub 定义仅写 `${ENV_VAR}` 占位符；同步时原地保留目标端已有密钥，且不打印明文。 |
| **一项能力唯一归属** | 已审查的产品插件会在对应目标上自动抑制同能力的 Hub 配置，避免重复加载工具。 |
| **单一变更接口** | 同一对象不同时经 CLI 与 MCP 双路修改，防止互相覆盖。 |
| **执行与数据分离** | 本地运行 CLI/MCP 不等同于完全离线；工具会分别标明执行位置与云端 API 去向。 |
| **不确定即停止** | 遇到归属歧义、策略格式错误、公开/私有边界异常或未解析占位符时直接终止写入（fail closed）。 |

## 常用工作流

```bash
agent-sync status                              # 查看各工具覆盖状态概览
agent-sync ownership                           # 解释每项能力的实际提供方
agent-sync verify                              # 执行结构一致性校验
agent-sync verify --strict --scope managed     # Hub 管理范围的运行时门禁
agent-sync fix --dry-run                       # 预览有界、确定性的修复方案
agent-sync audit                               # 审计令牌、本机路径与仓库可见性
```

## 命令参考

| 分类 | 命令 | 用途 |
|---|---|---|
| **初始化与同步** | `agent-sync init` | 创建空白私有 Hub 骨架（示例按需启用） |
| | `agent-sync sources [--json]` | 对本地 MCP 来源进行只读排序 |
| | `agent-sync sync [--from TOOL] [--dry-run\|--yes]` | 分发 Hub 状态，或先显式晋升某个 MCP 来源 |
| | `agent-sync skills [--force]` | 将白名单中的 Skills 链接到受支持工具 |
| | `agent-sync mcp` | 合并共享 MCP，同时保留目标自有服务与密钥 |
| | `agent-sync rules` | 协调受管理的全局指令区块 |
| | `agent-sync all [--force]` | 完整同步 Skills + MCP + Rules，并执行受管运行时门禁 |
| **检查与审计** | `agent-sync list` / `status` | 显示覆盖范围与当前状态 |
| | `agent-sync ownership [CAPABILITY] [--target TARGET] [--json]` | 解释各目标与能力的实际提供方 |
| | `agent-sync trace mcp NAME` | 显示不含密钥的 MCP 归属与配置文件路径 |
| | `agent-sync verify [--strict] [--scope all\|managed]` | 校验结构与可选运行时健康状态 |
| | `agent-sync doctor [--runtime] [--strict] [--scope all\|managed]` | 诊断配置、能力归属与运行时健康 |
| | `agent-sync audit` | 扫描密钥、隐私路径与仓库可见性风险 |
| **修复与维护** | `agent-sync fix [--dry-run]` | 预览或执行有界、确定性的修复 |
| | `agent-sync test [--live]` | 运行 Python、语法、隐私与 Bash 测试套件（`--live` 会额外真实执行一次 `agent-sync all`） |
| | `agent-sync update [--check] [--hub] [--sync]` | 更新工具，并可选更新 Hub 与各目标端 |
| | `agent-sync pull` / `push [-m MSG]` | 拉取私有 Hub，或经隐私审计后推送私有 Hub |

## 进阶说明

<details>
<summary><strong>Gemini 与 Antigravity 配置面</strong></summary>

Gemini CLI、Gemini global、Antigravity App、Antigravity CLI 与 Antigravity IDE 是各自独立的配置消费面。独立 Antigravity CLI 命令为 `agy`；名为 `antigravity` 的可执行文件可能仅用于启动桌面应用。Skills 保持为 Hub 链接，MCP 合并保留本机服务与凭据，共享规则默认写入 `~/.gemini/GEMINI.md`。

仅修复 Antigravity 全局规则时，可执行 `agent-sync rules --target antigravity`（不会改动 Claude、Codex 或 Copilot）；普通 `agent-sync rules` 仍会同步全部规则目标。若生成的 `~/.gemini/GEMINI.md` 超过 Antigravity 单文件 24,000 字节上限，同步器会保留其中的用户自有内容，并将完整受管规则拆分到 `~/.gemini/config/rules/agent-sync-*.md`（`trigger: always_on`）。迁移前原文件会先备份到 `~/.gemini/.agent-sync-backups/`，后续同步只清理带生成头标记的旧模块；若单条规则过大或同名文件属于用户，会直接停止，不会截断或覆盖。

</details>

<details>
<summary><strong>插件与能力归属</strong></summary>

目标选择支持 `auto`、`hub`、`plugin:<id>`、`target:<provider>` 与 `disabled`。`auto` 只接受经过审查且具备当前启用证据的提供方。遇到显式归属缺失、多个已审查提供方冲突、策略格式错误或产品状态不明确时，系统会报错而非静默重复注入。`agent-sync` 不负责安装、卸载或认证产品插件。

</details>

<details>
<summary><strong>本机专属策略（Host-local policy）</strong></summary>

部分决策只适用于某一台设备而不属于共享 Hub。`~/.config/agent-sync/host-policy.json` 允许仅在本机为指定目标停用某项 Hub 能力（例如 Hub 选定的产品插件在这台机器上未安装，且你不希望退回 Hub MCP）。该文件位于 Hub 与工具目录之外，不会被分发，`agent-sync deploy` 也不会携带或覆盖它。示例见 [`examples/host-policy.json`](examples/host-policy.json)：

```json
{
  "schema_version": 1,
  "capability_ownership": {
    "capabilities": {
      "<capability>": {
        "targets": {
          "<target>": { "selection": "disabled", "reason": "<原因>" }
        }
      }
    }
  }
}
```

目前只支持 `"selection": "disabled"`，`reason` 必填，且能力名必须存在于 Hub 策略中。这类目标会解析为带原因的 `disabled-on-host`，`sync`、`verify` 与 `doctor` 均视为已满足。文件格式无效时，`agent-sync sync` 会在写入前停止。

</details>

<details>
<summary><strong>Multica 与远程 SSH 部署</strong></summary>

`agent-sync multica` 默认只读；`--apply` 仅按私有 Hub 修改白名单中的 Multica Skills、任务分配与 Squad 字段。常规 `sync`、`all` 和 `fix` 不会调用它。

`agent-sync deploy HOST` 先执行只读 SSH 预检。显式传入 `--apply` 时会流式传输已提交的工具与 Hub 归档、保留远端备份并执行同步，不复制任何产品凭据。

</details>

<details>
<summary><strong>经审查的 MCP 依赖维护</strong></summary>

```bash
agent-sync deps check --json
# 审查官方发布说明与兼容性后再固定版本
agent-sync deps pin SERVER VERSION --dry-run
agent-sync deps pin SERVER VERSION --apply
agent-sync deps smoke SERVER --target cursor
agent-sync test
agent-sync sync
```

`all` 只读取缓存的依赖建议，不会自行发现、批准或升级版本。

</details>

## 私有 Hub 目录结构

```text
~/.config/agent-hub/
├── manifest.yaml              # 明确的 Skill 白名单，支持按目标排除
├── skills/<name>/SKILL.md     # 共享 Skills
├── mcp/
│   ├── shared-servers.json    # 使用 ${ENV_VAR} 占位符的共享 MCP 定义
│   └── retired-servers.json   # 需要清理的已退役服务名
├── policies/tool-scopes.json  # 能力归属策略
├── multica/desired-state.json # 可选的显式 Multica 控制面配置
└── rules/*.md                 # 受管理的全局规则
```

**环境变量：**
- `AGENT_HUB_ROOT` — 私有 Hub 路径（默认 `~/.config/agent-hub`）
- `AGENT_SYNC_HOME` — 工具安装路径（通常自动检测）

## 相关项目

> **一次配置，多端协作，始终可控。**  
> 用 `agent-sync init` 创建自己的私有 **Agent Hub**，由开源的 **`agent-sync`** 将配置同步到各个 AI 编程工具，再用开源的 [`agent-watchdog`](https://github.com/LittlePeter52012/agent-watchdog) 配合监军规则：CLI 负责在一轮结束或掉线时发唤醒线索，另一订阅的监军 AI 逐条核对需求、打回漏项并复验（全部通过结案，同错 2 次升级交用户）。可选伴侣：[`skill-router`](https://github.com/LittlePeter52012/skill-router) 帮 Agent 在 `<50ms` 内发现本地技能。

<p align="center">
  <img alt="Local-First Agent Toolkit 系列全景：私有 Agent Hub、agent-sync、agent-watchdog 监军与可选伴侣 skill-router" src="assets/readme/toolkit-series-zh.png" width="100%">
</p>

| 组件 | 可见性 | 在系列中的角色 |
|---|---|---|
| [Agent Hub](templates/hub)（`~/.config/agent-hub`） | **私有**（留在本机） | **定义：** 由 `agent-sync init` 初始化的个人 Skill 白名单、共享 MCP 定义、规则与归属策略 |
| **`agent-sync`**（本仓库） | 开源 | **分发：** 从单一私有 Hub 向 8+ 款 AI 编程工具安全分发 Skills、MCP 与规则 |
| [agent-watchdog](https://github.com/LittlePeter52012/agent-watchdog)（监军） | 开源 | **守护：** CLI 钩子+本地探活发唤醒线索，另一订阅的监军 AI 按规则核对需求、打回漏项并复验（通过结案，同错 2 次升级交用户） |
| [skill-router](https://github.com/LittlePeter52012/skill-router)（`skrt`） | 开源 · 可选 | **发现：** 索引同步后的本地 Skill 目录，`<50ms` 路由 300+ Skills |

`agent-sync` 自身不保存任何 Hub 内容，请将 Hub 放在私有仓库中。`skrt` 无需访问 Hub——在 `agent-sync` 将 Skills 链接到 `~/.agents/skills` 等目录后，`skrt` 直接读取这些目录即可。`agent-watchdog` 可独立使用，也可借助 `agent-sync` 将其 Skill 与规则预设分发到各端。

## 参与贡献与安全

请保持公开变更是通用且可复现的。开发测试与 PR 检查清单见 [CONTRIBUTING.md](CONTRIBUTING.md)，维护重点与演进方向见 [ROADMAP.md](ROADMAP.md)。提交前运行 `agent-sync test` 与 `agent-sync audit`，严禁提交个人 Hub 内容、凭据、机器专属绝对路径或产品认证状态。安全问题反馈见 [SECURITY.md](SECURITY.md)。

## 许可证

`agent-sync` 当前 `main` 分支采用 [Apache License 2.0](LICENSE)（`Apache-2.0`）开源，署名信息见 [NOTICE](NOTICE)。
Copyright © 2026 LittlePeter52012.

依据 Apache License 2.0 第 4 条：仅限本机私下使用或修改不触发再分发通知要求；对外再分发时须附带 [LICENSE](LICENSE) 副本、在修改文件中显著标注变更，并在源码形式中保留适用的版权与署名声明；对外分发衍生作品时，须在随附 `NOTICE` 文件、随附源码或文档、或程序通常展示第三方声明的界面之一中保留 [NOTICE](NOTICE) 内的适用署名信息（`NOTICE` 仅作信息说明，不对许可证附加额外条件）。本协议不授予作者商标权（第 6 条）。

将 `agent-sync` 作为独立工具运行，独立项目仍适用各自的许可证。此前按 MIT（含 `v1.15.0`）或 `AGPL-3.0-only` 发布的版本继续适用各发布标签对应的原 `LICENSE`。
