<p align="center">
  <img src="./docs/public/images/astrbot-banner.webp" alt="AstrBot — WeChat Pad Protocol Edition">
</p>

<h1 align="center">AstrBot · WeChat Pad Protocol Edition</h1>

<p align="center">
  <strong>A secondary development (fork) based on <a href="https://github.com/AstrBotDevs/AstrBot">AstrBot</a>, featuring native WeChatPadPro (Pad protocol) WeChat group chat management, granular reply policies, per-bot model & persona tuning, and built-in group activities.</strong>
</p>

<p align="center">
  <a href="https://github.com/AstrBotDevs/AstrBot"><img src="https://img.shields.io/badge/Based%20on-AstrBot%20v4.30.5-76bad9" alt="Based on AstrBot"></a>
  <img src="https://img.shields.io/badge/WeChat-Pad%20Protocol%20(WeChatPadPro)-07c160" alt="WeChat Pad Protocol">
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/Python-3.12+-3776ab" alt="Python 3.12+"></a>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-AGPL--3.0-blue" alt="AGPL-3.0"></a>
</p>

<p align="center">
  <a href="#wechat-pad-protocol-group-chat-highlights"><strong>WeChat Pad Group Chat</strong></a>
  &nbsp; · &nbsp;
  <a href="#quick-start"><strong>Quick Start</strong></a>
  &nbsp; · &nbsp;
  <a href="#wechatpadpro-setup"><strong>Configuration</strong></a>
  &nbsp; · &nbsp;
  <a href="#built-in-group-activity-commands"><strong>Group Activities</strong></a>
  &nbsp; · &nbsp;
  <a href="#attribution--license"><strong>Attribution & License</strong></a>
</p>

<p align="center">
  <strong>English</strong> · <a href="./README_zh.md">简体中文</a>
</p>

---

> [!NOTE]
> **Fork & Secondary Development Notice**: This repository is an **independent secondary development (fork)** based on [AstrBotDevs/AstrBot](https://github.com/AstrBotDevs/AstrBot) (baseline `v4.30.5`), licensed under [AGPL-3.0](./LICENSE), and is not affiliated with the official AstrBot team. While preserving AstrBot's multi-platform adapters, LLM providers, plugin system, and agent runtime, this edition focuses on native **Pad-protocol WeChat (`WeChatPadPro`)** group & private chat capabilities and a streamlined self-hosted WebUI.

<p align="center">
  <img src="./docs/public/images/astrbot-dashboard.webp" alt="Dashboard Preview">
</p>

## WeChat Pad Protocol Group Chat Highlights

### 1. Native WeChatPadPro (Pad Protocol) Integration
- **Direct Gateway Connection (No Webhook Needed)**: Connects directly to an already-logged-in WeChatPadPro gateway via HTTP API and WebSocket (`wechatpad.message.v2` feed) with `X-Access-Token` authentication.
- **Reliable Messaging & Auto-Reconnect**: Supports text messages, `@` mentions, and image uploads (`Msg/SendTxt`, `Msg/UploadImg`), with WebSocket heartbeats and exponential-backoff reconnection (2s–60s).

### 2. Visual WeChat Group Whitelist Management
- Automatically loads the connected WeChat account's group list in WebUI (**Platforms → Groups**), with instant search by **group name, alias, or `@chatroom` ID**, plus a "Selected only" filter.
- Supports on-demand manual refresh while **preserving existing selections** if a refresh fails.
- **Fail-Closed by Default**: Only replies in explicitly selected groups; clearing all selections immediately pauses group replies.

### 3. Granular Group & Private Reply Policies
Four group reply modes (applied only to selected groups):

| Mode | Config Value | Behavior |
|------|--------------|----------|
| **@Bot or Commands (Default)** | `mention_commands` | Chat when `@` mentioned; trigger `/` commands directly |
| **@Bot Only** | `mention` | Both chatting and `/` commands require `@` mentioning the bot |
| **Activities Only** | `commands` | Responds only to `/` built-in activity commands; disables casual chat |
| **All Group Messages** | `all` | Replies to normal text messages while ignoring messages that only `@` other members |

- **Anti-Noise & Safety Guards**: Detects mentions strictly from WeChat's native `mentioned_user_ids` metadata (never fragile nickname text matching); ignores self-sent messages, pre-startup history, and messages older than 2 minutes, with message ID deduplication.
- **Independent Private Chat Policy**: Direct replies start **disabled (`off`)** on new instances, with options for `off`, `selected` (by friend `wxid`), or `all` contacts. Syncs the contact list automatically and filters out non-contacts, official accounts (`gh_*`), and WeChat system accounts.

### 4. Per-Bot Model, Reasoning & Persona Overrides
- **Dedicated Chat Model**: Select a specific chat model per WeChat bot (or inherit session defaults) for group chat, private chat, and puzzle judging.
- **Request-Scoped Reasoning & Context Controls**: Override **thinking mode**, **reasoning effort (`low` / `high` / `max`)**, and **context window token limit** per WeChat bot without mutating shared provider defaults. When reasoning is enabled, only the final answer is sent to WeChat.
- **Voice-Only Persona & Custom Prompt**: Pick a prompt from the persona library or write a bot-specific prompt. Overrides style and voice only—never grants extra tool or skill permissions.

### 5. Built-in Group Activities (`pad_games`)
Ready out of the box with individual WebUI toggles under **Activities**:

- **Daily Check-in & Points**: Daily +10 points check-in (resets at midnight `Asia/Shanghai`), persisted per conversation and member in SQLite.
- **Daily Fortune**: Deterministic daily fortune draw per room and member.
- **Captioned Meme Generator**: Generates captioned meme images on the fly (up to 12 characters or random captions; requires `Noto Sans CJK` font).
- **Lateral Thinking Puzzles (海龟汤)**: 6 built-in puzzles judged by the bot's configured LLM (`是` / `否` / `无关`); one active game per conversation, expiring after 30 minutes or restart.

### 6. Streamlined Self-Hosted WebUI
- Dedicated 5-tab WeChatPadPro management view (**Groups / Replies / Model & persona / Activities / Connection & sessions**).
- Removed upstream promotional banners, sponsor widgets, and external announcement popups for a clean self-hosted experience.

---

## Built-in Group Activity Commands

Use these commands in enabled WeChat groups or private chats (subject to your reply policy and activity toggles):

| Command | Description |
|---------|-------------|
| `/娱乐菜单` or `/群娱乐` | List currently enabled activities and commands |
| `/签到` | Daily check-in (+10 points, resets at midnight Asia/Shanghai) |
| `/积分` | Check your cumulative score in the current conversation |
| `/今日运势` or `/运势` | Draw today's fortune (for fun) |
| `/斗图 [caption]` | Generate a meme image (up to 12 chars, or random if omitted) |
| `/开始海龟汤 [1-6]` | Start a random puzzle or choose puzzle #1–6 |
| `/海龟汤提问 <question>` | Ask the LLM judge a yes/no question (up to 160 chars) |
| `/公布答案` or `/结束海龟汤` | Reveal the answer and end the round (host or admin only) |

---

## Quick Start

### Prerequisites
1. A running and logged-in **WeChatPadPro** gateway with its **HTTP base URL**, **WebSocket sync URL**, and **Access Token**.
2. `Noto Sans CJK` installed in the runtime environment if you enable the `/斗图` meme generator.

### Option 1: Docker Compose (Recommended)

This repository includes dedicated Pad-edition container files: [Dockerfile.wechatpadpro](./Dockerfile.wechatpadpro) and [compose.wechatpadpro.yml](./compose.wechatpadpro.yml).

1. Build the dashboard frontend (`dashboard/dist` is copied into the image):
   ```bash
   cd dashboard
   pnpm install
   pnpm build
   cd ..
   ```
2. Prepare runtime configuration:
   - Create `./data/ops/chat-provider.env` for your LLM provider environment variables (an empty file works if none are needed).
   - `compose.wechatpadpro.yml` also includes an optional local `llama.cpp` (`qwen`) service example expecting `qwen.gguf` and `key` under `./data/models/`. If you use external/cloud APIs only, start just the `astrbot` service.
3. Start the stack:
   ```bash
   # Start full compose stack (astrbot + local qwen)
   docker compose -f compose.wechatpadpro.yml up -d --build

   # Or start astrbot only (when using remote/external LLM APIs)
   docker compose -f compose.wechatpadpro.yml up -d --build --no-deps astrbot
   ```
4. Open the WebUI at `http://127.0.0.1:6185`.

### Option 2: Run from Source (Python 3.12+)

```bash
# 1. Install Python dependencies with uv
uv sync

# 2. Start backend & WebUI (default http://localhost:6185)
uv run main.py
```

For local dashboard development or building (using `pnpm`):

```bash
cd dashboard
pnpm install
pnpm dev      # Dev server: http://localhost:3000
# pnpm build  # Production build
```

---

## WeChatPadPro Setup

See [docs/en/platform/start.md](./docs/en/platform/start.md) for detailed documentation.

1. Open the WebUI, go to **Platforms → Create Bot**, and select **WeChatPadPro**.
2. In **Connection & sessions**, configure:
   - **WeChatPadPro HTTP**: Gateway HTTP root URL — defaults to `http://127.0.0.1:18062` on host network (omit `/api`).
   - **WeChatPadPro WebSocket**: Sync WebSocket URL — defaults to `ws://127.0.0.1:18089/ws/sync`.
   - **Access Token**: Access token for your online WeChat account.
3. Click **Save changes** to connect, then configure the remaining tabs as needed:
   - **Groups**: Refresh and select the WeChat groups where the bot may respond.
   - **Replies**: Choose your group reply policy and private chat mode.
   - **Model & persona**: Pick the chat model, tune thinking/context overrides, and set a persona or custom prompt.
   - **Activities**: Toggle check-in points, fortunes, captioned memes, and lateral-thinking puzzles individually.
4. Click **Save changes** in the top right to apply.

---

## Inherited AstrBot Capabilities

Alongside the WeChatPadPro enhancements, this fork retains AstrBot's core capabilities:

- **Multi-Platform Messaging**: In addition to **WeChatPadPro (Pad-protocol WeChat group & private chat)** added by this fork, supports QQ, OneBot v11, Personal WeChat, WeCom & WeCom AI Bot, WeChat Official Accounts, Feishu (Lark), DingTalk, Telegram, Discord, Slack, LINE, Satori, KOOK, Misskey, and Mattermost.
- **Broad Model & Service Support**: OpenAI & compatible APIs, Anthropic, Google Gemini, DeepSeek, Zhipu AI, Moonshot AI, local runners (Ollama, LM Studio, llama.cpp), LLMOps platforms (Dify, Alibaba Cloud Bailian, Coze), plus STT and TTS services.
- **Plugins & Agent Runtime**: Compatible with AstrBot's plugin ecosystem, built-in Agent Harness, Agent Sandbox, and Web ChatUI.

---

## Development & Testing

This project uses `uv` for Python dependency management, `ruff` for formatting/linting, and `pytest` for tests:

```bash
uv sync --group dev
uv run ruff format .
uv run ruff check .
uv run pytest tests/test_wechatpadpro.py
```

---

## Attribution & License

- **Upstream Attribution**: This project is a secondary development based on **[AstrBotDevs/AstrBot](https://github.com/AstrBotDevs/AstrBot)**. Many thanks to the AstrBot team, contributors, and plugin authors. For the upstream edition, official docs, or upstream community channels, please visit [AstrBotDevs/AstrBot](https://github.com/AstrBotDevs/AstrBot) and [astrbot.app](https://astrbot.app/).
- **License**: Licensed under the **GNU Affero General Public License v3.0 ([AGPL-3.0](./LICENSE))**, consistent with upstream AstrBot.
- **Usage Notice**: Pad-protocol WeChat integration is intended for learning, research, and compliant self-hosted automation. Please follow WeChat's terms of service and applicable laws, and configure conservative group reply policies to reduce account risk.
