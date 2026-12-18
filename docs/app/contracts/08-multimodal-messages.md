# 08 · App 多模态消息契约（v1.6.0，2026-12-18）

> 面向 App 1.6.0（versionCode 26）与 BFF `/api/app/v1`。字段名为 snake_case，与
> `app/src/shared/contracts.ts` 一一对应。所有新字段对旧客户端可缺省。
> v1.6.0：语音回复全面短句分段（`style.plan_voice_segments`，8–18 字/段，先 `spoken_script` 剥离动作/心理/emoji）；
> 聊天 SSE `voice` 事件与历史 `voice.segments` 返回多段短语音；`/voice/tts` 同样分段；通话新增低延迟
> `/calls/{id}/turn/stream` SSE（transcript → segment×N → done，带 timings）与 `mode=video`；语音/通话 prompt
> 追加口语规则（`voice_mode=True`）；视频帧描述改为并发、每帧独立 ≤22 字简洁描述，且去掉「相对上一帧/无法对比」套话；
> 历史 `AppMessage` 保留 `bubbles`、新增 `voice.segments`。v1.5.1 基线见本文件 git 历史。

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

- `image`：读取 `app_media` 字节 → **优先 MOSS-VL-1.0**（提示词要求只描述实际可见的场景/人物/物品/文字/氛围，不推测、不脑补动作、不写剧情，≤120 字短句）；成功用 MOSS 描述文本入链，缺 key / 超时 / HTTP 错误 / 空结果 / 非 completed 回落现行 Agnes 直传链：`build_attachments([b64])` → `attachments` 传入 `orch.process_message_stream(...)`（与微信通道同一视觉直传口径；`multimodal.image.mode=off` 时退化为 `[图片]` 占位文本）。开关 `MOSS_VISION_PRIMARY=0` 关闭 VL 优先。
- `voice`：读取音频 → 常驻 ASR 池/进程内单例转写（首次启动预热，见 §3.1） → 转写文本作为
  `text` 进入编排器；转写失败/未配置时文本为 `[语音消息，暂无法转文字]` 但仍回复。
- `video`：**优先 MOSS-VL-1.0** 整视频理解（提示词要求按时间顺序只描述看得见的场景、人物动作和变化，不推测、不脑补没发生的动作、不写剧情，≤150 字短句）；输出沿用 `[视频画面：…]` 语义格式。失败/空结果/非 completed 回落现行 5–8 帧链：ffmpeg 按时长均匀抽帧（≤6s→5 帧、12s→7 帧、≥18s→8 帧，均匀取帧中心），`asyncio.gather` 并发逐帧 `VisionHandler.process`；prompt 固定「这是视频按时间顺序抽取的第 i/n 帧。用不超过 22 个字的一句中文，只写这一帧里看得见的主体和动作；不要联系其它帧、不要写“相对上一帧”“无法对比/无法判断”之类的话，不要猜剧情、不要分行」，清理编号/换行/套话前缀后截断 36 字；拼成 `[视频画面：按时间顺序 N 帧：1.…；2.…]` 作为文本进入编排器（失败则 `[视频消息]`）。开关 `MOSS_VISION_PRIMARY=0` 关闭 VL 优先。上限：上传 ≤12 MiB；App 录制/选择 `videoMaxDuration=30s`。
- `sticker`：文本规范为 `[表情包：{label}]` 进入编排器，让她对人发的表情包作出自然回应。
- 用户文本 / 媒体消息落上游 `chat_history` 的 `content` 采用上述语义文本（占位/转写），
  App 侧元数据（`message_type/media_id/sticker_id/duration_ms/voice_text/voice_segments`）落在
  `app_message_meta`（列迁移兼容）。

### 3.1 常驻 ASR 与启动预热（1.6.0）

- `multimodal/asr_pool.py`：按 `model_dir` 维护常驻 `python -m multimodal.asr_worker --server` 进程；模型只加载一次，
  stdin 每行 `{"id":N,"path":"/tmp/x.wav"}` → stdout `{"id":N,"text":"..."}`；worker 级锁串行、超时/崩溃 kill 后下轮重启。
- `asr_worker.py --server` 启动后先输出 `{"ready":true}`；一次性 CLI 模式保留调试用。
- in-process 模式（`AGF_ASR_SUBPROCESS` 未开）也有 recognizer 单例缓存 `_LOCAL_RECOGNIZER_CACHE`，不重复加载模型。
- `api/app_factory.py` 启动时后台 daemon 线程调用 `warm_asr`，生产 `.env` `AGF_ASR_SUBPROCESS=1` 时预拉起常驻 worker；
  首通通话不再等模型加载。

### 3.2 MOSS 主链路与降级（1.6.0）

- **视觉（图片/视频）**：MOSS-VL-1.0 为主链路，Agnes 现行链为降级兜底；失败口径见 §服务端处理 image/video。
- **语音通话（`/calls/{id}/turn` 与 `/calls/{id}/turn/stream`）**：MOSS-Live-1.1 为主链路——录音文件转 16k 单声道 PCM16 上行，下行收用户转写 `transcript`、回复文本 `reply` 与 mp3 音频块；人设取角色卡 `name`/prompt/口语短句 instructions，`reply_language=zh`、`scenario=normal`。成功路径下行音频落 `app_media` 并写 `voice_segments` 元数据与历史消息，调用轮次/chat_history 行为与旧链一致。
- **返回兼容字段**：`reply`、`transcript`、`media_id`、`media_duration_ms`、`audio_base64`、`mime`、`duration_ms`、`segments`（Live 主链路为单段）、`timings`；新增 `provider`（`moss` / `fallback`）与 `timings.live_elapsed_ms`（Live 单轮耗时）。流式 `done` 事件同样带 `provider`。
- **降级口径**：缺 key / 401 / 403 / 429 / 5xx / 超时 / 空结果 / 状态非 completed，视觉→Agnes、通话→旧 ASR→LLM→TTS；错误日志只带 code/status_code，不含 key；Agnes 仍为 LLM 降级兜底，现有链不被破坏。
- **环境变量开关（仅服务端，禁止进客户端/仓库/日志）**：`MOSS_VISION_PRIMARY`（默认 `1`，`0`/`false`/`off` 关闭 VL 视觉优先）、`MOSS_LIVE_PRIMARY`（默认 `1`，关闭 Live 通话优先）、`MOSS_RT_COOLDOWN_SECONDS`（Realtime 熔断冷却，默认 60）、`MOSS_LIVE_TIMEOUT_SECONDS`（Live 话轮超时，默认 20）。
- **VL-Realtime 预留入口**：连续帧画面理解在熔断放行时走 `MossVLRealtimeClient`；当前服务端 `response_failed`/1011，短熔断直接降级现行画面理解链，不阻塞通话、不刷错误日志，恢复后冷却结束自动放行重试。

### 她的回复：语音与表情包

- **语音回复**：当入站 `message_type == "voice"`，或入站文本命中语音请求
  （`orchestrator.voice_detector.detect_voice_request` 为真）时，服务端先 `style.spoken_script`
  （剥离括号/星号/方括号动作、心理旁白、markdown、emoji、URL）再 `style.plan_voice_segments`
  （标点/换行切句，超长拆句，贪心打包，单段严格 ≤18 字、尽量 8–18 字），逐段用现有 TTS 管理器
  （`deps.get_tts_manager_soft()`，MiMo 唯一引擎）合成并逐段落 `app_media`（kind=`voice`）；
  SSE 发 `voice` 事件（顶层 `audio_base64` 为首段兼容字段，`duration_ms` 首段，`segments` 每段含
  `index/text/media_id/mime/duration_ms/audio_base64`），`done.voice.segments` 为无 `audio_base64` 的元数据；
  历史 `AppMessage.voice.segments` 同样为元数据。TTS 不可用时不报错，仅不发语音（文本照常）。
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
    "duration_ms": 900, "audio_base64": "<首段>",
    "segments": [{ "index": 0, "text": "刚弄完一版", "media_id": "md_xxx", "mime": "audio/mpeg",
    "duration_ms": 900, "audio_base64": "..." }, ...] }`
- `done` 增补：`"sticker_id": "hug" | null`、`"voice": { "media_id": "...", "mime": "...",
  "duration_ms": 900, "audio_base64": "<首段>", "segments": [...] } | null`（与 `voice` 事件同形）。
- `voice.segments`：1.6.0 起每条 TTS 短句（8–18 字）一段、单独落 `app_media`；顶层 `audio_base64`
  与 `media_id` 为首段兼容字段；App 按段顺序播放（段间 180–300ms 停顿），历史重载用
  `voice.segments[].media_id` 逐段取 `/media/{id}`（历史 `AppMessage.voice.segments` 不含 `audio_base64`，只含 `index/text/media_id/mime/duration_ms`）。旧客户端只播首段也不报错。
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
  "voice": { "media_id": "md_xxx", "mime": "audio/mpeg", "duration_ms": 900,
    "segments": [{ "index": 0, "text": "刚弄完一版", "media_id": "md_xxx", "mime": "audio/mpeg", "duration_ms": 900 }] } | null,
  "bubbles": ["服务端按当前角色风格拆好的气泡（assistant 文本消息；其余为 []）"]
}
```

- 旧文本消息缺省 `message_type = "text"`，其余字段为空/null。
- `bubbles`：`GET /thread` 中 assistant 文本消息按当前角色 `app_style_profile`（缺省默认风格）
  走 `style.plan_bubbles` 重新分块后下发（兼容旧库只存带标点原文的行）；App `messageFromApp`
  优先用 `bubbles`，缺失/为空时回退按 `text` 换行拆分。
- `voice.segments`：assistant 语音回复的多段短语音元数据（来自 `app_message_meta.voice_segments`，
  无 `audio_base64`）；旧媒体行无 `segments` 时 `voice` 仅含顶层兼容字段。
- 撤回墓碑：`recalled_at > 0` 时清空 `text` / `bubbles`，App 端同时隐藏媒体与贴纸。

## 6. 客户端行为（App 1.6.0 / versionCode 26）

- `Composer`：输入为空时右侧为麦克风按钮（可点）；点击进入录音条（计时、取消、发送）；
  有输入时仍为发送键。
- `PlusPanel`：相册、拍摄、视频、表情包、通话、**视频通话**、能力、分享（群聊经 `guardDirect` 拦截视频通话）。
- `EmojiPanel`：10 格表情包网格，点选即发送 `message_type=sticker`。
- `MessageBubble`：
  - image：带鉴权头加载 `/media/{id}`，圆角图片气泡（最大 220×260），点击全屏预览；
  - sticker：无气泡底，120×120 图片；
  - voice：语音条气泡（播放/暂停、时长、声波），下方显示转写文本；播放走 `/media/{id}`；
    1.6.0 起 `voice.segments.length > 1` 时渲染多条短语音条（每条独立播放、显示短文本与时长，
    播完自动接续下一段、当前段高亮），单段/旧消息保持单条；
  - video：缩略图 + 播放按钮，点击深色全屏弹层用 `expo-video` 播放 `/media/{id}`（加载态、关闭按钮、contain）；
  - 长按角色文本消息「朗读」：调用 `POST /voice/tts`，返回 `segments` 时按序播放（段间 180ms），
    否则回退 `audio_base64` 单段（同一时刻只播一条）。
- 发送媒体消息流程：先 `POST /media/upload` 拿 `media_id`，再 `POST /chat/{cid}/stream` 带
  `message_type/media_id/duration_ms/sticker_id`；本地先上屏 pending（本地 uri/base64 预览）。
- 历史气泡：`GET /chat/{cid}/thread` 的 assistant 文本消息携带服务端按当前角色风格重分的 `bubbles`（旧消息也重分）；App `messageFromApp` 优先用 `bubbles`，缺省时才按 `text` 换行兜底；撤回墓碑清空 `text/bubbles`。
- **语音通话页（`CallScreen`，1.6.0 重写）**：全屏深色渐变 + 居中大头像/光晕 + 角色名 + 计时 + 状态
  （正在接通… / 正在听你说… / 正在说… / 她正在说话…）；底部圆形按钮免提 / 静音 / 红色挂断 + 键盘按钮
  展开收起式文字输入兜底；字幕浮层显示她的回复与我的转写；她说话时点屏打断。**不再有聊天气泡列表/输入框主体**，
  不出现第三方 IM 品牌字样。
- **自动通话循环（`useCallLoop`，语音/视频共用）**：接通后自动监听 → `expo-audio` 录音器开
  `isMeteringEnabled`，120ms 轮询 `recorder.getStatus().metering` 做本地 VAD（电平 > -36dB 判有声；
  有声累计 ≥300ms 且静音持续 ≥700ms 自动停；录音上限 15s；持续无声 12s 重置重听）→ 读录音 base64 →
  `POST /media/upload(kind=voice)` → `callTurnStream`（`/calls/{id}/turn/stream`）→ 按 `segment` 逐段到达即排队
  播放（段间 200ms）→ 播完自动回到监听；支持静音（停监听，取消恢复）、免提切换（`shouldRouteThroughEarpiece`）、
  点击打断（abort SSE + 停播 + 清队列 + 立即重听）、挂断（停流/停录/停播/`POST /calls/{id}/end`）、
  失败可重试（自动/手动重听）；`transcript` 展示我的转写，`done.reply` 展示她的字幕。
- **视频通话页（`VideoCallScreen`，1.6.0 新增）**：全屏角色立绘/场景主画面 + 呼吸缩放/光晕动效 +
  右上角 `expo-camera` 本机摄像头小窗（`front/back` 翻转、front 镜像；权限未授予/无相机显示占位不崩）；
  计时/状态/字幕同语音页；底部翻转、静音、免提、切到语音、红色挂断；路由 `VideoCall`（`video-call/:cid`），
  由聊天页 PlusPanel「视频通话」进入，`startCall(cid,'video')` 建立 `mode=video` 会话。