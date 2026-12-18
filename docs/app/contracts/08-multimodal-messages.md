# 08 · App 多模态消息契约（v1.5.1，2026-12-18）

> 面向 App 1.5.1（versionCode 25）与 BFF `/api/app/v1`。字段名为 snake_case，与
> `app/src/shared/contracts.ts` 一一对应。所有新字段对旧客户端可缺省。
> v1.5.1：通话支持语音轮次（`/calls/{id}/turn` 接受 `media_id`）；历史 `AppMessage` 增 `bubbles`；
> 视频抽帧改按时长 5–8 帧时序理解；气泡无硬上限（每条严格 ≤max_chars）。

## 1. 消息类型

`message_type: "text" | "image" | "voice" | "sticker" | "video" | "file"`

- `text`：纯文本（原行为不变）。
- `image`：图片消息。`media_id` 指向 `/media/upload` 返回的图片；`text` 可为空或附一句话。
- `voice`：语音消息。`media_id` 指向音频；`duration_ms` 为毫秒；服务端转写后把转写文本作为
  该消息 `text` 落库（历史与列表预览都显示转写），`voice_text` 同值。
- `sticker`：表情包。`sticker_id` 必填，取值见 `/stickers` 目录；`text` 由服务端规范成
  `[表情包：{label}]`。
- `video`：视频消息。`media_id` 指向视频；`duration_ms` 可选；服务端抽帧做视觉理解。
- `file`：保留，暂不支持（返回 422）。

## 2. 媒体上传与读取

### POST `/api/app/v1/media/upload`（require_consent）

请求 JSON：

```json
{ "kind": "image|voice|video", "mime": "image/jpeg", "data_base64": "...", "duration_ms": 0 }
```

约束：`kind` 闭集；图片 ≤ 5 MiB、语音 ≤ 5 MiB、视频 ≤ 12 MiB（解码后字节）；超限 422。
返回：

```json
{ "media_id": "md_xxx", "kind": "image", "mime": "image/jpeg", "size": 12345, "duration_ms": 0 }
```

存储：`app_v1.sqlite3` 表 `app_media(media_id PK, user_id, kind, mime, data BLOB, size, duration_ms, created_at)`。

### GET `/api/app/v1/media/{media_id}`（current_user，按 user_id 校验归属）

- 命中：`200`，`Content-Type = mime`，body 为原始字节；`Cache-Control: private, max-age=3600`。
- 不存在 / 非本人：`404 APP_INVALID_INPUT`（不泄露是否存在）。

### GET `/api/app/v1/stickers`（current_user）

返回内置表情包目录（顺序即面板顺序）：

```json
{ "items": [ { "id": "hug", "label": "抱抱", "emoji": "🤗", "url": "http://host/static/stickers/hug.png" } ] }
```

`id` 固定为：`hug, happy, love, shy, angry, sad, night, eat, ok, cheer`。
静态图同时由 `app_factory` 挂载到 `/static/stickers/<id>.png`（目录 `app/assets/stickers`）。
App 端同时内置本地图（`app/assets/stickers/<id>.png`），优先本地、失败回落 `url`。

## 3. 发送消息（单聊）

扩展 `MessageBody`（POST `/chat/{cid}/messages` 与 `/chat/{cid}/stream` 共用）：

```json
{
  "client_msg_id": "c_xxx",
  "text": "",
  "message_type": "text|image|voice|sticker|video",
  "session_id": "",
  "reply_to": "",
  "media_id": "",
  "sticker_id": "",
  "duration_ms": 0
}
```

校验：
- `text` 允许空（`min_length=0`）；`text` / `media_id` / `sticker_id` 至少有一个非空，否则 422。
- `image` / `voice` / `video` 必须带本人拥有的 `media_id`，否则 422。
- `sticker` 必须带目录内 `sticker_id`，否则 422。
- 媒体与表情上传/发送都会进入幂等键（`client_msg_id` 复用原逻辑）。

### 服务端处理（真实链路）

- `image`：读取 `app_media` 字节 → `build_attachments([b64])` → 作为 `attachments` 传入
  `orch.process_message_stream(..., attachments=...)`（与微信通道同一视觉直传口径；
  `multimodal.image.mode=off` 时退化为 `[图片]` 占位文本）。
- `voice`：读取音频 → `ASRHandler.process(audio, source_format=...)` 转写 → 转写文本作为
  `text` 进入编排器；转写失败/未配置时文本为 `[语音消息，暂无法转文字]` 但仍回复。
- `video`：ffmpeg 按时长均匀抽 5–8 帧（≤6s→5 帧、12s→7 帧、≥18s→8 帧，均匀取帧中心），
  按时间顺序逐帧 `VisionHandler.process(prompt=第 i/n 帧)` 描述并指出相对上一帧的变化，拼成
  `[视频画面：按时间顺序 n 帧：1.…；2.…]` 作为文本进入编排器（失败则 `[视频消息]`）。
  上限：上传 ≤12 MiB；App 录制/选择 `videoMaxDuration=30s`。
- `sticker`：文本规范为 `[表情包：{label}]` 进入编排器，让她对人发的表情包作出自然回应。
- 用户文本 / 媒体消息落上游 `chat_history` 的 `content` 采用上述语义文本（占位/转写），
  App 侧元数据（`message_type/media_id/sticker_id/duration_ms/voice_text`）落在
  `app_message_meta`（新增列，迁移兼容）。

### 她的回复：语音与表情包

- **语音回复**：当入站 `message_type == "voice"`，或入站文本命中语音请求
  （`orchestrator.voice_detector.detect_voice_request` 为真）时，服务端用现有 TTS 管理器
  （`deps.get_tts_manager_soft()`，MiMo 唯一引擎）合成最终回复全文，落 `app_media`
  （kind=`voice`），SSE 发送 `voice` 事件，`done` 携带 `voice` 字段；历史 `AppMessage`
  携带 `voice` 字段。TTS 不可用时不报错，仅不发语音（文本照常）。
- **表情包回复**：满足任一条件时，服务端从目录选一张贴到本轮回复：
  ① 入站是 `sticker`（选语义相近或同款）；② 入站文本含「表情包 / 发表情」；
  ③ 回复情绪标签命中映射（LOVELY→love、HAPPY→happy、PLAYFUL→happy、CARING→hug、SULLEN→angry）
  且按 `reply_id` 哈希做 50% 抽样（保证可复现、不至于每条都贴）。
  通过 SSE `sticker` 事件与 `done.sticker` 下发，历史 `AppMessage.sticker_id` 回放。

## 4. SSE 事件扩展（03-realtime 增补）

在既有 `ack → typing → emotion? → typing → bubble×N → done → [DONE]` 基础上：

- `bubble` 之后、`done` 之前可选：
  - `{ "type": "sticker", "message_id": "m_xxx", "sticker_id": "hug", "label": "抱抱" }`
  - `{ "type": "voice", "message_id": "m_xxx", "media_id": "md_xxx", "mime": "audio/mpeg",
    "duration_ms": 1800, "audio_base64": "..." }`
- `done` 增补：`"sticker_id": "hug" | null`、`"voice": { "media_id": "...", "mime": "...",
  "duration_ms": 1800 } | null`。
- `emotion` 事件保持原样。
- 旧客户端忽略未知字段即可。

## 5. AppMessage DTO 增补（GET /chat/{cid}/thread 与流式 ack/done 共用）

```json
{
  "message_type": "text|image|voice|sticker|video",
  "media_id": "md_xxx | null",
  "media_mime": "image/jpeg",
  "media_duration_ms": 0,
  "sticker_id": "hug | null",
  "voice_text": "",
  "voice": { "media_id": "md_xxx", "mime": "audio/mpeg", "duration_ms": 1800 } | null,
  "bubbles": ["服务端按当前角色风格拆好的气泡（assistant 文本消息；其余为 []）"]
}
```

- 旧文本消息缺省 `message_type = "text"`，其余字段为空/null。
- `bubbles`：`GET /thread` 中 assistant 文本消息按当前角色 `app_style_profile`（缺省默认风格）
  走 `style.plan_bubbles` 重新分块后下发（兼容旧库只存带标点原文的行）；App `messageFromApp`
  优先用 `bubbles`，缺失/为空时回退按 `text` 换行拆分。
- 撤回墓碑：`recalled_at > 0` 时清空 `text` / `bubbles`，App 端同时隐藏媒体与贴纸。

## 6. 客户端行为（App 1.5.1 / versionCode 25）

- `Composer`：输入为空时右侧为麦克风按钮（可点）；点击进入录音条（计时、取消、发送）；
  有输入时仍为发送键。
- `PlusPanel`：相册、拍摄、视频、表情包、通话、能力、分享。
- `EmojiPanel`：10 格表情包网格，点选即发送 `message_type=sticker`。
- `MessageBubble`：
  - image：带鉴权头加载 `/media/{id}`，圆角图片气泡（最大 220×260），点击全屏预览；
  - sticker：无气泡底，120×120 图片；
  - voice：语音条气泡（播放/暂停、时长、声波），下方显示转写文本；播放走 `/media/{id}`；
  - video：缩略图 + 播放按钮，点击弹层用 `expo-video` 播放 `/media/{id}`；
  - 长按角色文本消息新增「朗读」：调用 `POST /voice/tts` 后本地播放（同一时刻只播一条）。
- 发送媒体消息流程：先 `POST /media/upload` 拿 `media_id`，再 `POST /chat/{cid}/stream` 带
  `message_type/media_id/duration_ms/sticker_id`；本地先上屏 pending（本地 uri/base64 预览）。
- 历史气泡：`GET /chat/{cid}/thread` 的 assistant 文本消息携带服务端按当前角色风格重分的 `bubbles`（旧消息也重分）；App `messageFromApp` 优先用 `bubbles`，缺省时才按 `text` 换行兜底；撤回墓碑清空 `text/bubbles`。
- 通话页（`CallScreen`）：复用 `Composer` 录音；点麦克风录一句→停止→`POST /media/upload(kind=voice)`→`POST /calls/{id}/turn` 带 `media_id + duration_ms`；本地上屏本人语音气泡（可点播放）与转写 `transcript`；收到回复后上屏文字气泡 + 自动播放 TTS，并附「播放语音」条（`audio_base64`）。文字输入走同一 `turn` 的 `text` 兜底，忙碌时禁用 Composer。