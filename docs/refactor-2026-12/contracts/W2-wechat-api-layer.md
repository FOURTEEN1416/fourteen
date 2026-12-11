# W2 契约卡 — wechat_direct.wechat_connector 模块级 iLink 调用层

> 采集时间：2026-12-11 | worktree `D:\Desktop\ai-girlfriend-refactor` @ e128297 | 分片编号 W2
> 采集口径：`Get-ChildItem -Recurse -Include *.py`；排除 `data/archive/`、`大创赛报名以及后期发展/`、`node_modules/`、`frontend/node_modules/`、`.git/`、`backups/`。
> 交叉基线：`docs/refactor-2026-12/DEPGRAPH.md`；同文件解析分片见 W1 卡（解析/解密域）。

---

## ① 文件元信息

| 项 | 值 |
|----|----|
| 路径 | `wechat_direct/wechat_connector.py` |
| 总行数 | 实测 **2401** 行（2401 个 LF，文件以换行结尾）；任务基线登记 2397，差 4 行未定位，落地前以实测为准 |
| 本分片覆盖行 | 凭据/二维码辅助 `519–567`；iLink 调用层 `568–849`（任务登记分片 601–849，凭据辅助按任务符号表一并纳入） |
| 在生产导入链中的位置 | `wechat_direct/__init__.py:1,3` 仅 re-export `WeChatConnector / get_connector / get_wechat_state`；`wechat_direct/connector_registry.py:55` 按类名导入 `WeChatConnector`；本分片的模块级私有函数**不进入包出口**，全部经类方法或同文件函数内部闭环 |
| 本分片职责（一句话） | 封装 iLink HTTP 底座（POST/长轮询/文本/typing/语音/文件/图片/表情）、登录二维码与凭证落盘辅助、消息任务回调与共享循环桥接，是 `WeChatConnector` 与外部 iLink 通道之间的唯一网络出口 |

## ② 本分片符号表

> 「内部引用点」列只列本文件内的实际调用行（定义行除外）；「外部引用」列列仓内其他 `.py` 文件的 `file:line`。
> 计数口径：外部引用 = 仓内非 `wechat_connector.py` 命中；内部引用 = 本文件调用行。

| 符号名 | 类型 | 起始行 | 行数 | 内部引用点（file:line） | 外部引用点（file:line） | 引用数（内+外） |
|--------|------|--------|------|--------------------------|--------------------------|------------------|
| `_load_credentials` | 模块函数 | 519 | 9 | `wechat_connector.py:1285,1319` | 无 | 2 |
| `_save_credentials` | 模块函数 | 528 | 9 | `wechat_connector.py:1388` | 无 | 1 |
| `_save_qr_to_file` | 模块函数 | 537 | 13 | `wechat_connector.py:936`（仅 `owner_user_id is None` 遗留分支） | 无 | 1 |
| `_random_wechat_uin` | 模块函数 | 550 | 5 | `wechat_connector.py:561` | 无 | 1 |
| `_build_headers` | 模块函数 | 557 | 11 | `wechat_connector.py:608` | 无 | 1 |
| `_ensure_trailing_slash` | 模块函数 | 568 | 2 | `wechat_connector.py:571,577,607` | 无 | 3 |
| `_fetch_qr_code` | 模块函数 | 570 | 5 | `wechat_connector.py:1309,1373` | 无 | 2 |
| `_poll_qr_status` | 模块函数 | 575 | 14 | `wechat_connector.py:1356` | 无 | 1 |
| `_api_ok` | 模块函数 | 589 | 17 | `wechat_connector.py:777,1118,1137,1167,1197,1245,1271,1805` | 无 | 8 |
| `_post_api` | 模块函数 | 606 | 16 | `wechat_connector.py:623,627,639,657,683,695,721,738,790,809` | 无 | 10 |
| `_get_updates` | 模块函数 | 622 | 4 | `wechat_connector.py:1292,1327,1500`（`901/1501/1541/1564` 命中的是属性 `self._get_updates_buf`，非本函数） | 无 | 3 |
| `_send_text` | 模块函数 | 626 | 12 | `wechat_connector.py:1132,1800,2160` | 无 | 3 |
| `_send_typing` | 模块函数 | 638 | 4 | `wechat_connector.py:1114`（类方法 `send_typing` 内；`send_typing` 内部被 `2135` `typing_hook` 调用） | 无 | 1 |
| `_send_voice_message` | 模块函数 | 642 | 64 | `wechat_connector.py:762`（模块级 `send_voice_clip_to` 气泡分支）、`1162`（类方法 `send_voice` 内） | 无 | 2 |
| `NATIVE_VOICE_BUBBLE_ENV` | 模块常量 | 706 | 1 | `wechat_connector.py:708` | 无 | 1 |
| `native_voice_bubble_enabled` | 模块函数 | 707 | 4 | `wechat_connector.py:752,1213` | 无 | 2 |
| `_send_audio_file_message` | 模块函数 | 711 | 30 | `wechat_connector.py:770`（模块级 `send_voice_clip_to` 文件分支）、`1190`（类方法 `send_audio_file` 内） | 无 | 2 |
| `send_voice_clip_to` | 模块函数（对外） | 741 | 40 | `wechat_connector.py:1708`（`_drain_outbox` 主动语音链） | `utils/proactive_voice_delivery.py:215`（import）、`:216`（调用） | 3 |
| `_send_image_message` | 模块函数 | 781 | 20 | `wechat_connector.py:1239`（类方法 `send_image` 内；`send_image` 全仓零 self 调用、零外部调用） | 无 | 1 |
| `_send_emoji_message` | 模块函数（任务名 `_send_emoji`，代码实名 `_send_emoji_message`） | 801 | 19 | `wechat_connector.py:1266`（类方法 `send_emoji` 内；`send_emoji` 全仓零 self 调用、零外部调用） | 无 | 1 |
| `_run_async_coro` | 模块函数 | 820 | 2 | `wechat_connector.py:2351,2365`（视觉描述 / ASR 转录异步桥接） | 无 | 2 |
| `_call_user_manager` | 模块函数 | 822 | 22 | `wechat_connector.py:2137`（`_handle_message` 主链） | 无 | 1 |
| `_log_msg_task_failure` | 模块函数 | 844 | 6 | `wechat_connector.py:1571`（`_msg_executor.submit` 回调） | 无 | 1 |

### 2.1 包内类方法包装层（非本分片，记录以支撑判删证据）

| 类方法 | 行区间 | 内部 self 调用 | 外部调用点 |
|--------|--------|----------------|------------|
| `send_text` | 1099–1106 | `wechat_connector.py:1734` | `api/run_api.py:316`、`utils/humanize_delivery.py:92`、`main.py:267,326,328` |
| `send_typing` | 1107–1122 | `wechat_connector.py:2135` | 无 |
| `send_voice` | 1151–1178 | `wechat_connector.py:1225` | 无（orchestrator 工具名 `send_voice` 仅为裁决标记，见 `optimized_orchestrator.py:316-327`，不绑定本方法） |
| `send_audio_file` | 1179–1208 | `wechat_connector.py:1214` | 无 |
| `send_voice_clip` | 1209–1227 | `wechat_connector.py:2213` | 无 |
| `send_image` | 1228–1256 | **无** | **无** |
| `send_emoji` | 1257–1282 | **无** | **无** |

## ③ 内部依赖

### 3.1 本文件顶部 import（本分片直接/间接依赖）

| 来源 | 符号 | 用途 |
|------|------|------|
| 标准库 | `asyncio`、`base64`、`concurrent.futures`、`json`、`logging`、`os`、`random`、`re`、`threading`、`time`、`uuid`、`OrderedDict`、`suppress`、`dataclass/field`、`Path`、`TYPE_CHECKING/Any`、`quote` | 网络/并发/编解码/结构化辅助 |
| 第三方 | `requests` | `_post_api` / `_fetch_qr_code` / `_poll_qr_status` 唯一 HTTP 客户端 |
| 仓内 | `utils.humanize_config.DELAY_MODES`、`MAX_SEGMENTS as _SPLIT_MAX_SEGMENTS` | 文本分段与人化档位（分片外消费，顶部导入保留） |
| 仓内 | `utils.local_time.now_local` | 状态时间戳 |
| 仓内 | `wechat_direct.media_upload.DEFAULT_CDN_BASE_URL` | CDN 基址 |
| 惰性导入（函数内） | `.media_upload`（`upload_bytes` / `voice_item` / `file_item` / `MEDIA_TYPE_VOICE` / `MEDIA_TYPE_FILE`）、`utils.async_utils.run_on_shared_loop`、`voice.audio_converter.AudioFormatConverter` | 语音 CDN 上传、共享循环桥接、silk/amr 转码 |

### 3.2 谁 import 本模块（仓内反向依赖，精确到 file:line）

| 引用方 | 行 | 取的符号 | 与本分片关系 |
|--------|----|----------|----------------|
| `wechat_direct/__init__.py` | 1, 3 | `WeChatConnector, get_connector, get_wechat_state`（`__all__` 三件套） | 包出口；不含本分片私有函数 |
| `wechat_direct/connector_registry.py` | 55 | `WeChatConnector` | 通道注册表实例化 |
| `utils/proactive_voice_delivery.py` | 203, 215 | `voice_send_blocked`、`send_voice_clip_to` | **本分片唯一外部直接调用点**（`send_voice_clip_to`） |
| `api/routers/chat_routes.py` | 348, 366, 386 | `get_wechat_state` | 分片外符号 |
| `api/routers/misc_routes.py` | 99, 525 | `get_wechat_state` | 分片外符号 |
| `api/routers/wechat_channel_routes.py` | 108, 139, 222 | `load_session_qrcode`、`token_window_state` | 分片外符号 |
| `proactive/scheduler.py` | 1464 | `token_window_state` | 分片外符号 |
| `speaker/speaker.py` | 68 | `split_reply_for_wechat` | 分片外符号 |
| `utils/humanize_delivery.py` | 61–64 | `_speaker_reply_hard_limit`、`split_reply_for_wechat` | 分片外符号 |

### 3.3 隐形引用通道扫描结论（验收要求逐项覆盖）

| 通道 | 扫描模式 | 命中 | 结论 |
|------|----------|------|------|
| 包出口 `__all__` | `__init__.py` 全文 | 仅 `WeChatConnector/get_connector/get_wechat_state` | 本分片 0 个私有名进入出口 |
| `getattr(` 字符串 | 全仓 444 处 `getattr(` 逐一比对本分片 22 个符号名 | 0 处以字符串形式取本分片符号 | 无隐形取用；已知隐形契约仅 `utils/humanize_delivery.py:65-66` 的 `_peer_lock` / `_session_key`（属类方法域，非本分片） |
| `hasattr(` | 全仓 191 处 | 0 处命中本分片符号 | 无 |
| `setattr(` | 全仓 12 处 | 0 处命中本分片符号 | 无 |
| 动态 import | `importlib`、`__import__` 共 6 处（`cache/redis_client.py`、`persona_extractor/web_enricher.py`、`shisi/character/validator.py`、`tools/builtin/profile_agent_tools.py`） | 目标均为 `time/crawl4ai/asyncio`，无 `wechat_connector` | 无动态加载 |
| `eval(` | 全仓 0 处 | — | 无 |
| `try/except ImportError` | 全仓 61 处 | 无一处导入本分片私有名 | 无半更新兜底引用 |
| 测试引用 | `tests/` 全量 grep 本分片全部符号 | 0 命中 | 现役 `tests/rules` 不约束本分片行为 |

## ④ 可删候选

> 裁决原则：线上通道代码，宁可归"观察项"不误杀；下列每条附 grep 证据（模式 + 命中数 + 结论）。
> 排除项先行：`_send_voice_message` 与 `_send_audio_file_message` **均为双活口**（模块函数链 + 类方法链各一条分支），复核后不可删；`native_voice_bubble_enabled` 开关在 752、1213 两处接线，不可删。

### 候选 1（置信度：中-高）— `_send_image_message` 及包装类方法 `send_image`

| 项 | 内容 |
|----|------|
| 行号区间 | 模块函数 `781–800`（20 行）；类方法 `1228–1256`（29 行） |
| 零引用证据 | 模式 `_send_image_message`：全仓 2 命中（定义 781 + 内部 1239），外部 0；模式 `send_image`：外部 0 命中（`proactive_voice_delivery.py:215` 等命中为子串 `send_voice_clip_to`，已人工剔除）；类方法 `self.send_image`：本文件 0 调用；`tests/` 0 命中；`getattr/hasattr/setattr/__import__/importlib/eval` 0 命中。仓内外发图片报文构造（`image_item` / `message_type: 3`）除本函数外无第二处；`media_upload.image_item`（`media_upload.py:195`）同样零调用，旁证外发图片链路整体未启用 |
| 备注 | 未发现任何替代外发图片实现；但线上通道可能预留"发图"能力，删除前需产品侧确认无规划，建议先挂观察日志一个迭代再落地 |

### 候选 2（置信度：中-高）— `_send_emoji_message` 及包装类方法 `send_emoji`

| 项 | 内容 |
|----|------|
| 行号区间 | 模块函数 `801–819`（19 行）；类方法 `1257–1282`（26 行） |
| 零引用证据 | 模式 `_send_emoji_message`：全仓 2 命中（定义 801 + 内部 1266），外部 0；模式 `send_emoji`：外部 0、内部 `self.send_emoji` 0；`tests/` 0；隐形通道 0。仓内外发表情报文构造（`emoji_item` / `message_type: 47`）除本函数外无第二处 |
| 备注 | 同候选 1，属"预留能力"风险，建议观察后再删 |

### 候选 3（置信度：中，观察项）— `_save_qr_to_file`

| 项 | 内容 |
|----|------|
| 行号区间 | `537–549`（13 行） |
| 零引用证据 | 模式 `_save_qr_to_file`：全仓 2 命中（定义 537 + 内部 936），外部 0。唯一调用点 `_save_local_qr`（932–936）的 `else` 分支仅在 `self.owner_user_id is None` 时进入；生产构造链 `main.py:173-181` 与 `connector_registry.py:72-86` 均显式传入非 None `owner_user_id` |
| 保留风险 | 遗留全局 `_connector` 路径仍被 `api/deps.py:67-68` 的无参 `get_connector()` 触达，`get_wechat_state()`（288–299）也保留了全局回退；在确认全局单例连接器不再被实例化之前，本符号只宜列观察项，不宜直接删 |

### 候选 4（跨分片旁证，观察项）— `media_upload.image_item`

| 项 | 内容 |
|----|------|
| 位置 | `wechat_direct/media_upload.py:195`（不在本分片，仅记录） |
| 证据 | 模式 `image_item(` 全仓仅定义处 1 命中；与候选 1 同属未启用的外发图片 CDN 链路，待分片 owner 复核 |

### 候选 5（排除项，非可删）— 语音双通道复核记录

| 符号 | 复核结论 |
|------|----------|
| `_send_voice_message`（642–705） | 活口 A：`send_voice_clip_to` 气泡分支 762；活口 B：类方法 `send_voice` 1162。函数内还含 CDN 上传失败回落内联协议（type 34）的兜底分支，**保留** |
| `_send_audio_file_message`（711–740） | 活口 A：`send_voice_clip_to` 文件分支 770；活口 B：类方法 `send_audio_file` 1190。**保留** |
| `native_voice_bubble_enabled`（707–710） | 752、1213 两处接线；环境变量 `WECHAT_NATIVE_VOICE_BUBBLE` 未在 `.env.example` / `config/system.yaml` 登记，默认 `"0"` → 走文件语音分支；开关本身**保留**，但文档缺口见 §⑥ 风险 |

## ⑤ 必须保留（生产调用链证据）

1. **`send_voice_clip_to`（741–780）是本分片唯一对外暴露的语音发送出口**：外部直接证据 `utils/proactive_voice_delivery.py:215`（import）→ `:216`（调用，主动语音投递链）；内部证据 `wechat_connector.py:1708`（`_drain_outbox` 主动语音出箱链）。经 `voice_send_blocked` 闸 → base64 编码 → 气泡/文件双分支 → `_api_ok` 归一。删任一上下游符号都会断主动语音。
2. **`_post_api` / `_api_ok` 是全部 iLink 报文的底座**：`_post_api` 10 个内部调用点覆盖文本、typing、语音、文件、图片、表情、长轮询；`_api_ok` 8 个内部调用点是所有发送结果的唯一归一判据（777、1118、1137、1167、1197、1245、1271、1805）。二者删除即断整链。
3. **登录态与长轮询链必须保留**：`_get_updates`（1500 主轮询循环；1292/1327 重连探测）、`_fetch_qr_code`（1309/1373 二维码生成与刷新）、`_poll_qr_status`（1356 扫码状态轮询）、`_load_credentials`（1285/1319 凭证预读）、`_save_credentials`（1388 登录成功落盘）、`_build_headers`（608）、`_ensure_trailing_slash`（571/577/607）、`_random_wechat_uin`（561）共同构成扫码登录与 token 重连链；任一缺失则通道无法建立。
4. **消息处理与并发回调链必须保留**：`_call_user_manager`（2137，接入 `mgr.process_message`，桥接 reply/typing sender 与共享循环）、`_run_async_coro`（2351 视觉描述、2365 ASR 转录）、`_log_msg_task_failure`（1571 线程池崩溃回调）、`_send_text`（1132/1800/2160 正常回复、异常兜底通知）、`_send_typing`（1114 ← 2135 typing_hook）。

## ⑥ 行为契约草案（可直接翻译为 pytest）

1. `_post_api`：`requests.exceptions.Timeout` 时返回 `{"ret": 0, "msgs": [], "timeout": True}`；其余网络异常按原始异常抛出；`quiet=False` 时超时记 debug、其他错误记 error。
2. `_api_ok`：非 dict → `(False, 类型名)`；`resp["timeout"]` 真值 → `(False, "请求超时…")`；`ret` 缺省且无 `errcode/errmsg` → `(True, "")`；`int(ret) == 0` → `(True, "")`；`ret` 非数值 → `(False, "ret 非数值…")`；其余 → `(False, f"ret={code} errmsg=…")`。
3. `_send_text`：固定 `message_type=2`、`item_list[0].type=1`；`client_id` 为 `uuid4().hex[:16]`；`context_token` 原样透传；经 `_post_api("ilink/bot/sendmessage", …)` 发出。
4. `_send_voice_message`：b64 解码成功且非空 → 先走 `media_upload.upload_bytes(MEDIA_TYPE_VOICE)` CDN 链，上传异常回落内联协议；内联分支固定 `message_type=34`、`item.type=34`、`voice_item` 含 `voice_data/duration/voice_format`；b64 非法时按空音频走回落分支，不抛解码异常。
5. `_send_audio_file_message`：解码后空字节 → `raise ValueError("音频内容为空")`；非空 → `upload_bytes(MEDIA_TYPE_FILE)` 后 `build_message(file_item(...))` 发出。
6. `native_voice_bubble_enabled()`：仅当 `WECHAT_NATIVE_VOICE_BUBBLE` 取 `{1, true, yes, on}`（去空白、大小写不敏感）为 `True`；缺省或 `"0"` → `False`。
7. `send_voice_clip_to`：空 `audio_bytes` → `(False, "empty_audio")`；`voice_send_blocked(...)` 命中 → `(False, "auth_blocked")`；函数体内任何异常被捕获并返回 `(False, type(e).__name__)`；成功路径结果经 `_api_ok` 归一，错误信息截断 120 字符。
8. `_call_user_manager`：`reply_sender/typing_sender` 经 `asyncio.to_thread` 桥接为协程回调；`concurrent.futures.TimeoutError` → `{"reply": "", "error": "timeout"}`；无 `reply_sender` 时共享循环超时 120s，有 `reply_sender` 时不限超时。

---

### 附：阻塞 / 风险

- **预留能力误杀风险**：候选 1/2（图片、表情外发）在仓内无调用，但线上通道代码可能是产品预留；删前需确认无外发图片/表情规划，建议先加观察日志跑一个迭代。
- **遗留全局连接器未清零**：`_save_qr_to_file` 仍被 `owner_user_id is None` 分支引用，而 `api/deps.py:68` 无参 `get_connector()` 与 `get_wechat_state()` 保留全局回退；在确认全局单例不再实例化前，候选 3 只宜观察。
- **开关文档缺口**：`WECHAT_NATIVE_VOICE_BUBBLE` 未登记到 `.env.example` / `config/system.yaml`，默认走文件语音分支；若后续切气泡分支，`_send_voice_message` 的内联回落仍是依赖，不可一并清理。
- **行数口径**：任务基线登记 2397 行，实测 2401 行（差 4 行）；落地分片切割前需复核行号区间是否漂移。
- **跨分片旁证**：`media_upload.image_item`（`media_upload.py:195`）零调用，与候选 1 同链，待 media_upload 分片 owner 复核。
