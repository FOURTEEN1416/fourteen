# 02 · App BFF：`/api/app/v1/*` REST 面

> 前缀统一 `/api/app/v1`。除 `GET /health` 外全部要求 `Authorization: Bearer <access>`。
> 所有 DTO 的 Python 权威定义在 `api/app_v1/contracts.py`，TS 镜像在 `app/src/shared/contracts.ts`；本文件只解释语义。

## 1. 端点总表

| # | 方法 | 路径 | 用途 | 上游 |
|---|---|---|---|---|
| 1 | GET | `/health` | 探活（无认证） | — |
| 2 | GET | `/bootstrap` | 冷启动一次拉齐 | characters + groups + world |
| 3 | POST | `/devices` | 设备注册/更新 push | — |
| 4 | DELETE | `/devices/{device_id}` | 退登注销设备 | — |
| 5 | GET | `/characters` | 角色库 | `GET /api/characters` |
| 6 | GET | `/characters/{cid}` | 角色资料 | `GET /api/characters/{id}` |
| 7 | POST | `/characters/{cid}/activate` | 设为当前她 | `POST /api/characters/{id}/activate` |
| 8 | GET | `/chat/{cid}/thread` | 单聊历史 | `GET /api/chat/history` |
| 9 | POST | `/chat/{cid}/messages` | 发单聊消息（幂等） | `POST /api/chat` |
| 10 | POST | `/chat/{cid}/stream` | 单聊流式（SSE） | `POST /api/chat/stream` |
| 11 | GET | `/groups` | 群列表 | `group_runtime` |
| 12 | POST | `/groups` | 建房（选 2–6 个角色） | `group_runtime` |
| 13 | GET | `/groups/{room_id}/transcript` | 群历史 | `group_runtime` |
| 14 | POST | `/groups/{room_id}/messages` | 发群消息，返回涌现流 | `group_runtime` |
| 15 | GET | `/groups/{room_id}/stream` | 重连订阅 | `group_runtime` |
| 16 | POST | `/groups/{room_id}/simulate` | 无人说话时让她们自己聊几句 | `group_runtime` |
| 17 | GET | `/world/{cid}/now` | 此刻 | `world/projection` |
| 18 | GET | `/world/{cid}/life` | 生活线 | `world/projection` |
| 19 | GET | `/world/{cid}/relations` | 关系网 | `world/projection` |
| 20 | GET | `/world/{cid}/replay` | 事件回放 | `world/ledger` |
| 21 | GET | `/world/{cid}/daily` | 世界日报 | `world/*` |
| 22 | POST | `/world/{cid}/settle` | 离线结算（App 冷启动或回前台） | `world/clock` |
| 23 | GET | `/voice/voices` | 可绑定音色目录 | `voice/` + MiMo |
| 24 | POST | `/voice/tts` | 文本→音频（base64） | `POST /api/mimo/*` |
| 25 | POST | `/calls` | 开语音通话会话 | 单聊流 + TTS |
| 26 | POST | `/calls/{call_id}/turn` | 一轮对话（同步，返回全部分段音频 + timings） | 同上 |
| 26b | POST | `/calls/{call_id}/turn/stream` | 一轮对话低延迟 SSE（transcript → segment×N → done） | 同上 |
| 27 | POST | `/calls/{call_id}/end` | 挂断 | — |
| 28 | GET | `/me/settings` | 应用级偏好（主题/通知） | 本地+服务端 |
| 29 | PUT | `/me/settings` | 改偏好 | — |
| 30 | POST | `/me/consent` | 转协议 | `POST /api/auth/consent` |

> `cid` = `character_id`（URL 段，slug 化）。

## 2. DTO

### 2.1 Bootstrap

```json
{
  "server_time": 1765600000,
  "user": {"id": 1, "username": "fourteen", "display_name": "十四", "avatar_url": ""},
  "needs_consent": false,
  "agreement_version": "1.0.0",
  "active_character_id": "shisi",
  "characters": [CharacterSummary],
  "conversations": [ConversationSummary],
  "groups": [GroupSummary],
  "world": {"day": "2026-12-13", "characters": [{"character_id": "shisi", "place": "出租屋", "action": "改稿", "mood": 12, "energy": 43}]},
  "features": {"voice": true, "group": true, "push": false, "calls": true, "webrtc": false},
  "unread": {"total": 3, "by_thread": {"chat:shisi": 2, "group:g_1": 1}}
}
```

`features.push=false` 表示服务端未配 Expo 推送凭证 —— App 侧不得显示「通知已开启」的假状态。

### 2.2 CharacterSummary

```json
{"id":"shisi","name":"十四","avatar_url":"","relationship":"女朋友",
 "tagline":"今天也在改稿","chapter":"改稿期","active":true,
 "unread":0,"last_message":{"text":"我先去洗澡了","ts":1765599000}}
```

### 2.3 ConversationSummary

```json
{"thread_id":"chat:shisi","kind":"direct","character_id":"shisi",
 "title":"十四","avatar_url":"","unread":2,"pinned":false,
 "last_message":{"text":"我先去洗澡了","ts":1765599000,"sender":"character"},
 "typing":false}
```

群线程 `thread_id` 为 `group:<room_id>`，`kind="group"`，`character_id` 为 `""`。

### 2.4 GroupSummary

```json
{"room_id":"g_7f3a","name":"她们","member_ids":["shisi","linjian","alan"],
 "member_count":3,"last_event_ts":1765599000,"unread":1,
 "avatar_stack":["","",""],"created_at":1765500000}
```

### 2.5 AppMessage（单聊与群聊共用）

```json
{"message_id":"m_01H...","thread_id":"chat:shisi","client_msg_id":"uuid|null",
 "sender":{"kind":"user|character|system","id":"1|shisi","name":"我|十四","avatar_url":""},
 "text":"...","ts":1765599000,"emotion_tag":"soft","reply_to":null,
 "status":"sent","mentions":["linjian"],"visibility":"private|group"}
```

`status` 枚举：`pending | sent | streaming | failed`。`pending` 是 App 本地乐观态，服务端永不返回。

### 2.6 WorldNow

```json
{
 "character_id":"shisi","ts":1765600000,"day":"2026-12-13",
 "place":{"id":"home","name":"出租屋","kind":"home"},
 "action":{"id":"write","text":"在改第三稿"},
 "mood":{"value":12,"label":"有点烦但还行","reason_event_id":"evt_..."},
 "energy":43,
 "needs":{"rest":55,"social":30,"eat":70,"solitude":40},
 "cause":{"event_id":"evt_...","text":"编辑又退稿","cause":"第三稿被打回","effect":"心情 -6 · 话题『改稿』"},
 "next":{"at":1765603200,"text":"准备下楼买饭"},
 "chapter":{"id":"rewrite","title":"改稿期","stage":"第三次返工"},
 "updated_at":1765600000
}
```

### 2.7 WorldLife

```json
{"character_id":"shisi","chapters":[{"id":"rewrite","title":"改稿期","stage":"第三次返工",
 "beats":[{"ts":1765500000,"text":"第一稿通过","event_id":"evt_a"}]}],
 "today":[{"ts":...,"text":"...","event_id":"..."}],
 "tomorrow":[{"at":1765606800,"text":"约了印厂"}]}
```

### 2.8 RelationWeb

```json
{"nodes":[{"id":"shisi","name":"十四","avatar_url":""}],
 "edges":[{"from":"shisi","to":"linjian","close":62,"tension":8,"shared":4,
  "last_event_id":"evt_b","last_ts":1765599000,
  "samples":[{"ts":...,"text":"一起去吃了拉面","event_id":"evt_b"}]}]}
```

边是**有向**的：`from` 对 `to` 的观感。双向都要返回（A→B 与 B→A 各一条）。

### 2.9 ReplayEvent

```json
{"id":"evt_01H...","ts":1765599000,"day":"2026-12-13",
 "actors":["shisi"],"witnesses":["linjian"],"loc":"convenience",
 "action":"买饭团","cause":"加班到十点","effect":"心情 -3 · 记忆 +1",
 "salience":0.6,"visibility":"private","source":"world"}
```

### 2.10 DailyReport

```json
{"day":"2026-12-13","character_id":"shisi","headline":"今天最值得说的一件事",
 "places":[{"id":"home","name":"出租屋","minutes":540}],
 "people":[{"character_id":"linjian","name":"林间","count":1}],
 "mood_curve":[{"ts":1765510000,"value":20}],"key_event_id":"evt_c"}
```

### 2.11 VoiceTts

```json
POST /voice/tts {"character_id":"shisi","text":"我回来啦","emotion":"soft"}
→ {"audio_base64":"<首段>","mime":"audio/wav","duration_ms":1830,"engine":"mimo","voice_id":"mimo_female_soft",
   "segments":[{"index":0,"text":"我回来啦","audio_base64":"UklGR...","mime":"audio/wav","duration_ms":1830}]}
```

- 1.6.0 起 `/voice/tts` 先按真人短句分段（`style.plan_voice_segments`，单段约 8–18 字，剥离括号/星号动作与心理旁白），再逐段合成；顶层 `audio_base64/mime/duration_ms` 为首段兼容字段，`duration_ms` 兼容字段为首段时长，总时长在 `segments` 各段累加。长按「朗读」按 `segments` 顺序播放。
- `engine` 恒为 `mimo`（L6）。上游不可用 → 503 `APP_OFFLINE`，**不得**静默切本地引擎。

### 2.12 CallSession

```json
POST /calls {"character_id":"shisi","mode":"audio"}
→ {"call_id":"call_...","mode":"audio","video":false,"transport":"sse-voice","webrtc":false,
   "ice_servers":[],"expires_at":1765603200,"turn_limit":60}

POST /calls/{id}/turn {"text":"","media_id":"md_xxx","duration_ms":3200,"turn_index":0}
→ {"reply":"刚弄完一版","transcript":"在忙吗","media_id":"md_xxx","media_duration_ms":3200,
   "audio_base64":"<首段>","mime":"audio/mpeg","duration_ms":2100,"emotion":"tired",
   "segments":[{"index":0,"text":"刚弄完一版","media_id":"md_yyy","mime":"audio/mpeg","duration_ms":2100,"audio_base64":"..."}],
   "timings":{"asr_ms":900,"llm_first_token_ms":2500,"tts_first_ms":3200,"first_segment_ms":3800,"total_ms":6000}}
```

- `mode` 支持 `audio` / `video`；`video=true` 表示视频通话会话，语音轮次链路与语音通话完全一致（视频画面为 App 端角色立绘/场景 + 本机摄像头画中画）。
- 语音轮：App 本地 VAD 自动断句 → `POST /media/upload`（kind=voice）→ `call_id/turn/stream` 或 `call_id/turn` 带 `media_id`；服务端用常驻 ASR worker 转写为 `transcript` 并作为本轮用户文本进入编排（`message_type="voice"` + `voice_mode=True`，prompt 追加语音/通话口语规则），TTS 按 `style.plan_voice_segments` 逐段合成，每段单独落 `app_media`。
- 文字轮（兜底）：`{"text":"在忙吗","turn_index":0}`，`transcript` 回原文，`media_id=null`。
- `text` 与 `media_id` 至少一个非空，否则 422；通话已挂/不存在/超过 `turn_limit` 分别报错。
- 同步 `timings`：`asr_ms`（含下载语音+ASR）、`llm_first_token_ms`（同步接口为整段 LLM 耗时）、`tts_first_ms`（TTS 总耗时）、`first_segment_ms`、`total_ms`。

**低延迟流式 `/calls/{id}/turn/stream`（1.6.0，`text/event-stream`）**：

```text
data: {"type":"transcript","text":"在忙吗","media_id":"md_xxx","media_duration_ms":3200,"timings":{"asr_ms":80}}
data: {"type":"segment","index":0,"text":"刚弄完一版","media_id":"md_yyy","mime":"audio/mpeg","duration_ms":900,"audio_base64":"...","timings":{...}}
data: {"type":"segment","index":1,"text":"你稍等我一下","media_id":"md_zzz","mime":"audio/mpeg","duration_ms":800,"audio_base64":"...","timings":{...}}
data: {"type":"done","reply":"刚弄完一版。你稍等我一下","emotion":"tired","segments":[{"index":0,"text":"刚弄完一版","media_id":"md_yyy","mime":"audio/mpeg","duration_ms":900}, ...],"timings":{"asr_ms":80,"llm_first_token_ms":650,"tts_first_ms":910,"first_segment_ms":1120,"total_ms":1450}}
data: [DONE]
```

- 服务端在 ASR 完成即推 `transcript`；LLM 流式 token 到手后按句末标点/软标点/22 字切句 → `plan_voice_segments` 细分成 8–18 字短句 → 逐段 TTS 并立刻推 `segment`（App 边到边播，段间 150–300ms 停顿）；全段完成推 `done` 并 `bump_call_turn`。
- 异常推 `{"type":"error","error_code":"APP_LLM_TIMEOUT|APP_OFFLINE","detail":"...","retryable":true}` 后 `data: [DONE]`；客户端断开会取消上游生成器。
- `timings` 均为相对本轮开始的毫秒数：`asr_ms`、`llm_first_token_ms`（首个 token 到达）、`tts_first_ms`（首段 TTS 开始合成时刻，完成后回填），`first_segment_ms`（首段音频可下发时刻）、`total_ms`（done 时刻）。App 侧上传耗时与本机首段音频到达时刻由端上打点。

**边界**：不做 WebRTC 媒体网关（`webrtc` 恒为 false）；通话是「本地 VAD 自动断句的轮次式语音」：App 自动录音断句 → 上传 → BFF 流式一轮 → 分段 TTS 音频边到边播 → 自动重听；视频通话是角色立绘/场景主画面 + 本机摄像头小窗，不是端到端视频流。

## 3. 幂等与去重

```http
POST /chat/shisi/messages
{"client_msg_id":"3f2b...","text":"我回来了","message_type":"text"}
→ 200 {"message_id":"m_...","session_id":"shisi_u1_...","duplicate":false}
→ 200 {"message_id":"m_...","session_id":"...","duplicate":true}   // 重放
```

- `client_msg_id` 缺省时服务端生成并回传，App 需回填（用于对齐流式事件的 `message_id`）。
- 去重窗口 24h，存 `data/app_v1/idempotency.sqlite3`。
- iLink 侧同文到达 → 命中同一条用户事件（`users:` 前缀），回复不重复生成。

## 4. 分页

列表统一 `?before_id=<int>&limit=<1..100>`，返回 `next_before_id`（无更多为 `null`）。App 上拉加载更早，不做 offset。

## 5. 冷启动与离线

1. `GET /bootstrap` 成功 → 写 sqlite 快照（`app/data/snapshot.json`）。
2. 失败 → 读快照进 READY，顶部横幅「离线 · 数据为 X 分钟前」；`features` 沿用快照。
3. 回前台 → `POST /world/{cid}/settle` 补离线事件，再刷 bootstrap。
4. 任何写操作离线 → 入待发队列（sqlite），恢复后按 `client_msg_id` 重放，幂等保证不重复。
