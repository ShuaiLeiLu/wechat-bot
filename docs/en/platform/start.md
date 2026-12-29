# Messaging Platforms

AstrBot supports integration with many mainstream instant messaging platforms, so you can use AstrBot on the IM platform your team already uses.

In WebUI, click **Platforms** in the left sidebar to open the messaging platform integration page.
Then click **Add Adapter** above the bot list, choose the platform you want to connect, and follow the platform-specific guide in the left sidebar of this documentation.

> [!TIP]
> We recommend installing `ffmpeg` (with `amr` support) before deploying, or media files may fail to send or receive properly. This is strongly recommended for WeChat-family platforms.

To edit an existing bot, select it in the list, update **Connection settings**, and click **Save changes**. Use **Conversation configuration** to choose its default configuration profile or bind profiles to specific conversations. Connection status appears in the bot list; detailed logs are under **Data & Logs → Logs**.

## WeChatPadPro management

Choose **Platforms → Add Adapter → WeChatPadPro**. With a signed-in gateway account, enter its HTTP root, WebSocket URL and Access Token under **Connection & sessions**. If both services share the host network, use `http://127.0.0.1:18062` and `ws://127.0.0.1:18089/ws/sync`. Omit the HTTP `/api` suffix. No webhook is required.

Select the bot in **Platforms**, edit its tabs and click **Save changes** in the upper right.

- **Groups** loads the connected account’s groups. Search by name, alias or ID, select groups and refresh as needed. Existing choices survive failed refreshes. Empty selection disables group replies only.
- **Replies** controls private chats separately. Direct replies start disabled on new instances. Choose all contacts or enter specific contact IDs. Group choices include mentions or commands, mentions only, activities only and all texts. Use WeChat’s mention picker. The bot ignores its own messages, messages before startup and messages older than two minutes.
- **Model & persona** selects the model for chat and judging puzzles. Inherit the session model or select one. Choose a saved persona prompt or enter a custom one. This grants no new tools. Remote models receive conversation content. Once you select a model, you can override the context window in tokens. For DeepSeek, you can also switch thinking on or off and choose Low, High or Max. With thinking off, the request omits the effort parameter. Changes apply only to this bot and model. Use **Reset to model defaults** and save to inherit the provider settings again.
- **Activities** switches daily points, fortunes, captioned images and puzzles on or off. Use `/娱乐菜单` to see enabled commands. Try `/签到`, `/积分`, `/今日运势` or `/斗图 好耶`. Scores are stored per conversation and member. Check-ins reset at midnight in Asia/Shanghai. Captions require Noto Sans CJK.
- **Connection & sessions** retains the standard connection and routing controls.

Start with `/开始海龟汤` and an optional puzzle number from 1 to 6. Ask the model a yes/no question with `/海龟汤提问` followed by the question. The host or an administrator can reveal the answer with `/公布答案` or `/结束海龟汤`. Each conversation has one game at a time. Games expire after 30 minutes or a restart.

## Delete a bot and its associated data

Click the delete button in the bot list, then choose which data to remove in the confirmation dialog. Hover over or click the information icon next to an option to see what it removes.

![Choose associated data when deleting a bot](../use/images/platform-delete-en.png)

- **Custom rules, Preferences, Configuration routes, and Future tasks** are selected by default. Preferences include the selected conversation, session variables, external service conversation IDs, adapter delivery mappings, and this bot's members in custom session groups. The groups themselves are kept.
- **AI conversations, Message history, Trace logs, and Usage statistics** are kept by default. Select them individually or use **Select all** in the history section.
- AI conversations contain model context; message history contains platform messages. Removing message history also removes the associated session names, aliases, and sender names. Trace logs refer to the local Trace store. Usage statistics removes this bot’s model-call, token and response-timing records; message totals aggregated by adapter type are kept.

Selected data is permanently deleted. Shared configuration profiles, personas, knowledge bases, model providers, attachments, and plugin-managed data are kept. Only routing rules whose platform part exactly matches this bot's ID are removed; cross-platform wildcard rules are preserved. Selecting future tasks cancels this bot's schedules and deletes their records.

Canceling and reopening the dialog restores the default selections. If deletion fails, some selected data may already have been removed; the bot configuration is retained so you can check the logs and retry.
