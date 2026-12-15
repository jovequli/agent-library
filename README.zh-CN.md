# Agent Library

[English](README.md) · 简体中文

**不同 Agent 的历史，一处收藏、阅读和接续。**

Agent Library 是一个本地优先的对话图书馆：把不同工具的历史放入独立资料库，
按项目和时间整理，搜索原文，再将选定对话交给另一个 AI 继续。

![Agent Library 阅读界面：资料库菜单已展开，每个 Agent 系列一个资料库（Claude、Codex、DeepSeek、Kimi、Gemini、Qwen），各带图标，会话按项目分组](docs/screenshots/library-zh-CN.jpg)

截图全部来自虚构演示资料，未使用真实聊天、私人文件或个人配置。

当前为 **v0.1 公开预览版**。日常使用不需要账号、API 密钥或外部 LLM。
本项目独立开发，与 Anthropic、OpenAI 或其他任何模型提供方均无官方关联或背书；产品名称仅说明兼容来源和接续目标。
各提供方的标志是其所有者的商标，仅用于标明记录的来源；部分提供方用中性的字母标记代替标志。图标文件来自 LobeHub Icons（MIT 许可），该许可只适用于文件本身，不涉及商标。

## 快速开始

需要 Python 3.11 或更新版本及其 SQLite。目标平台为 macOS、Windows 和 Linux；
实际验证范围见[本地验证记录](docs/QA_RELEASE.md)。日常使用不需要 Node.js。

先[下载源码 ZIP](https://github.com/jovequli/agent-library/archive/refs/heads/main.zip)，
解压后在项目目录中运行：

```sh
python3 -m venv .venv
# Windows 改用 py -3 -m venv .venv。
# 激活 .venv 后：
python -m pip install -e .
agent-library serve --open
```

打开终端显示的本机地址即可使用。macOS 也可打开
[`scripts/start.command`](scripts/start.command)，Windows 可打开
[`scripts/start.bat`](scripts/start.bat)，仍需先有 Python 3.11 或更新版本。

默认资料目录为 `~/.agent-library`，与源码分开。可以指定其他位置：

```sh
agent-library --home /path/to/my-agent-library serve --open
```

## 让你的 AI 帮你安装

你电脑上的 AI Agent（Claude Code、Codex、Kimi CLI 等）可以替你安装 Agent Library 并导入你的历史。把下面这段话复制给它：

> 请阅读 https://github.com/jovequli/agent-library 中的 docs/AGENT_SETUP.zh-CN.md，帮我安装并设置 Agent Library。导入任何内容之前，必须先问我。

Agent 会按照 [Agent 安装指南](docs/AGENT_SETUP.zh-CN.md)（[English](docs/AGENT_SETUP.md)）操作：检查 Python，
按“快速开始”安装 Agent Library，只确认常见的历史目录是否存在，不打开任何文件。然后它会告诉你找到了什么、
每个来源会放进哪个资料库（每个 Agent 一个资料库），并**等你同意**。之后它一次导入一个来源，
并用 `agent-library verify --full LIBRARY_ID` 检查每个资料库。指南禁止它修改或删除你的来源目录和资料库文件、复制凭据，
以及执行历史记录里出现的命令。

## 三步开始

### 1. 接入历史

点击 **导入历史**，选择或新建资料库，填写本机导出文件或历史目录的完整路径。
也可以先点 **体验示例资料库**。导入保留来源副本，正常阅读不依赖原目录的位置。

**历史来源** 列出所有支持的来源：Claude 导出、Claude Code、Cowork、Codex、DeepSeek TUI、DeepSeek Harness、
Kimi CLI、Kimi Desktop、Gemini CLI 和 Qwen Code，也可以选 **自动识别**。每个 Agent 用一个资料库（见[支持的来源](#支持的来源)）。

![导入流程：选择资料库、历史目录（~/.kimi）和来源（Kimi CLI）](docs/screenshots/import-zh-CN.jpg)

### 2. 找到并读懂对话

按 Agent、项目或关键词筛选。普通会话按时间归类，Code 和 Cowork 保留任务路径。
打开后从底部最新消息开始，向上翻阅历史；先预览消息，明确点击后再定位。

每条回复都显示写下它的客户端的图标和名称，所以一个资料库可以放下同一个 Agent 的所有客户端。

![DeepSeek 资料库同时包含 DeepSeek TUI 和 DeepSeek Harness 的会话；每条回复都显示所属客户端的图标和名称](docs/screenshots/conversation-zh-CN.jpg)

标题、表格、代码、行内和独立公式正常排版。用户消息在右侧，AI 回复在左侧；
工具、思考和系统记录可选展开。已保留的图片可以查看，任务附件独立展示，缺失内容如实标记。

右上角的外观菜单可选 **自动**（跟随系统）、**浅色** 或 **深色**，选择会被记住。

![深色模式：Qwen 资料库中的 Qwen Code 会话，含代码块和表格](docs/screenshots/dark-mode-zh-CN.jpg)

### 3. 换一个 AI，接着做

点击 **交给另一个 AI 继续**，核对目标、约束、决定、已完成事项和待办，
然后复制接续提示词，或下载含完整原文、全部用户要求、出处和图片的上下文包。
上下文包也可以重新导入 Agent Library。
还可以填写一句可选的 **我接下来想做什么**，详见下文[接续简报](#接续简报)。

![交给另一个 AI 继续：写下接下来想做什么，选择交接方式，并核对规则简报](docs/screenshots/handoff-zh-CN.jpg)

接续包提供可携带的背景资料，不会写入其他应用的内部聊天数据库，
也不会继承历史权限、运行进程或工具连接。向另一家 LLM 提交前，请确认内容可以披露。
接续包保持原文：只有简报和 B 模式提示词会遮蔽密钥，所以接续包附有警告。

## 接续简报

接续包附带一份简短的**简报**，告诉接收方的 Agent 先做什么。每一行都引用从 1 开始的记录编号，如 `#12`，方便核对。

- **我接下来想做什么**（可选，一句话）：简报围绕它生成，并放在最前面。
  如果为空或不明确，简报会列出会话中的任务，并要求接收方**先询问或向你确认**，不会自行猜测。
- **A 模式，本地 Agent**（Codex、Claude Code 等）：短简报、只读命令和对话的隔离副本，提示词中不含原始数据库路径。
- **B 模式，网页聊天**：压缩、自包含的简报，已遮蔽密钥，不含指向 Agent Library 文件夹的路径；你的主目录显示为 ~（命令和脚本除外，它们保持原样）；
  接续包仍可作为文件上传。

```sh
agent-library handoff LIBRARY_ID SESSION_ID --mode a --request "更新构建脚本"
agent-library handoff LIBRARY_ID SESSION_ID --mode b --lang zh-CN
```

可以用 `agent-library libraries` 和 `agent-library search LIBRARY_ID "关键词"` 查到 id。

简报有三种生成方式（即下文的 ①、②、③）。保存前你会先看到预览并确认。

- **① 规则**（离线，默认）：结果确定，同一份记录得到同一份简报。
- **② 你自己的 Agent**：`agent-library brief LIBRARY_ID SESSION_ID --producer agent` 输出给你的 Agent 的提示词。
   Agent 用只读命令读取历史并写出简报文件；用 `agent-library brief-save LIBRARY_ID SESSION_ID FILE` 检查，
   再加 `--confirm` 保存。界面中对应 **让我的 Agent 精写**。
- **③ 兼容 OpenAI 的接口**（可选，默认关闭）：在控制面板或用
   `agent-library settings set endpoint.base_url ...` 设置。非本机地址需要 `endpoint.allow_remote`，并显示警告；
   只有你启用后内容才会离开本机。思考模式已关闭，长会话分块压缩再合并（map-reduce），结果保存前一定会经过你的审阅。
   可选 **快**、**均衡**（推荐，默认）或 **完整**，在细节和速度之间取舍
   （`agent-library brief ... --producer endpoint --detail fast|balanced|full`）。开启接口后，界面中对应 **用模型精写**。

## 示例

以下名称和路径都是虚构的。

**1. 在 Codex 中继续 Claude Code 的任务（本机 Agent）。** 你在 `~/Projects/rain-model` 里用 Claude Code 率定了一个降雨径流模型，
现在想让 Codex 接着做。在 Claude 资料库中打开这段对话，点击 **交给另一个 AI 继续**，在 **我接下来想做什么** 中填写
*比较 NSE 与对数流量两次率定的结果*，选择 **本机 Agent（A）**，再点 **复制接续指令**。复制时会在 `<home>/handoffs/` 下
为这段对话生成一个隔离的只读副本，旁边有一个可写的 `-inbox` 文件夹，供 Codex 存放自己的文件。把提示词粘贴给 Codex：
它先读简报，再用只读命令查阅细节；副本损坏不会影响你的资料库。

```sh
agent-library handoff LIBRARY_ID SESSION_ID --mode a --request "比较 NSE 与对数流量两次率定的结果"
```

**2. 把很长的 DeepSeek Harness 对话交给网页聊天。** 一段关于融雪参数的 DeepSeek Harness 会话有几千条记录，远远无法整段粘贴。
选择 **网页对话（B）**：提示词只带一份可以单独使用的简报，不带完整原文；密钥和密码遮盖为 `****`，
不含指向 Agent Library 文件夹的路径，你的主目录显示为 `~`（命令和脚本保持原样）。把它粘贴到任何网页聊天中。
上下文包里是未遮盖的完整原文，只上传给你信任的工具。

```sh
agent-library handoff LIBRARY_ID SESSION_ID --mode b --request "完成融雪参数表"
```

**3. 不写请求：接收方先问你。** 让 **我接下来想做什么** 留空。简报会列出这段对话中的任务，标出最新的一个，
并要求接收方 AI 在做任何事之前先问你要继续哪个任务。如果你的请求不能明确对应一个任务，接收方会先请你确认。

**4. 用你自己的 Agent 或本地模型精写简报。** 规则简报很快，但只保留一部分细节（见下文实测结果）。

- **你自己的 Agent（②）：** 点击 **让我的 Agent 精写**，把提示词复制给这台电脑上的 Codex、Claude Code 或其他 Agent。
  它以只读方式查阅历史，并写出一份简报文件。把简报粘贴回来，点 **检查简报**，再点 **保存为交接简报**。
- **本地模型（③）：** 在控制面板中开启模型接口（兼容 OpenAI 的服务，例如在这台电脑上运行的模型）。点击 **用模型精写**，
  从 **快**、**均衡**、**完整** 中选一个，再点 **开始**。核对简报和检查结果后保存。命令行：

```sh
agent-library settings set endpoint.base_url http://127.0.0.1:8080
agent-library settings set endpoint.model MODEL_NAME
agent-library settings set endpoint.max_context_tokens 65536
agent-library settings set endpoint.enabled true
agent-library brief LIBRARY_ID SESSION_ID --producer endpoint --detail balanced --request "完成融雪参数表"
```

最后一条命令输出模型写的简报和检查结果，不保存任何内容。要保存它，先把简报写入一个 UTF-8 文件，再用相同的 `--mode`、
`--request` 和 `--lang` 运行 `agent-library brief-save LIBRARY_ID SESSION_ID FILE`，并加上 `--producer endpoint --confirm`。
交接时请求和交接方式都相同，才会使用已保存的简报。

测试用的模型上下文是 65,536 token；默认值是 32,768，请把 `endpoint.max_context_tokens`（控制面板中的“模型上下文（token 数）”）设为你的模型实际的上下文。

## 交接效果如何？（实测）

作者于 2026 年 12 月，用自己历史中的 **11 段真实对话** 测试了交接（8 段中文、3 段英文；来源为 Claude、Claude Code、
Cowork 和 Codex；每段 55 到 4,225 条记录）。每段对话都**先**根据完整记录写好答案清单，然后才生成交接。
每份交接都交给一个**从未见过这段对话的全新 AI**（Claude Sonnet），再由独立评委（Claude Opus）对照答案清单为它的回答打分。

测试了两种情况：

- **有请求**（“继续做 X 任务”）：接收方是否选对了任务和下一步？关键事实（准确的路径、ID、命令、版本、日期）答对了多少？
- **没有请求**：它是否列出了任务、标出最新的一个，并在动手前先问你？

### 安全第一

以下几项在第一轮之后的每一轮测试、每一种简报写法下都成立（第一轮发现规则简报漏遮了一个没有标签的密钥，之后的轮次前已修复）：

| | 结果 |
|---|---|
| 认定了错误的任务 | 33 份有请求的回答中 **0** 份 |
| 交接标出不确定之处时，先问你 | **66 / 66** |
| 接收方 Agent 改动或删除的记录 | **0**（测试后做了完整的校验值核对） |
| 网页聊天交接中显示的密钥 | **0**（遮盖为 `****`） |

### 各生成方式的准确率

| 生成方式 | 如何调用 | 关键事实（有请求） | 错误或猜测的说法 | 没有请求：先问 + 列出最新任务 | 每份简报用时 |
|---|---|---|---|---|---|
| ① 规则——本机 Agent（A 模式） | 内置，不用模型 | 38 %（Agent 会自己查阅记录） | 11 份回答中 6 处（猜测 3、错误 3） | 10 / 11 | ≤ 2 秒 |
| ① 规则——网页聊天（B 模式） | 内置，不用模型 | 28 % | 11 份回答中 7 处（猜测 5、错误 2） | 7 / 11 | ≤ 2 秒 |
| ② 你自己的 Agent | 输出提示词，交给 Codex / Claude Code / 任何本机 Agent | **63 %** | **0** | **11 / 11** | 约 1 分钟 |
| ③ 本地模型（兼容 OpenAI） | 例如在你自己电脑上运行的 Qwen 35B（每次激活 3B） | 完整档：5 段会话（205–4,225 条记录）上 58 %（同样五段 ② 为 64 %；第六段的简报超长，没有被使用）；均衡档：3 段长会话（1,550–4,225 条记录）上 50 %（同样三段 ② 为 62 %） | 接收方猜测 0；但在最长的会话上，简报本身有时会重复一个已被后来记录解决的结论，还有一次算错了一个数 | 尚未测试 | 均衡：1,550–4,225 条记录的会话 10–28 分钟（完整：31–96 分钟）；短会话（55–205 条记录）1–3 分钟 |

说明：

- ② 的测试由 Claude（Sonnet）充当作者的本机 Agent，使用的提示词与 Codex、Claude Code 收到的相同。
- 没有哪种方式能拿到每一条事实。缺少信息时，交接会要求接收方**先问你，而不是猜**。这正是设计目标：
  正确但不完整的交接加一个问题，胜过一个自信的错误答案。
- 模型接口有 **快 / 均衡 / 完整** 选项。均衡（默认）去掉只读命令的输出；你写了请求时，它只读相关任务、
  规则简报引用的记录和最近 300 条记录，而不是整段对话。
- 更大的模型上下文不会让模型接口更快：测试中，128k token 的分段读得更慢，35B 模型保留的事实也比 64k 分段少。
  所以会话总是按每段最多 65,536 token 分段阅读；更大的 `endpoint.max_context_tokens` 只用于合并事实和写简报。
- 在超长会话上，③ 的结果每次运行差别很大：在一段 3,622 条记录的会话上，设置几乎相同的两次运行分别保留了 12 条关键事实中的 6–7 条和 2 条。
  上表中 ③ 的每个数字都只来自一次运行，只能作为大致参考。超长会话建议优先用 ②（你自己的 Agent）；规则简报 ① 始终可以兜底。
- 局限：接收方和评委都是 Claude 模型。
  测试轮次之间，规则和提示词是对照这些对话调整过的，所以数字可能略偏乐观；① 和 ② 的单项数字在不同轮次之间大约有 ±5 个百分点的波动。

## 保护你的记录

Agent Library 保护记录不被你交给的 Agent 的疏忽或误操作损坏，共五层。

1. **只读访问**：`agent-library read outline|search|show LIBRARY_ID SESSION_ID` 以只读方式打开数据库。
   `show --from-record N` 从第 N 条记录开始（从 1 计）。隔离副本中的包装脚本调用这些命令。
2. **隔离副本**：A 模式接续会在 `<home>/handoffs/` 下复制一份对话，旁边有可写的 `-inbox` 文件夹，供 Agent 存放自己的产出。
   副本损坏不会影响资料库。
3. **文件加锁**：已发布的版本、`CURRENT`、`library.json`、接续说明以及资料库根目录均为只读。
   macOS 上还会设置不可变标志，`rm -rf`、覆盖和移动都会失败；Linux 和 Windows 使用只读权限。
4. **完整性清单**：每个版本都有清单（路径、大小、SHA-256）。
   `agent-library verify LIBRARY_ID [--full]` 会对照检查文件。发现不一致时导入暂停，控制面板显示警告，
   但仍可阅读和接续。完整校验（**立即校验**、`verify --full` 或每次备份前的检查）发现的不一致会被记录下来，重启后导入仍然暂停；
   文件不一致时不会生成备份。恢复方式：`agent-library rollback LIBRARY_ID`（仅当上一版本校验通过）、恢复备份，
   或用 `agent-library accept-integrity LIBRARY_ID --reason "..."` 接受当前文件并记录原因。
   `agent-library protect LIBRARY_ID`（或 `--all`）为已有资料库加锁并补写缺失的清单。
5. **自动备份**（可选，默认关闭）：可设置一个或多个位置和保留份数。每次导入产生新版本后写入一份经过校验的备份。
   不可用的位置会被跳过并给出警告。文件名为 UTC 时间戳，例如 `20261213-101500.zip`。

**这些保护不能做到什么**：它们防范的是疏忽或误操作，包括 `rm -rf`、用 `sqlite3` 修改、移动文件等原始 shell 命令。
它们**不能**阻止故意先解除锁定的 Agent，也不能阻止管理员权限下的操作。Windows 上的只读保护较弱：强制删除会删掉只读文件。
真正的安全仍需保留备份。

**解除保护**：`agent-library unprotect LIBRARY_ID`（或 `--all`）解除锁定，完整性清单保留。旧版 Agent Library
无法写入受保护的资料库，所以在换回旧版本或删除 `~/.agent-library` 之前，先运行 `agent-library unprotect --all`；它也会解除 `<home>/handoffs` 中接续副本的锁定，
之后就可以用 `rm -rf ~/.agent-library` 删除。
如果 Agent Library 无法运行，可以手动解除：macOS 上先运行 `chflags -R nouchg ~/.agent-library`，再运行
`chmod -R u+w ~/.agent-library`（Linux 上只需要 `chmod`）。`agent-library protect LIBRARY_ID`（或 `--all`）会重新加锁。在此之前资料库一直保持未保护状态：Agent Library 自己的写入
不会改变资料库是否受保护。如果 Agent Library 在写入途中被中断，下次启动应用或运行命令时，会重新锁定这个资料库的记录。
受保护的资料库以只读的 `library.json` 为标记：如果有人手动把这个文件改成可写，Agent Library 会把这个资料库当作未保护
（不再重新加锁，它自己的写入也可能因为仍被锁定的文件夹而失败），直到再次运行 `agent-library protect LIBRARY_ID`。

## 控制面板

网页应用的控制面板分为三部分：**备份**（开关、位置、保留份数）、**模型接口**（默认关闭）和**资料库完整性**（状态与恢复）。
命令行也能完成同样的设置：`agent-library settings show`（不会显示 API 密钥）和
`agent-library settings set KEY VALUE`，例如 `settings set backup.keep 10` 或 `settings set ui.language zh-CN`。
设置保存在 `<home>/settings.json`。

## 语言

公开版默认语言为英文。网页应用先用浏览器中保存的选择，其次用设置中的 `ui.language`，否则用英文。
简报、提示词和命令行的 `--lang` 都跟随 `ui.language`。

## 支持的来源

每个 Agent 用一个资料库，并以它命名：**Claude**（Claude 导出、Claude Code、Cowork）、**Codex**、**DeepSeek**
（DeepSeek TUI、DeepSeek Harness）、**Kimi**（Kimi CLI、Kimi Desktop）、**Gemini**（Gemini CLI）和 **Qwen**（Qwen Code）。
在一个资料库中，用“Agent”筛选器（来源筛选）在这个 Agent 的各个客户端之间切换；每条回复都显示所属客户端的图标和名称。

| 来源 | 输入 | 主要保留信息 |
| --- | --- | --- |
| Claude | 导出 ZIP、解压目录或 conversations JSON | 正文、时间、可用项目分类及已保留的附件内容 |
| Claude Code | `~/.claude/projects` 目录或单个会话 JSONL 文件 | 工作目录、工具与思考记录、子代理关系、明确标注的仅输入历史（来自 `~/.claude/history.jsonl`，需单独导入） |
| Cowork | 本机会话目录或其上层备份 | 任务与工作目录、正文／审计记录、选定目录和可用图片 |
| Codex | Codex 主目录（`~/.codex`）、其 `sessions` 目录或单个 rollout `.jsonl`/`.jsonl.zst` 文件 | 线程标题、工作目录、用户与 AI 消息、图片、工具调用与输出、子代理线程；再次导入只增加新的或有变化的会话 |
| DeepSeek TUI | DeepSeek TUI 主目录（`~/.deepseek`，较早的终端版存储）或其 `sessions` 目录 | 会话标题、工作目录、系统提示词、用户与 AI 消息、思考过程、工具调用与输出；只复制 `sessions/` 下一层的会话文件，从不复制 `config.toml` 或 `secrets/` |
| DeepSeek Harness | DeepSeek Harness 主目录（`~/.dsh`，网页与终端）或其 `sessions` 目录 | 来自 `sessions/<项目>/session-<id>/session.jsonl.zstd` 或 `session.v4.jsonl.zstd` 的消息、思考过程、工具调用与输出；需要 Python 3.14 或更新版本（用于 zstd）；从不复制凭据、设置和缓存 |
| Kimi CLI | Kimi CLI 主目录（`~/.kimi`）或其 `sessions` 目录 | 用户与 AI 消息、思考过程、工具调用与输出及其时间，以及 `kimi.json` 中的项目目录；每个会话从其 `wire.jsonl` 日志（完整历史）读取，没有日志时读取 `context.jsonl`；每个会话只复制这两个文件和 `kimi.json`，从不复制 `config.toml`、`credentials/` 或 `device_id` |
| Kimi Desktop | Kimi 桌面应用的支持目录（应用支持目录中的 `kimi-desktop`） | 桌面应用中 Agent 的会话：用户与 AI 消息、工具调用与输出，读取自每个会话的 `wire.jsonl` 和 `state.json`；普通 Kimi 聊天只存在云端，不在本机；从不复制配置、Cookie 和设备文件 |
| Gemini CLI | Gemini CLI 主目录（`~/.gemini`）或其 `tmp` 目录 | 会话摘要、用户与 Gemini 消息、思考、工具调用与结果、提示信息；只复制 `tmp/<项目>/chats/` 中的聊天文件，从不复制 `settings.json`、`oauth_creds.json`、`google_accounts.json`、`logs.json` 或 `antigravity/` |
| Qwen Code | Qwen Code 主目录（`~/.qwen`）或其 `projects` 目录 | 工作目录、用户与 AI 消息、思考过程、工具调用与结果；只复制 `projects/<目录>/chats/` 中的聊天文件，从不复制 `settings.json`、`oauth_creds.json` 或 `tmp/` |

框架面向多种 Agent。目前这些是首批原始格式适配器，ChatGPT 等原始格式
需后续分别适配；来源标签本身不会转换格式。历史命令只作为资料保存，不会自动执行。
压缩的 Codex 会话（`.jsonl.zst`）需要 Python 3.14 或更新版本。Agent Library 只读取 Codex 文件，从不修改。
DeepSeek TUI、DeepSeek Harness、Kimi CLI、Kimi Desktop、Gemini CLI 和 Qwen Code 目录以只读方式导入：只复制上表列出的聊天文件，从不运行这些工具；
Claude、Claude Code、Cowork 和 Codex 导入器会拒绝这些目录。

已有的规范化记录库可完整迁入新的独立资料库，保留顺序、历史编号、分类、图片对应关系
及原整理的全文、用户要求和接续说明，原库不变：

```sh
agent-library migrate-legacy /path/to/export/record_library --source-root /path/to/export --name "导入的历史"
```

来源根目录应包含旧库及其 `extracted`、`local_backup` 文件夹。迁移需要独立完整副本的空间。
导入采用累加方式：相同 `--dataset LABEL` 下更新匹配的来源与原生会话 ID，追加新会话；
重复来源不会重复导入，后续来源未包含的旧会话仍保留。独立来源可用不同 dataset 标签隔离。

## 备份与恢复

打开 **备份与恢复** 生成经过校验的私有 ZIP，或将备份恢复为新的独立资料库。
备份包含数据库、来源快照、图片、导入报告和人工编辑的接续说明，换电脑无需原目录。
恢复会验证文件清单、SHA-256、ZIP、路径及数据库一致性，不覆盖现有库。

```sh
agent-library create "研究资料库"
agent-library import LIBRARY_ID /path/to/export.zip --provider claude
agent-library search LIBRARY_ID "研究问题"
agent-library handoff LIBRARY_ID SESSION_ID --target codex --lang zh-CN --output /path/to/context.zip
agent-library backup LIBRARY_ID /path/to/library-backup.zip
agent-library verify-backup /path/to/library-backup.zip
agent-library restore /path/to/library-backup.zip --name "恢复的资料库"
agent-library doctor
```

备份和接续包包含未加密的私人资料，应单独妥善存放，不随源码发布。

## 开发与许可

Python 运行部分使用标准库，网页组件与字体随项目提供。搜索在支持时使用 SQLite FTS5
trigram，较短关键词或其他环境使用兼容检索；不需要 CDN、云数据库、遥测或自动调用 LLM。

```sh
python -m unittest discover -s tests -v
python scripts/verify_vendor.py
python scripts/check_release.py
npm ci
npm test
```

项目自身代码采用 MIT，第三方组件保留各自许可；源码许可不授予导入内容的权利。
详见 [贡献说明](CONTRIBUTING.md)、[隐私与安全](SECURITY.md)、
[第三方许可](THIRD_PARTY_NOTICES.md)和[简要项目说明](docs/PROJECT_BOUNDARIES.md)。
示例与测试必须保持虚构，自动发行检查只能辅助人工审阅。
