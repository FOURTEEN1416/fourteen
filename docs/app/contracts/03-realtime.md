# 03 · 实时：SSE 事件契约

> 全站只用 SSE（`text/event-stream`）+ 轮询降级，不新增 WS 服务端（既有 `api/websocket_server.py` 不动）。
> 每条消息：`data: <json>\n\n`；心跳：`: ping\n\n`；结束：`data: [DONE]\n\n`。

## 1. 单聊流 `POST /api/app/v1/chat/{cid}/stream`

顺序保证：`ack` 一定先于任何 `token`；`done` 一定最后（错误也以 `error` 收尾）。

```json
{"type":"ack","thread_id":"chat:shisi","message_id":"m_1","client_msg_id":"3f2b","ts":1765600000}
{"type":"typing","state":true}
{"type":"token","message_id":"m_2","delta":"我"}
{"type":"token","message_id":"m_2","delta":"回来啦"}
{"type":"emotion","message_id":"m_2","emotion":{"label":"soft","intensity":0.4}}
{"type":"done","message_id":"m_2","text":"我回来啦","ts":1765600003}
{"type":"error","error_code":"APP_LLM_TIMEOUT","detail":"她走神了一下","retryable":true}
data: [DONE]
```

- `m_1` 是用户消息（服务端回传的持久化 ID），`m_2` 是她的回复。
- `typing:false` 在 `done` 前必须发一次；断线时 App 自行置 `typing:false`。
- Token 增量是**追加**语义，不是快照。

## 2. 群聊流 `POST /api/app/v1/groups/{room_id}/messages`

这是群聊唯一的生产入口：发一句，然后持续吐出**她们自己决定说的话**。

```json
{"type":"ack","room_id":"g_7f3a","event_id":"evt_1","client_msg_id":"3f2b"}
{"type":"round_start","round":1}
{"type":"consider","character_id":"shisi","impulse":118,"decided":"speak"}
{"type":"consider","character_id":"linjian","impulse":41,"decided":"silent"}
{"type":"consider","character_id":"alan","impulse":88,"decided":"decline"}
{"type":"speech_start","event_id":"evt_2","character_id":"shisi"}
{"type":"token","event_id":"evt_2","character_id":"shisi","delta":"行"}
{"type":"speech_end","event_id":"evt_2","character_id":"shisi","text":"行啊，几点","ts":1765600005,"mentions":[]}
{"type":"round_end","round":1,"spoke":["shisi"],"silent":["linjian"],"declined":["alan"]}
{"type":"round_start","round":2}
{"type":"consider","character_id":"alan","impulse":64,"decided":"speak"}
{"type":"speech_start","event_id":"evt_3","character_id":"alan"}
{"type":"speech_end","event_id":"evt_3","character_id":"alan","text":"@十四 你先把稿交了","ts":1765600008,"mentions":["shisi"]}
{"type":"round_end","round":2,"spoke":["alan"],"silent":["shisi","linjian"],"declined":[]}
{"type":"silence","rounds":1,"reason":"all_below_threshold"}
{"type":"done","room_id":"g_7f3a","rounds":2,"spoke_total":2}
data: [DONE]
```

`consider` 事件是**可观测性**，不是导演：它把每个角色自己算出的 `impulse` 与自己的决定暴露给 UI，让用户看见「为什么是她接话」。App 可以只用来渲染打字态，也可以完全不显示。

## 3. 群重连 `GET /api/app/v1/groups/{room_id}/stream`

- 携带 `?after_event_id=evt_3`：先回放该 ID 之后的事件（`type:"sync"`，字段同上），再进入实时。
- 无活跃生成中 → 保持连接，每 15s 一次心跳；有新事件立即推。
- 同一 `room_id` 允许最多 3 条并发连接（同一用户）；超出由服务端直接结束旧连接。

## 4. 不重复生成（跨窗口一致）

| 场景 | 规则 |
|---|---|
| App 与 iLink 同时到达同一条用户消息 | 以 `user_id + normalized_text + 60s 窗口` 去重；先到者生成，后到者只镜像（`{"type":"mirror","of_message_id":...}`） |
| App 重发（网络重试） | `client_msg_id` 命中 → 直接回既有 `done`，不触发 LLM |
| 群聊里两个角色同时被 @ | 各自独立 `consider()`，可能都说话；不合并、不截断（`maxTurns` 兜底） |
| 同一房间两个并发 `messages` 请求 | 服务端按 `room_id` 串行入队，第二个请求在第一个 `done` 后开始（队列深度上限 4，超出 429） |

## 5. 降级

| 条件 | 行为 |
|---|---|
| App 侧 SSE 不可用（React Native 需 `react-native-sse` 或 fetch 流） | 改 `POST /chat/{cid}/messages` 非流式，等完整 `reply`；UI 显示「正在输入」不确定态 |
| 服务端探测到上游 LLM 无流式能力 | 自动降级为 chunked 假流（首字延迟后一次性补齐），事件序列不变 |
| 断网 | 本地队列 + 重放；不重建连接超过 3 次后转轮询 `GET /chat/{cid}/thread?after_id=` |
