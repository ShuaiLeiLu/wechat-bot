<p align="center">
  <img src="./docs/public/images/astrbot-banner-zh-CN.webp" alt="AstrBot Pad 微信群聊二开版">
</p>

<h1 align="center">AstrBot · Pad 协议微信群聊版</h1>

<p align="center">
  <strong>基于 <a href="https://github.com/AstrBotDevs/AstrBot">AstrBot</a> 的二次开发项目，深度集成 WeChatPadPro（Pad 协议）微信群聊管理、精细化回复策略、单实例模型/人格定制与内置群聊娱乐玩法。</strong>
</p>

<p align="center">
  <a href="https://github.com/AstrBotDevs/AstrBot"><img src="https://img.shields.io/badge/Based%20on-AstrBot%20v4.30.5-76bad9" alt="Based on AstrBot"></a>
  <img src="https://img.shields.io/badge/WeChat-Pad%20Protocol%20(WeChatPadPro)-07c160" alt="WeChat Pad Protocol">
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/Python-3.12+-3776ab" alt="Python 3.12+"></a>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-AGPL--3.0-blue" alt="AGPL-3.0"></a>
</p>

<p align="center">
  <a href="#pad-协议微信群聊核心特性"><strong>Pad 协议微信群聊</strong></a>
  &nbsp; · &nbsp;
  <a href="#快速开始"><strong>快速开始</strong></a>
  &nbsp; · &nbsp;
  <a href="#微信群聊接入与配置"><strong>配置指南</strong></a>
  &nbsp; · &nbsp;
  <a href="#内置群聊娱乐指令"><strong>群聊娱乐指令</strong></a>
  &nbsp; · &nbsp;
  <a href="#二开说明与开源协议"><strong>二开说明</strong></a>
</p>

<p align="center">
  <strong>简体中文</strong> · <a href="./README.md">English</a>
</p>

---

> [!NOTE]
> **二次开发声明**：本项目是基于开源项目 [AstrBotDevs/AstrBot](https://github.com/AstrBotDevs/AstrBot)（基线版本 `v4.30.5`）的**独立二次开发版本**，遵循原项目的 [AGPL-3.0](./LICENSE) 开源协议，与 AstrBot 官方团队无隶属关系。在完整保留 AstrBot 多平台接入、多模型路由、插件扩展与 Agent 运行框架的基础上，本项目重点围绕 **Pad 协议微信群聊（WeChatPadPro）** 进行了原生适配、WebUI 深度管理与自托管体验优化。

<p align="center">
  <img src="./docs/public/images/astrbot-dashboard-zh-CN.webp" alt="控制面板预览">
</p>

## Pad 协议微信群聊核心特性

### 1. 原生 WeChatPadPro（Pad 协议）接入
- **直连免 Webhook**：直接对接已在线的 WeChatPadPro 网关（HTTP API + WebSocket `wechatpad.message.v2` 消息流），通过 `X-Access-Token` 鉴权，无需额外暴露公网回调地址。
- **稳定收发与保活**：支持文本消息、群内 `@` 提及与图片发送（`Msg/SendTxt`、`Msg/UploadImg`），内置 WebSocket 心跳与指数退避自动重连（2s–60s）。

### 2. 微信群聊可视化白名单管理
- 在 WebUI 的 **机器人 → 微信群** 中自动拉取当前登录账号的微信群列表，支持按**群名、备注或群 ID（`@chatroom`）**快速搜索与“仅看已选”筛选。
- 支持手动强制刷新群列表；若网关临时异常导致刷新失败，**自动保留原有勾选**，不会意外丢失配置。
- **默认静默 / 白名单生效**：仅向勾选启用的群聊回复，取消全部勾选即可立即停止群聊回复。

### 3. 精细化群聊与私聊回复策略
群聊支持 4 种回复策略（仅对已勾选的微信群生效）：

| 策略模式 | 配置值 | 行为说明 |
|---------|--------|---------|
| **@机器人或指令（默认）** | `mention_commands` | `@机器人` 触发对话，直接发送 `/` 开头指令即可响应 |
| **仅 @机器人** | `mention` | 日常聊天与 `/` 指令均需先通过微信 `@` 功能选中机器人 |
| **仅娱乐指令** | `commands` | 仅响应 `/` 开头的内置群娱乐指令，关闭群聊闲聊 |
| **所有群消息** | `all` | 回复群内普通文字消息，自动忽略仅 `@` 其他群成员的消息 |

- **防误触与消息防护**：基于微信原生 `@` 元数据（`mentioned_user_ids`）判定触发，避免群内重名误触发；自动忽略机器人自身发言、启动前历史记录及超过 2 分钟的旧消息，并内置消息 ID 去重。
- **独立好友私聊控制**：新建实例默认**关闭私聊回复**，支持 `关闭` / `仅回复指定好友（按 wxid）` / `回复所有通讯录好友` 三档策略；自动同步通讯录并过滤非好友、公众号（`gh_*`）及微信系统通知账号。

### 4. 单实例模型、推理与人格定制
- **独立模型绑定**：可为每个微信机器人单独选择对话模型（或跟随会话配置），统一服务于群聊、私聊与海龟汤裁判。
- **请求级推理与上下文调优**：支持为所选模型单独调整**思考模式开关**、**推理强度（`low` / `high` / `max`）**与**上下文窗口（token 上限）**，仅对当前微信实例生效，不修改全局模型提供商配置；开启推理时微信端只发送最终回答。
- **专属人格与提示词**：支持引用人格库模板或编写当前微信机器人专属的提示词，仅调整角色与说话风格，**不额外授予工具或技能权限**。

### 5. 内置群聊娱乐玩法（`pad_games`）
无需额外安装第三方插件，可在 WebUI **娱乐功能** 标签页按需独立开关：

- **签到与积分**：按北京时间（`Asia/Shanghai`）每日签到领 10 分，按会话与成员独立持久化存储（SQLite）。
- **每日运势**：按群/私聊、成员与日期生成每日签文。
- **表情包斗图**：支持自定义最多 12 字文案（或随机文案）实时生成表情包图片发送（依赖系统 `Noto Sans CJK` 字体）。
- **海龟汤推理**：内置 6 道精选谜题，由当前配置的聊天模型担任裁判回答是非题；每群同时进行一局，30 分钟无结束或服务重启后自动失效。

### 6. 精简自托管 WebUI
- 针对 WeChatPadPro 实例提供专属 5 标签页管理界面（**微信群 / 回复策略 / 模型与人格 / 娱乐功能 / 接入与会话**）。
- 移除了上游面向公共分发的公告弹窗、赞助入口与外部推广卡片，更适合私有化长期自托管运行。

---

## 内置群聊娱乐指令

在已启用的微信群或好友私聊中发送以下指令即可体验（受当前群回复策略与功能开关控制）：

| 指令 | 说明 |
|------|------|
| `/娱乐菜单` 或 `/群娱乐` | 查看当前已开启的玩法与指令列表 |
| `/签到` | 每日签到领取 10 积分（北京时间每日重置） |
| `/积分` | 查询本会话内的个人累计积分 |
| `/今日运势` 或 `/运势` | 抽取今日运势签（仅供娱乐） |
| `/斗图 [文案]` | 生成表情包图片，文案最多 12 字，留空随机生成 |
| `/开始海龟汤 [1-6]` | 随机开局，或指定 1–6 号题开启海龟汤推理 |
| `/海龟汤提问 <是非问题>` | 向大模型裁判提出不超过 160 字的是非问题（回答：是 / 否 / 无关） |
| `/公布答案` 或 `/结束海龟汤` | 由开局人或管理员揭晓汤底并结束本局 |

---

## 快速开始

### 前置条件
1. 已部署并登录在线的 **WeChatPadPro** 网关服务，准备好对应的 **HTTP 根地址**、**WebSocket 同步地址** 与 **Access Token**。
2. 如需使用 `/斗图` 功能，请确保运行环境中安装了 `Noto Sans CJK` 字体。

### 方式一：Docker Compose 部署（推荐）

仓库内置了面向 Pad 协议微信的专用镜像与编排文件：[Dockerfile.wechatpadpro](./Dockerfile.wechatpadpro) 与 [compose.wechatpadpro.yml](./compose.wechatpadpro.yml)。

1. 构建前端 WebUI 静态资源（镜像构建时会打包 `dashboard/dist`）：
   ```bash
   cd dashboard
   pnpm install
   pnpm build
   cd ..
   ```
2. 准备配置文件：
   - 创建 `./data/ops/chat-provider.env`（填入模型提供商所需环境变量；无额外变量可建空文件）。
   - `compose.wechatpadpro.yml` 默认包含一个基于 `llama.cpp` 的本地 `qwen` 推理服务示例（需在 `./data/models/` 下准备 `qwen.gguf` 与 `key`）。若你仅使用云端 API，可直接仅启动 `astrbot` 服务。
3. 启动服务：
   ```bash
   # 启动完整编排（astrbot + 本地 qwen）
   docker compose -f compose.wechatpadpro.yml up -d --build

   # 或仅启动 astrbot（使用远程/外部模型 API 时）
   docker compose -f compose.wechatpadpro.yml up -d --build --no-deps astrbot
   ```
4. 浏览器访问 `http://127.0.0.1:6185` 打开 WebUI 管理面板。

### 方式二：源码部署（Python 3.12+）

```bash
# 1. 安装后端依赖（使用 uv）
uv sync

# 2. 启动后端与 WebUI（默认 http://localhost:6185）
uv run main.py
```

如需本地开发或重新构建前端 Dashboard（仅使用 `pnpm`）：

```bash
cd dashboard
pnpm install
pnpm dev      # 开发模式：http://localhost:3000
# pnpm build  # 生产构建
```

---

## 微信群聊接入与配置

详细说明也可查阅仓库内文档：[docs/zh/platform/start.md](./docs/zh/platform/start.md)。

1. 打开 WebUI，进入 **机器人 → 创建机器人**，选择 **WeChatPadPro**。
2. 在 **接入与会话** 标签页填写连接信息：
   - **WeChatPadPro HTTP**：网关 HTTP 根地址，宿主机同网络默认 `http://127.0.0.1:18062`（末尾**无需**加 `/api`）。
   - **WeChatPadPro WebSocket**：消息同步地址，默认 `ws://127.0.0.1:18089/ws/sync`。
   - **Access Token**：在线微信账号对应的访问令牌。
3. 点击右上角 **保存更改** 建立连接后，按需切换右侧标签完成精细配置：
   - **微信群**：刷新并勾选允许机器人回复的目标群聊。
   - **回复策略**：选择群聊回复模式，并按需决定是否开启好友私聊。
   - **模型与人格**：绑定对话模型、调整推理/上下文参数，设置聊天人格或专属提示词。
   - **娱乐功能**：分别开关签到积分、每日运势、表情包斗图与海龟汤。
4. 每次修改后点击右上角 **保存更改** 即刻生效。

---

## 继承自 AstrBot 的完整能力

本项目在强化 Pad 协议微信群聊的同时，完整保留了 AstrBot 的核心能力：

- **多消息平台接入**：除本项目重点新增的 **WeChatPadPro（Pad 协议微信群聊 / 私聊）** 外，继续支持 QQ、OneBot v11、个人微信、企业微信 & 企微智能机器人、微信公众号、飞书、钉钉、Telegram、Discord、Slack、LINE、Satori、KOOK、Misskey、Mattermost 等平台。
- **多模型与服务支持**：支持 OpenAI 及兼容接口、Anthropic、Google Gemini、DeepSeek、智谱 AI、Moonshot AI、Ollama、LM Studio、llama.cpp 等本地/云端模型，以及 Dify、阿里云百炼、Coze、STT 语音转文本与 TTS 文本转语音服务。
- **插件与智能体框架**：支持 AstrBot 插件体系、内置 Agent Harness、Agent Sandbox 隔离沙箱与 Web ChatUI。

---

## 本地开发与测试

本项目使用 `uv` 管理 Python 依赖、`ruff` 进行格式化与代码检查、`pytest` 运行测试：

```bash
uv sync --group dev
uv run ruff format .
uv run ruff check .
uv run pytest tests/test_wechatpadpro.py
```

---

## 二开说明与开源协议

- **上游项目与致谢**：本项目基于 [AstrBotDevs/AstrBot](https://github.com/AstrBotDevs/AstrBot) 二次开发，衷心感谢 AstrBot 团队及所有上游贡献者与插件开发者。如需使用原版 AstrBot、查阅上游完整文档或参与上游社区交流，请访问 [AstrBot 官方仓库](https://github.com/AstrBotDevs/AstrBot) 与 [AstrBot 文档](https://astrbot.app/)。
- **开源协议**：遵循上游项目的 **GNU Affero General Public License v3.0（[AGPL-3.0](./LICENSE)）**。
- **使用提示**：Pad 协议微信接入仅供学习研究与合规的自托管效率场景使用，请务必遵守微信平台规范及当地法律法规，合理控制群聊触发频率以降低账号风控风险。
