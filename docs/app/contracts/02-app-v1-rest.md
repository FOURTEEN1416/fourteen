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
| 16b | GET | `/groups/{room_id}/export?format=md\|json` | 群聊记录导出（默认 md；`Content-Disposition: attachment; filename="group-{room_id}.md\|json"`；json 行 `message_id/sender_id/role/speaker/text/ts`；鉴权同 transcript 404、非法 format 422；1.8.1） | `group_runtime` |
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

> **通话记录相关端点按用户裁决不提供**（2026-12-18）：无 `GET /calls`、`GET /calls/{id}`、`DELETE /calls/{id}`、`POST /calls/{id}/redial`，亦无 `app_v18_call_log` 表；`/calls` 仅保留开 / 轮次 / 流 / 挂断四条主链（上 25 / 26 / 26b / 27）。
| 28 | GET | `/me/settings` | 应用级偏好（主题/通知） | 本地+服务端 |
| 29 | PUT | `/me/settings` | 改偏好 | — |
| 30 | POST | `/me/consent` | 转协议 | `POST /api/auth/consent` |
| 31 | GET | `/settings/plugins` | 当前用户插件/能力开关与目录 | `api.app_v1.store` + `config/modules` |
| 31b | PATCH | `/settings/plugins/{plugin_id}` | 开关/配置单条插件（按用户隔离持久化） | 同上 |
| 32 | GET | `/memories` | 记忆库（`kind=all|fact|episode`、`q` 搜索、`category` 过滤；事实+情景） | `user_facts` + `episodic_memory` |
| 32b | PATCH/DELETE | `/memories/{memory_id}` | 改/删单条（情景用 `episode:<id>`） | 同上 |
| 32c | DELETE | `/memories` | 清空当前用户全部活跃事实与情景记忆 | 同上 |
| 33 | GET | `/knowledge` | 当前角色知识来源列表（真实索引） | `CharacterKnowledgeService` |
| 33b | POST | `/knowledge/documents` | 粘贴文本入库（≤1000 字切块，`doc:<id>`） | 同上 |
| 33c | POST | `/knowledge/crawl` | URL 抓取正文入库（公网 http/https，`url:<hash>`） | httpx + BeautifulSoup + 同上 |
| 33d | DELETE | `/knowledge/sources/{source_id}` | 删除知识来源 | 同上 |
| 33e | POST | `/knowledge/search` | 检索测试命中片段/来源/分数 | 同上 |
| 34 | POST | `/characters/interview` | 引路人对话式角色访谈（LLM 真实返回 draft/ready/missing/summary） | 现有 LLM 主链 |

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
   "provider":"moss|fallback",
   "timings":{"asr_ms":900,"llm_first_token_ms":2500,"tts_first_ms":3200,"first_segment_ms":3800,"total_ms":6000,"live_elapsed_ms":9167}}
```

- `mode` 支持 `audio` / `video`；`video=true` 表示视频通话会话，语音轮次链路与语音通话完全一致（视频画面为 App 端角色立绘/场景 + 本机摄像头画中画）。
- 语音轮：App 本地 VAD 自动断句 → `POST /media/upload`（kind=voice）→ `call_id/turn/stream` 或 `call_id/turn` 带 `media_id`；服务端优先走 **MOSS-Live**（录音 → PCM16 16k 上行 → 收回复文本与 mp3 块，`reply_language=zh`、`scenario=normal`），失败/超时/空结果/非 completed 自动回落旧 ASR→LLM→TTS 链（`style.plan_voice_segments` 逐段合成，每段单独落 `app_media`）。
- 文字轮（兜底）：`{"text":"在忙吗","turn_index":0}`，`transcript` 回原文，`media_id=null`；文字轮不走 MOSS-Live，保持现行 LLM 链。
- `text` 与 `media_id` 至少一个非空，否则 422；通话已挂/不存在/超过 `turn_limit` 分别报错。
- 同步 `timings`：`asr_ms`（含下载语音+ASR；MOSS-Live 主链路为 0）、`llm_first_token_ms`（同步接口为整段 LLM 耗时；Live 链路记 Live 耗时）、`tts_first_ms`（TTS 总耗时；Live 链路记 Live 耗时）、`first_segment_ms`、`total_ms`、`live_elapsed_ms`（MOSS-Live 单轮耗时，仅 `provider=moss` 时有意义）。
- `provider`：本轮实际回复引擎，`moss` = MOSS-Live 主链路，`fallback` = 旧 ASR→LLM→TTS 降级链；响应与流式 `done` 事件均带该字段。
- **MOSS 降级口径**：缺 key / 401 / 403 / 429 / 5xx / 超时 / 空结果 / 状态非 completed，通话回落旧链、视觉回落 Agnes 现行链；错误日志只带 code/status_code，不含 key。环境变量开关（仅服务端）：`MOSS_LIVE_PRIMARY=0` 关闭 Live 主链路、`MOSS_VISION_PRIMARY=0` 关闭 VL 视觉主链路、`MOSS_RT_COOLDOWN_SECONDS`（Realtime 熔断冷却，默认 60）、`MOSS_LIVE_TIMEOUT_SECONDS`（Live 话轮超时，默认 20）。
- VL-Realtime（连续帧画面理解）为预留入口：当前服务端 `response_failed`/1011，走短熔断直接降级，不阻塞通话、不刷错误日志；服务端恢复后冷却结束自动放行重试。

**低延迟流式 `/calls/{id}/turn/stream`（1.6.0，`text/event-stream`）**：

```text
data: {"type":"transcript","text":"在忙吗","media_id":"md_xxx","media_duration_ms":3200,"timings":{"asr_ms":80}}
data: {"type":"segment","index":0,"text":"刚弄完一版","media_id":"md_yyy","mime":"audio/mpeg","duration_ms":900,"audio_base64":"...","timings":{...}}
data: {"type":"segment","index":1,"text":"你稍等我一下","media_id":"md_zzz","mime":"audio/mpeg","duration_ms":800,"audio_base64":"...","timings":{...}}
data: {"type":"done","reply":"刚弄完一版。你稍等我一下","emotion":"tired","segments":[{"index":0,"text":"刚弄完一版","media_id":"md_yyy","mime":"audio/mpeg","duration_ms":900}, ...],"provider":"moss|fallback","timings":{"asr_ms":80,"llm_first_token_ms":650,"tts_first_ms":910,"first_segment_ms":1120,"total_ms":1450,"live_elapsed_ms":4751}}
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

## 6. 1.7.0 新增契约（设置三域 + 对话式角色访谈 + 推理清洗）

### 6.1 插件/能力设置
- `GET /settings/plugins` → `{items:[{id,name,description,icon,category,enabled,configurable,config}], updated_at}`。
- 目录与真实运行时能力一一对应：`weather`、`search`、`calendar`、`reminder`、`voice`、`storyline`、`proactive`，以及内置模块 `module_call`、`module_note`、`module_open_app`、`module_reminder`、`module_share`。
- `PATCH /settings/plugins/{plugin_id}` body `{enabled?:bool, config?:object}` → `{item, updated:true}`；未知 id → 404。持久化在 `app_settings.payload.plugins`，按 `user_id` 隔离；未显式设置默认开启。
- 生效路径：工具类开关过滤 `tool_gate.filter_tool_defs` / 调度入口拒绝；`module_*` 关闭时 `/modules/actions/{id}/run` 403；`storyline` 关闭时跳过剧情线注入；`proactive` 关闭时主动搭话调度跳过。当前无可按用户消费的参数，所有条目 `configurable=false`。

### 6.2 记忆库（扩展）
- `GET /memories?kind=all&q=&category=&limit=&offset=`（默认 `kind=fact` 保持旧行为）→ `{items:[{id,kind:'fact'|'episode',text,fact,category,confidence,created_at,source,editable}], total, counts:{facts,episodes}}`。情景记忆 id 为 `episode:<episode_id>`；事实与情景均按当前用户严格隔离。1.8.1 起每条回填 `scope_character_ids: string[]`（已关联角色 id 列表，未关联为 `[]`，按 `(user_id, memory_id, character_id)` 隔离）。
- `PATCH /memories/{memory_id}` body `{text?|fact?,category?,confidence?}` → `{updated,id}`；`DELETE /memories/{memory_id}` 单条删除（事实软删、情景物理删）；`DELETE /memories` 清空当前用户全部活跃事实+情景 → `{deleted:n}`；写操作需 `require_consent`。

### 6.3 知识库 + 自抓取
- `GET /knowledge?character_id=default` → `{character_id,total_chunks,sources:[{source_id,source,kind,title,url,count,preview}]}`。
- `POST /knowledge/documents` body `{character_id,title,content}` → `{ok:true,source:{...},total_chunks}`（空标题/空内容 400）。
- `POST /knowledge/crawl` body `{character_id,url}` → `{ok:true,source:{...},total_chunks}`；仅公网 http/https，拒绝 localhost/私网/内网域名，抓取失败 502；真实 HTTP + BeautifulSoup 提取标题/正文并切块入同一角色索引。
- `DELETE /knowledge/sources/{source_id}?character_id=` → `{deleted,total_chunks}`；`POST /knowledge/search` body `{character_id,query,top_k?}` → `{hits:[{text,source,source_id,score}]}`。
- 角色访问统一 `deps.character_card(character_id)`；入库索引与对话检索共用 `CharacterKnowledgeService` / `SourceStore`（`data/knowledge`），新知识即时可被对话检索命中。

### 6.4 角色访谈
- `POST /characters/interview` body `{character_id?, turns:[{role:'guide'|'user',text}], draft?:{name,relationship,description,personality,speaking_style,catchphrases,boundaries,world}}`
- 响应 `{reply,draft:{同字段},ready,missing:[中文标签],summary:string|null}`；真实调用现有 LLM 主链并 Pydantic 双重校验；`ready` 条件至少 name/relationship/personality 且 speaking_style 或 catchphrases 非空；`ready=true` 返回复述 summary；非法 JSON/模型异常返回可重试错误（retryable），不把堆栈/思考/英文分析返回前端。
- 清洗与语言纪律：provider（流式状态机 + 非流式）、路由出包/落库、App 端三层统一剥离 `reasoning_content`、`<think>` 块、未闭合 think 与游离 `</think>`（含无开标签的「英文推理 + `</think>` + 正文」前缀整体丢弃）；系统提示要求除非用户明确英文否则中文回复、不输出分析/推理/计划/思考标签。

### 6.5 App 1.7.0 UI
- 全 App 仅浅色纸间主题（daylight/paper），移除 ink 夜间主题与所有深色全屏弹层/页面；旧持久化 `ink` 启动归一化为 `daylight`。
- 聊天气泡：所有消息分支（文本多气泡逐段、图片、语音、视频、贴纸、左右侧）每一条都显示头像；图片/视频全屏预览改浅色纸感。
- 消息页「+」弹层仅两项：发起群聊 → `/group/new`；添加朋友 → `/character/new`。
- 设置页新增入口：插件与能力、记忆库、知识库（真实 BFF 调用，无空壳）。
- 角色创建页改为引路人对话式造人：首条气泡「聊一聊你心中的角色是什么样的」、关系快捷 chip、实时设定卡、`+` 导入聊天记录/导入角色卡、信息足够自动总结 +「生成她的设定」→ 可编辑设定卡 → 保存。
