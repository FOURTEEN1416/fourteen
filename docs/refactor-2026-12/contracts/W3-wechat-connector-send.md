# W3 契约卡片 — wechat_direct/wechat_connector.py（WeChatConnector 实例状态与出站发送分片 850–1282）

> 审计基线：worktree `D:\Desktop\ai-girlfriend-refactor`，分支 `wt/refactor-legacy-wechat`，HEAD `e128297`。
> 审计方式：只读源码；grep 排除 `data/archive/`、`大创赛报名以及后期发展/`、`node_modules/`、`frontend/node_modules/`、`.git/`、`backups/`、`aoci.code.txt`、`LOG.md`、`docs/`。
> 裁决口径：判删必须覆盖 `__all__`、`getattr(`/`hasattr(` 字符串、字符串动态 import、`try/except ImportError` 四类隐形引用，并额外查 `setattr(`、`connector.名(`、`self.名(`。认证掉线恢复链无替代实现，一律保留。
> 跨分片邻卡：W1（parsing/split）、W2（API 层模块函数 `_send_text/_send_typing/_send_voice_message/_send_audio_file_message/_send_image_message/_send_emoji_message/send_voice_clip_to` 等）；本卡只裁 `WeChatConnector` 类内 850–1282 行。

## ① 文件元信息

| 项 | 内容 |
|----|------|
| 文件路径 | `wechat_direct/wechat_connector.py` |
| 文件总行数 | 2397 行（分片覆盖 850–1282；类本体 850–2397） |
| 在生产导入链中的位置 | 包级出口 `wechat_direct/__init__.py:1` re-export `WeChatConnector`（`__all__` :3）；控制台模式装配 `main.py:160` import → `:173` 实例化；通道注册表装配 `wechat_direct/connector_registry.py:55` import → `:84`/`:86` 实例化；API 侧经 `api/deps.py:66` `get_wechat_connector()` 取注册表实例。 |
| 本分片职责一句话 | 持有单通道实例状态（归属人/凭证路径/认证状态/执行器/日限流计数），实现掉线恢复状态机与按 peer 串行化的文本、typing、语音、图片、表情出站发送面。 |

## ② 本分片符号表

> 引用数 = 本分片文件之外的 distinct `file:line` 引用点；**类外实例调用**与**类内自调**分列计数。隐形 getattr 引用单独标注。

| 符号名 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 引用数（类外 / 类内） |
|--------|------|--------|------|--------------------------|------------------------|
| `WeChatConnector` | 类 | 850 | 1548（850–2397） | 类外：`wechat_direct/__init__.py:1` re-export；`main.py:160` import、`:173` 实例化；`connector_registry.py:55` import、`:84`/`:86` 实例化；`api/deps.py:66` 工厂取实例 | 类外 5 / 类内 0（类本体） |
| `__init__` | 实例方法 | 851 | 69（851–919） | 类外：`main.py:173`、`connector_registry.py:84`、`:86` 构造；`main.py:183` 回写 `allow_interactive_login` | 类外 3 / 类内 — |
| `_session_key` | 实例方法 | 920 | 4（920–923） | 类外：⚠️ `utils/humanize_delivery.py:66` `getattr(connector, "_session_key", None)`（隐形引用，判删红线）；类内：`:1105`、`:1754`、`:1760`、`:1870`、`:1899`、`:2036`、`:2316` | 类外 1（getattr）/ 类内 7 |
| `_peer_wxid_from_session` | 静态方法 | 924 | 4（924–927） | 类内：`:1658` | 类外 0 / 类内 1 |
| `_merge_session_state` | 实例方法 | 928 | 4（928–931） | 类内：`:954`、`:1031`、`:1057`、`:1411`、`:1439`、`:1455`、`:1525`、`:1568`、`:2034` | 类外 0 / 类内 9 |
| `_save_local_qr` | 实例方法 | 932 | 5（932–936） | 类内：`:1299`、`:1315`、`:1318`、`:1334`、`:1376`、`:1399`、`:1418` | 类外 0 / 类内 7 |
| `_set_auth_state` | 实例方法 | 937 | 19（937–955） | 类内：`:1021`、`:1039`、`:1297`、`:1332`、`:1410`、`:1419`、`:1426`、`:1433`、`:1438`、`:1454`、`:1473`、`:1521`、`:1561`、`:2400` | 类外 0 / 类内 14 |
| `_auth_send_blocked` | 实例方法 | 956 | 20（956–975） | 类内：`:1103`、`:1111`、`:1128`、`:1157`、`:1185`、`:1234`、`:1262`、`:1775` | 类外 0 / 类内 8 |
| `_delete_invalid_credentials` | 实例方法 | 976 | 18（976–993） | 类内：`:1056` | 类外 0 / 类内 1 |
| `_record_channel_state_event` | 实例方法 | 994 | 26（994–1019） | 类内：`:1069` | 类外 0 / 类内 1 |
| `_auto_reauth` | 实例方法 | 1020 | 27（1020–1046） | 类内：`:1540` | 类外 0 / 类内 1 |
| `_enter_needs_reauth` | 实例方法 | 1047 | 42（1047–1088） | 类内：`:1436`、`:1547` | 类外 0 / 类内 2 |
| `_resolve_send_target` | 实例方法 | 1089 | 10（1089–1098） | 类内：`:1100`、`:1108`、`:1124`、`:1153`、`:1181`、`:1230`、`:1258` | 类外 0 / 类内 7 |
| `send_text` | 实例方法 | 1099 | 8（1099–1106） | 类外实例调用：`main.py:267`、`main.py:326`、`main.py:328`、`api/run_api.py:316`、`utils/humanize_delivery.py:92`；类内：`:1734` | 类外 5 / 类内 1 |
| `send_typing` | 实例方法 | 1107 | 16（1107–1122） | 类内：`:2135`（`typing_hook` 经 `_call_user_manager(typing_sender=...)` 回传） | 类外 0 / 类内 1 |
| `_send_text_unlocked` | 实例方法 | 1123 | 28（1123–1150） | 类内：`:1106`（`send_text` 持锁后委托） | 类外 0 / 类内 1 |
| `send_voice` | 实例方法 | 1151 | 28（1151–1178） | 类内：`:1225`（`send_voice_clip` 原生气泡分支） | 类外 0 / 类内 1 |
| `send_audio_file` | 实例方法 | 1179 | 30（1179–1208） | 类内：`:1214`（`send_voice_clip` 文件回落分支） | 类外 0 / 类内 1 |
| `send_voice_clip` | 实例方法 | 1209 | 19（1209–1227） | 类内：`:2213`（入站回复语音投递） | 类外 0 / 类内 1 |
| `send_image` | 实例方法 | 1228 | 29（1228–1256） | 无（详见 §④ 候选 1） | 类外 0 / 类内 0 |
| `send_emoji` | 实例方法 | 1257 | 26（1257–1282） | 无（详见 §④ 候选 2） | 类外 0 / 类内 0 |

## ③ 内部依赖

### 本分片 import 了谁

**模块顶部静态依赖**（`wechat_connector.py:1–25`）：
- 标准库：`asyncio`、`base64`、`binascii`、`concurrent.futures`、`json`、`logging`、`os`、`random`、`re`、`threading`、`time`、`uuid`、`collections.OrderedDict`、`contextlib.suppress`、`dataclasses.dataclass/field`、`pathlib.Path`、`typing.TYPE_CHECKING/Any`、`urllib.parse.quote`、第三方 `requests`。
- 业务模块：`utils.humanize_config`（`DELAY_MODES` :22、`MAX_SEGMENTS as _SPLIT_MAX_SEGMENTS` :23）、`utils.local_time.now_local` :24、`wechat_direct.media_upload.DEFAULT_CDN_BASE_URL` :25；`TYPE_CHECKING` 下 `speaker.types.DeliveryResult` :28。

**分片内调用的模块级函数/常量**（W2 邻卡符号，非本卡可删对象）：
- 状态持久化：`update_session_state` :218、`_merge_state` :276、`save_session_qrcode` :224、`_save_qr_to_file` :537、`CREDENTIALS_PATH` :300、`_STATE_FILE` :61、`CONTEXT_TOKENS_PATH` :301、`token_window_state` :305、`channel_paths`（:183/:208/:225/:243/:321 函数内延迟 import）。
- 出站 HTTP：`_send_text` :626、`_send_typing` :638、`_send_voice_message` :642、`_send_audio_file_message` :711、`_send_image_message` :781、`_send_emoji_message` :801、`_api_ok` :589、`native_voice_bubble_enabled` :707。
- 跨分片类内方法：`_load_context_tokens`（`:905` 构造调用）、`_get_context_token`（:1131/:1161/:1189/:1238/:1265）、`login` :1283（`:1036` 自动重认证调用）。

**方法内延迟 import**：
- `shisi.agent_plane.event_ledger`（`EVENT_CHANNEL_STATE`、`default_ledger`，:998–1001，`_record_channel_state_event`）。
- `proactive.runtime_plane.presence_release`（:1072–1073，`_enter_needs_reauth`）。
- `wechat_direct.connector_registry.get_registry`（:1077–1079，终态回收）。
- `voice.audio_converter.AudioFormatConverter`（:1215，`send_voice_clip` 转码）。

### 被谁 import（精确到 file:line）

- `wechat_direct/__init__.py:1` — `from .wechat_connector import WeChatConnector, get_connector, get_wechat_state`。
- `wechat_direct/connector_registry.py:55` — `from wechat_direct.wechat_connector import WeChatConnector`；`:185` — `from wechat_direct import wechat_connector as wc`。
- `main.py:160` — `from wechat_direct import WeChatConnector, channel_paths`（包级 re-export 路径）。
- 其余包外 import 均取模块级函数（`get_wechat_state` / `load_session_qrcode` / `token_window_state` / `split_reply_for_wechat` / `voice_send_blocked` / `send_voice_clip_to`），落点为 W2 邻卡：`api/routers/chat_routes.py:348,366,386`；`api/routers/misc_routes.py:99,525`；`api/routers/wechat_channel_routes.py:108,139,222`；`proactive/scheduler.py:1464`；`speaker/speaker.py:68`；`utils/humanize_delivery.py:61-64`；`utils/proactive_voice_delivery.py:203,215`。

### 四类隐形引用排查结论

| 类别 | 证据 | 结论 |
|------|------|------|
| `__all__` re-export | `wechat_direct/__init__.py:3` `__all__ = ["WeChatConnector", "get_connector", "get_wechat_state"]`；本分片方法名均未列入包级出口 | 无经包名再导出的方法隐形引用 |
| `getattr(obj, "名")` / `hasattr(obj, "名")` 字符串 | 全仓 `getattr(`/`hasattr(` 扫描：作用于 connector 实例的仅 `utils/humanize_delivery.py:30`（`humanize_scope`）、`:54`（`send_reply_segments`）、`:65`（`_peer_lock`，跨分片 :1636）、`:66`（`_session_key`，:920）；`wechat_channel_routes.py:218,232`、`run_api.py:278,287,315,320`、`scheduler.py:1107`、`connector_registry.py:187,223,243,257,285`、`main.py:261` 只读 `token/bot_id/owner_user_id/slot/_terminal_state/_stop` 等属性。**无一处字符串取 `send_image/send_emoji/send_voice/send_audio_file/send_voice_clip/send_typing/_send_text_unlocked/_resolve_send_target`** | 除 `_session_key`（红线，见 §⑤）外，本分片其余方法无内省回访 |
| 字符串动态 import（`importlib` / `__import__`） | 全仓 `__import__` 仅 `cache/redis_client.py:155,157`（time）；`importlib.util` 仅 `persona_extractor/web_enricher.py:322`（crawl4ai 探测）；均不加载本模块 | 无动态导入 |
| `try/except ImportError` 兜底 | `api/run_api.py:352,385` 的 `except ImportError` 包裹 `scripts.migrate_legacy_wechat_channel`（独立迁移脚本）；`:21,:184` 包裹数据库/可选依赖；其余 `except ImportError` 站点均为第三方库降级。无一处兜底 import `wechat_connector` | 无降级兜底掩盖 |
| 补充：`setattr(` / `connector.名(` / `self.名(` | `setattr` 仅 `wechat_channel_routes.py:45`（row 实体字段）、`persona_extractor/*`（画像属性）、`tone_mimic.py:197,203`；connector 实例点号调用全量见 §② 各符号引用点 | 无动态属性写入回填本分片方法 |

## ④ 可删候选

> 裁决口径：下列候选均已在 §③ 覆盖四类隐形引用 + `setattr`/点号调用排查。`send_voice` 与 `send_audio_file` 两条语音路径、`_resolve_send_target` 的存活结论单列。

| # | 符号/耦合项 | 行号区间 | 行数 | 零引用证据 | 置信度 |
|---|-------------|----------|------|------------|--------|
| 1 | `WeChatConnector.send_image`（耦合模块级 `_send_image_message` :781–800，W2 邻卡） | 1228–1256 | 29 | ① grep `send_image`：除定义 :1228 与模块函数 `_send_image_message` :781/:1239 外，全仓 0 实例调用；tools/orchestrator/api/proactive/speaker 无图片出站调用；② grep `image_bytes`：仅角色卡 PNG 编解码（`shisi/character/*`）与本方法 :1231/:1237；③ 配置类（yaml/json/toml）0 命中；④ getattr/hasattr 字符串 0（§③）；⑤ `tests/rules/` 0 引用；⑥ 模块级 `_send_image_message` 唯一 caller 即 :1239，删方法后该函数一并成死码。 | **高**：代码事实零调用；出站图片路径在生产链中不存在（入站图片走 `_describe_image` 描述，非出站）。 |
| 2 | `WeChatConnector.send_emoji`（耦合模块级 `_send_emoji_message` :801–819，W2 邻卡） | 1257–1282 | 26 | ① grep `send_emoji`/`emoji_md5`：除定义 :1257、模块函数 :801/:1266 外全仓 0 调用；② 配置类 0；③ getattr/hasattr 字符串 0（§③）；④ tests 0；⑤ `_send_emoji_message` 唯一 caller 即 :1266。 | **高**：代码事实零调用；表情出站通道未接线。 |
| 3 | `WeChatConnector._send_text_unlocked` | 1123–1150 | 28 | ① grep `_send_text_unlocked`：仅 :1106 内部委托 + :1123 定义；② 类外 0 实例调用，getattr 字符串 0；③ 非独立死代码——它是 `send_text` 持锁后的未锁体，删除须把发送逻辑上提回 `send_text` 并保留 `_peer_lock` 包裹。 | **中**：薄内部封装；适合在文本发送链重构时内联，不建议独立先删。 |
| 4 | `WeChatConnector.send_audio_file` | 1179–1208 | 30 | ① 类外 0 实例调用；唯一 caller :1214（`send_voice_clip` 原生气泡关闭时的文件回落分支）；② 该分支受 `native_voice_bubble_enabled()` :1213 门控；③ 非死代码：门控关闭时运行时可达。 | **中**：门控活分支；仅在确认原生气泡恒开、或移除文件回落策略后，连同 :1213–1214 分支一并评估。 |
| 5 | `WeChatConnector.send_voice` | 1151–1178 | 28 | ① 类外 0 实例调用；唯一 caller :1225（`send_voice_clip` 转码 silk/amr 后的原生气泡分支）；② ⚠️ 同名干扰：`orchestrator/tool_gate.py:60,81` 的 `"send_voice"` 是 LLM 工具名标签（`extract_voice_decision` 只取布尔裁决），**不是**对本方法的调用；③ 非死代码：门控开启且转码成功时运行时可达。 | **中**：门控活分支；与候选 4 同属 `send_voice_clip` 双语音路径，不可独立拆删。 |

### 专项结论：两条语音发送路径

- **原生气泡路径**：`send_voice_clip`（:1209）→ 转码 silk/amr → `send_voice`（:1151）→ 模块级 `_send_voice_message`（:642）。
- **文件回落路径**：`send_voice_clip`（:1209）→ `send_audio_file`（:1179）→ 模块级 `_send_audio_file_message`（:711）。
- 两条路径**都还挂在 `send_voice_clip` 的门控分支上，运行时均可达**；但二者都没有类外实例调用。类外语音投递另有两条平行通道：类方法 `send_voice_clip` ← 入站回复 :2213；模块函数 `send_voice_clip_to`（:741）← 出站箱 :1708、`utils/proactive_voice_delivery.py:216`。四条名称相近，删改前必须按 §⑦ R2 区分。

### 专项结论：`_resolve_send_target`

- **仍在使用，不可删**：类内 7 个发送方法入口均调用（:1100/:1108/:1124/:1153/:1181/:1230/:1258），是 D16「谁扫码谁聊」主动发送目标校验闸门；owner 非空时拒绝空目标并记 warning。

### 低引用但非死代码（观察项，不可独立删）

| 符号 | 行号区间 | 行数 | 存活证据 | 备注 |
|------|----------|------|----------|------|
| `send_typing` | 1107–1122 | 16 | 类内 :2135 经 `typing_sender` 回传 `_call_user_manager` | 输入中状态提示链，活 |
| `send_voice_clip` | 1209–1227 | 19 | 类内 :2213 入站回复语音投递 | 语音方法表面入口，活 |
| `_peer_wxid_from_session` | 924–927 | 4 | 类内 :1658 | 会话键反解 peer，活 |
| `_merge_session_state` | 928–931 | 4 | 类内 9 处状态落盘 | 状态持久化闸门，活 |
| `_save_local_qr` | 932–936 | 5 | 类内 7 处二维码落盘 | 活 |

## ⑤ 必须保留（生产调用链证据）

1. **`_session_key`（⚠️ getattr 隐形引用红线，单独标注）**
   - 隐形引用：`utils/humanize_delivery.py:66` `session_key = getattr(connector, "_session_key", None)`；:67–68 `if callable(lock) and callable(session_key): with lock(session_key(peer)):`。
   - 类内 7 处调用（:1105/:1754/:1760/:1870/:1899/:2036/:2316），构成 peer 隔离键。
   - 删除不会报错，只会静默退化到 `humanize_delivery.py:70–71` 无锁分支，丢失逐 peer 串行化。**判删红线，除非同时改造 `utils/humanize_delivery.py`。**

2. **认证掉线恢复链六方法（无替代实现，整链保留）**
   - `_set_auth_state`（:937）：状态写入 + session 状态合并，类内 14 处；
   - `_auth_send_blocked`（:956）：出站前认证/令牌窗口闸门，类内 8 处；
   - `_delete_invalid_credentials`（:976）：终态清理凭证文件，:1056；
   - `_record_channel_state_event`（:994）：通道状态事件入账本，:1069；
   - `_auto_reauth`（:1020）：退避重认证循环，:1540；
   - `_enter_needs_reauth`（:1047）：终态回收（presence 释放 + registry 退役 + 停通道），:1436/:1547。
   - 链证据：`login` 失败/凭证失效 → `_enter_needs_reauth`；重认证循环 `_auto_reauth` → `login(interactive=False)`；所有出站方法先过 `_auth_send_blocked`。仓内无第二套掉线恢复实现。

3. **`send_text`：主文本出站通道，5 处类外实例调用**
   - `main.py:267` `connector.send_text(text, to_user=peer)`；`main.py:326` `connector.send_text(msg, to_user=_clean(wxid))`；`main.py:328` `connector.send_text(msg)`；`api/run_api.py:316` `conn.send_text(text, to_user=peer)`；`utils/humanize_delivery.py:92` `connector.send_text(msg, to_user=peer)`。
   - 类内 :1734 出站箱默认分支亦调用。

4. **构造链与 D16 归属校验**
   - `__init__`（:851）三处实例化：`main.py:173`、`connector_registry.py:84`（带 user_manager）、`:86`（user_manager 传 None，owner 经 kwargs）；:863–867 强制 `owner_user_id` 非空，遗留全局通道形态已废除。`main.py:183` 回写 `allow_interactive_login`。

5. **跨分片红线记录：`_peer_lock`**（定义 :1636，不在本分片行段内）
   - `utils/humanize_delivery.py:65` `getattr(connector, "_peer_lock", None)`；删除同样静默退化到无锁分支。邻卡（分片 1283–2397）必须判保留。

## ⑥ 行为契约草案（可直接翻译 pytest）

1. `__init__`：`owner_user_id is None` 时抛 `ValueError`（D16 校验）；提供 `session_dir` 时凭证/状态/二维码/上下文令牌路径均派生自该目录，未提供时回落模块默认路径（`CREDENTIALS_PATH`/`_STATE_FILE`/`CONTEXT_TOKENS_PATH`）；构造末尾加载上下文令牌；`owner_user_id` 非空时消息执行器 `max_workers=2`，否则为 4。
2. `_session_key`：`owner_user_id` 非空返回 `f"{int(owner_user_id)}:{peer_wxid}"`；为 None 原样返回 `peer_wxid`；空 peer 不抛异常。
3. `_resolve_send_target`：owner 非空且 `to_user` 为空 → 记 warning 并返回 `""`；owner 非空且 `to_user` 非空 → 返回 `to_user`；owner 为 None 时回落 `self._last_user_id`。
4. `_auth_send_blocked`：`_terminal_state` 为真或 `auth_state == AUTH_STATE_NEEDS_REAUTH` → 返回 True；owner 为 None → 返回 False；`token_window_state` 抛异常按未知放行（False）；窗口 `state == "dead"` → 返回 True。
5. `send_text`：目标解析为空 → False；`_auth_send_blocked("文本")` 为真 → False；取得 `_peer_lock(_session_key(target))` 后委托 `_send_text_unlocked`，返回其布尔结果。
6. `send_voice_clip`：`audio_bytes` 为空 → False；`native_voice_bubble_enabled()` 为假 → 回落 `send_audio_file`；转码先试 silk、失败试 amr；两者均失败 → False；成功则经 `send_voice` 发原生气泡并返回布尔结果。
7. `_enter_needs_reauth`：已是 `_terminal_state` 直接 return；否则清空 `token`/`bot_id`，置 `AUTH_STATE_NEEDS_REAUTH` 与 `reauth_required_at`；删除无效凭证；合并 session 状态；追加 channel_state 事件；释放 presence 并回收 registry（两处失败仅记 warning 不中断）；最终 `_stop = True`、`_stop_reason = needs_reauth`。
8. `_auto_reauth`：先置 `AUTH_STATE_DEGRADED`；按 `REAUTH_BACKOFF_S` 退避重试至多 `MAX_REAUTH_ROUNDS`；`_stop` 置位立即返回 False；`login(interactive=False)` 成功 → 清零失败/重认证计数、置 connected 返回 True；全部轮次失败返回 False。

## ⑦ 阻塞 / 风险

- **R1（耦合删除，跨卡）**：候选 1/2 删除 `send_image`/`send_emoji` 时，必须连同 W2 邻卡模块级 `_send_image_message`（:781–800）、`_send_emoji_message`（:801–819）一并清理；这两个模块函数当前唯一 caller 就是对应死方法。勿只删方法留下孤儿 HTTP 封装。
- **R2（同名混淆，删改易误判）**：仓内四个名称相近的语音符号必须区分——类方法 `send_voice`（:1151，原生气泡）、类方法 `send_voice_clip`（:1209，方法面入口）、模块函数 `send_voice_clip_to`（:741，出站箱/主动投递用）、LLM 工具名标签 `"send_voice"`（`tool_gate.py:60,81`，仅布尔裁决）。`orchestrator/optimized_orchestrator.py:316,320,481,639` 命中的是工具标签，不是类方法调用。
- **R3（门控活分支不可独立拆）**：`send_voice`/`send_audio_file` 受 `native_voice_bubble_enabled()` 配置门控；删其一必须同时改 `send_voice_clip` 分支结构与门控策略，否则另一分支运行时可达性被破坏。
- **R4（静默退化红线）**：`_session_key`、`_peer_lock` 被 `utils/humanize_delivery.py:65–66` getattr 内省；删除不抛 AttributeError，只退化为无串行化分支，事故隐蔽。任何重构不得移除这两个方法，除非同步改造 humanize 投递层。
- **R5（测试覆盖）**：`tests/rules/` 现役 12 例无 connector 方法引用（基线 12 passed 不覆盖本分片）；删除候选 1/2 后建议补一条「图片/表情出站入口不存在」的契约测试，防止后续按旧表面重新接线。
- 阻塞项：无。
