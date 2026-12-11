# W7 契约卡片 — wechat_direct 绑定同步 / 出站媒体上传 / 包出口（binding_sync · media_upload · __init__）

> 审计基线：worktree `D:\Desktop\ai-girlfriend-refactor`，分支 `wt/refactor-legacy-wechat`，HEAD `e128297`。
> 审计方式：只读源码；grep 排除 `data/archive/`、`大创赛报名以及后期发展/`、`node_modules/`、`frontend/node_modules/`、`.git/`、`backups/`。
> 裁决口径：绑定同步属用户隔离与路由基座（AGENTS §3），除证明零调用外一律保留；"可删"必须带 grep 证据（模式 + 命中数 + 结论），显式覆盖 `__all__`、getattr/hasattr 字符串、字符串动态 import、try/except ImportError 四类隐形引用，另查 `setattr(`、`getattr(` 字符串参数，以及 `api/`、`proactive/`、`tools/`、`orchestrator/` 下的实例调用。
> 基线实测：`PYTHONPATH=worktree 根`，`py -3.12 -m pytest tests/rules -q` → **12 passed**（2026-12-11，改动前）。

## ① 文件元信息

| 项 | 内容 |
|----|------|
| 文件路径 A | `wechat_direct/binding_sync.py`（任务书口径约 234 行；`Get-Content` 实测 **236 行**） |
| 文件路径 B | `wechat_direct/media_upload.py`（任务书口径约 219 行；实测 **222 行**） |
| 文件路径 C | `wechat_direct/__init__.py`（任务书口径 2 行；实测 **3 行**，含尾部换行；内容为 1 条 import + 1 条 `__all__`） |
| 在生产导入链中的位置 | 包出口：`__init__.py:1` 从 `.wechat_connector` 导入 `WeChatConnector / get_connector / get_wechat_state`，:3 列入 `__all__`；`main.py:160`、`api/deps.py:67`、`api/routers/chat_routes.py:348/:366/:386`、`api/routers/misc_routes.py:99/:525` 等经此包级出口取符号。`binding_sync` 仅被 `wechat_connector.py:1408` 函数内延迟导入；`media_upload` 被 `wechat_connector.py:25` 顶部导入 `DEFAULT_CDN_BASE_URL`，并在 :652/:716 两处函数内延迟导入整个模块。两个模块都不在 `__init__.py` 的 `__all__` 内，也不被包外任何模块按名导入。 |
| 职责一句话 | **binding_sync**：D16「谁扫码谁聊」扫码登录后把扫码人 wxid 与 owner_user_id / 当前激活角色卡回填到 SQLite `wechat_bindings`，并提供一套未接线的批量规划-回填纯函数链；**media_upload**：iLink 出站媒体 CDN 上传（`getuploadurl` → AES-128-ECB/PKCS7 → POST 密文 → `x-encrypted-param`）与消息 item 构造；**__init__**：声明包对外出口三件套。 |

## ② 符号表

> 引用数 = 全仓 distinct `file:line` 引用点（排除 docs/LOG/CODE_GRAPH 等历史文档命中）；类别：**外部调用**（本模块以外的 py 文件）、**模块内自调**、**getattr/hasattr 隐形引用**。审计基准 HEAD `e128297`。

### 2.1 `wechat_direct/binding_sync.py`

| 符号名 | 所属文件 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 引用数 |
|--------|----------|------|--------|------|--------------------------|--------|
| `logger` | binding_sync.py | 模块级 `logging.Logger` | 10 | 1 | 外部 0；模块内 :23/:48/:87/:93/:96/:104/:108/:208/:224 记日志 | 0（外部） |
| `DEFAULT_CHARACTER_ID` | binding_sync.py | 常量 | 11 | 1 | 外部 0；模块内 :40/:49 | 0 |
| `ACTION_INSERT` | binding_sync.py | 常量 | 12 | 1 | 外部 0；模块内 :73/:122/:161 | 0 |
| `ACTION_UPDATE` | binding_sync.py | 常量 | 13 | 1 | 外部 0；模块内 :82/:122/:183 | 0 |
| `ACTION_NOOP` | binding_sync.py | 常量 | 14 | 1 | 外部 0；模块内 :77/:172 | 0 |
| `ACTION_CONFLICT` | binding_sync.py | 常量 | 15 | 1 | 外部 0；模块内 :149 | 0 |
| `ACTION_SKIP` | binding_sync.py | 常量 | 16 | 1 | 外部 0；模块内 :61/:90/:94/:97 | 0 |
| `ACTION_ERROR` | binding_sync.py | 常量 | 17 | 1 | 外部 0；模块内 :107 | 0 |
| `users_db_path` | binding_sync.py | 函数 | 18 | 7（18–24） | 外部 0；模块内 :91（`sync_login_binding`） | 1（内） |
| `_connect` | binding_sync.py | 函数（私有） | 25 | 5（25–29） | 外部 0；模块内 :99/:231 | 2（内） |
| `_connect_ro` | binding_sync.py | 函数（私有） | 30 | 7（30–36） | 外部 0；模块内 :194/:215。⚠️ 同名私有函数另见于 `proactive/target_eligibility.py:131`，互不构成引用 | 2（内） |
| `_utc_stamp` | binding_sync.py | 函数（私有） | 37 | 2（37–38） | 外部 0；模块内 :71 | 1（内） |
| `_normalize_character_id` | binding_sync.py | 函数（私有） | 39 | 2（39–40） | 外部 0；模块内 :40/:50/:59/:75/:140/:165/:175/:183/:205/:220 | 10（内） |
| `active_character_id` | binding_sync.py | 函数 | 41 | 10（41–50） | 外部 0；模块内 :100。⚠️ 与 `api/routers/character_routes.py:154` `get_active_character_id()` 不同名不同源，勿混 | 1（内） |
| `upsert_binding` | binding_sync.py | 函数 | 51 | 32（51–82） | 外部 0；模块内 :101/:233。⚠️ 与 `user_scheduler.py:357` `UserManager.upsert_binding(wxid, data)`（进程内缓存写）及 `character_routes.py:636/:672/:712` 调的该缓存方法**不同源**，三条命中不计入本符号 | 2（内） |
| `sync_login_binding` | binding_sync.py | 函数（生产入口） | 83 | 29（83–111） | 外部 1：`wechat_direct/wechat_connector.py:1408`（`from wechat_direct.binding_sync import sync_login_binding`）、:1409（`sync_login_binding(self.owner_user_id, self.scanner_wxid)`） | 1（外 1） |
| `BindingPlan` | binding_sync.py | `@dataclass(frozen=True)` | 112 | 11（112–122） | 外部 0；模块内 :127/:128/:145/:157/:168/:179（`plan_bindings` 构造） | 5（内） |
| `plan_bindings` | binding_sync.py | 函数 | 123 | 66（123–188） | 外部 0；模块内 0（仅被同文件未接线链 `read_existing_bindings`/`read_active_characters`/`apply_plan` 配套） | 0 |
| `read_existing_bindings` | binding_sync.py | 函数 | 189 | 21（189–209） | 外部 0；模块内 0 | 0 |
| `read_active_characters` | binding_sync.py | 函数 | 210 | 16（210–225） | 外部 0；模块内 0 | 0 |
| `apply_plan` | binding_sync.py | 函数 | 226 | 11（226–236） | 外部 0；模块内 0 | 0 |

### 2.2 `wechat_direct/media_upload.py`

| 符号名 | 所属文件 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 引用数 |
|--------|----------|------|--------|------|--------------------------|--------|
| `DEFAULT_CDN_BASE_URL` | media_upload.py | 常量 | 15 | 1 | 外部 1：`wechat_direct/wechat_connector.py:25`（`from wechat_direct.media_upload import DEFAULT_CDN_BASE_URL`）；模块内 :114（`upload_bytes` 默认参数） | 1（外 1） |
| `UPLOAD_MAX_RETRIES` | media_upload.py | 常量 | 16 | 1 | 外部 0；模块内 :79 | 0 |
| `MEDIA_TYPE_IMAGE` | media_upload.py | 常量 | 17 | 1 | 外部 0；模块内 0 | 0 |
| `MEDIA_TYPE_VIDEO` | media_upload.py | 常量 | 18 | 1 | 外部 0；模块内 0 | 0 |
| `MEDIA_TYPE_FILE` | media_upload.py | 常量 | 19 | 1 | 外部 1：`wechat_connector.py:719`（`media_type=media_upload.MEDIA_TYPE_FILE`） | 1（外 1） |
| `MEDIA_TYPE_VOICE` | media_upload.py | 常量 | 20 | 1 | 外部 1：`wechat_connector.py:655`（`media_type=media_upload.MEDIA_TYPE_VOICE`） | 1（外 1） |
| `ITEM_TYPE_TEXT` | media_upload.py | 常量 | 21 | 1 | 外部 0；模块内 0（文本 item 在 connector :634 内联构造） | 0 |
| `ITEM_TYPE_IMAGE` | media_upload.py | 常量 | 22 | 1 | 外部 0；模块内 :197（`image_item`） | 0 |
| `ITEM_TYPE_VOICE` | media_upload.py | 常量 | 23 | 1 | 外部 0；模块内 :169（`voice_item`） | 0 |
| `ITEM_TYPE_FILE` | media_upload.py | 常量 | 24 | 1 | 外部 0；模块内 :184（`file_item`） | 0 |
| `ITEM_TYPE_VIDEO` | media_upload.py | 常量 | 25 | 1 | 外部 0；模块内 0 | 0 |
| `MESSAGE_TYPE_BOT` | media_upload.py | 常量 | 26 | 1 | 外部 0；模块内 :218（`build_message`） | 0 |
| `VOICE_ENCODE_TYPES` | media_upload.py | 常量（dict） | 27 | 9（27–35） | 外部 0；模块内 :166 | 0 |
| `VOICE_SAMPLE_RATES` | media_upload.py | 常量（dict） | 36 | 1 | 外部 0；模块内 :167 | 0 |
| `aes_ecb_padded_size` | media_upload.py | 函数 | 37 | 2（37–38） | 外部 0；模块内 :130/:155 | 2（内） |
| `encrypt_aes_ecb` | media_upload.py | 函数 | 39 | 7（39–45） | 外部 0；模块内 :148 | 1（内） |
| `_aes_key_field` | media_upload.py | 函数（私有） | 46 | 2（46–47） | 外部 0；模块内 :173/:188/:201（voice/file/image 三个 item 共用） | 3（内） |
| `build_upload_url` | media_upload.py | 函数 | 48 | 7（48–54） | 外部 0；模块内 :144 | 1（内） |
| `UploadedMedia` | media_upload.py | `@dataclass(frozen=True)` | 55 | 7（55–61） | 外部 0（connector 未按名引用该类型，只持有实例）；模块内 :116 返回注解、:150 构造、:158/:182/:195 入参 | 0（外） |
| `_pick` | media_upload.py | 函数（私有） | 62 | 10（62–71） | 外部 0；模块内 :139/:140 | 2（内） |
| `_upload_ciphertext` | media_upload.py | 函数（私有） | 72 | 34（72–105） | 外部 0；模块内 :147 | 1（内） |
| `upload_bytes` | media_upload.py | 函数（生产入口） | 106 | 51（106–156） | 外部 2：`wechat_connector.py:653`（语音）、:717（文件） | 2（外 2） |
| `voice_item` | media_upload.py | 函数 | 157 | 25（157–181） | 外部 1：`wechat_connector.py:671` | 1（外 1） |
| `file_item` | media_upload.py | 函数 | 182 | 13（182–194） | 外部 1：`wechat_connector.py:728` | 1（外 1） |
| `image_item` | media_upload.py | 函数 | 195 | 12（195–206） | 外部 0；模块内 0（仅定义处） | 0 |
| `build_message` | media_upload.py | 函数 | 207 | 16（207–222） | 外部 2：`wechat_connector.py:669`（语音）、:726（文件） | 2（外 2） |

### 2.3 `wechat_direct/__init__.py`

| 符号名 | 所属文件 | 类型 | 起始行 | 行数 | 全仓引用点（file:line） | 引用数 |
|--------|----------|------|--------|------|--------------------------|--------|
| `WeChatConnector` | __init__.py（re-export） | 包出口类 | 1 | 1 | 外部：`main.py:160` import、:173 实例化；`wechat_direct/connector_registry.py:55` import、:84/:86 实例化；类本体定义于 `wechat_connector.py:850` | 4（外 4） |
| `get_connector` | __init__.py（re-export） | 包出口函数 | 1 | 1 | 外部：`api/deps.py:67` import、:68 调用；本体 `wechat_connector.py:283` | 2（外 2） |
| `get_wechat_state` | __init__.py（re-export） | 包出口函数 | 1 | 1 | 外部：`api/routers/chat_routes.py:348/:366/:386`、`api/routers/misc_routes.py:99/:525`；本体 `wechat_connector.py:288` | 5（外 5） |
| `__all__` | __init__.py | 包出口白名单 | 3 | 1 | 仅列上述三件套；`channel_paths`/`connector_registry`/`binding_sync`/`media_upload` 均不在其中（`from wechat_direct import channel_paths` 走子模块解析，不经 `__all__`） | — |

## ③ 内部依赖

### 3.1 三个模块 import 了谁（精确到 file:line）

**`binding_sync.py` 顶部导入**
- 标准库：`logging`（:3）、`sqlite3`（:4）、`contextlib.closing`（:5）、`dataclasses.dataclass`（:6）、`datetime.datetime / timezone`（:7）、`pathlib.Path`（:8）。
- 函数内延迟导入：`user_scheduler.UserManager`（:20，`users_db_path` 内取 `UserManager._resolve_users_db_path()`；外层 `except Exception` 兜底返回 `None`，非 `ImportError` 专项兜底）。
- 不导入本包任何其他模块。

**`media_upload.py` 顶部导入**
- 标准库：`base64`（:3）、`hashlib`（:4）、`math`（:5）、`secrets`（:6）、`collections.abc.Callable`（:7）、`dataclasses.dataclass`（:8）、`typing.Any`（:9）。
- 三方：`requests`（:11）；`cryptography.hazmat.primitives.ciphers.Cipher / algorithms / modes`（:12）、`cryptography.hazmat.primitives.padding.PKCS7`（:13）。
- 函数内延迟导入：`urllib.parse.quote`（:49，`build_upload_url` 内）。
- 不导入本包任何其他模块；HTTP 客户端经 `post_api` 注入，模块本身不拥有请求客户端。

**`__init__.py`**
- `from .wechat_connector import WeChatConnector, get_connector, get_wechat_state`（:1）。

### 3.2 被谁 import（精确到 file:line）

| 模块 | 引用方 file:line | 形态 |
|------|------------------|------|
| `binding_sync` | `wechat_direct/wechat_connector.py:1408` | 函数内延迟导入 `sync_login_binding`；:1409 调用 |
| `media_upload` | `wechat_direct/wechat_connector.py:25` | 顶部导入 `DEFAULT_CDN_BASE_URL` |
| `media_upload` | `wechat_direct/wechat_connector.py:652` | 函数内延迟导入整个模块（语音 CDN 链） |
| `media_upload` | `wechat_direct/wechat_connector.py:716` | 函数内延迟导入整个模块（文件 CDN 链） |
| `__init__` 三件套 | `main.py:160`；`api/deps.py:67`；`api/routers/chat_routes.py:348/:366/:386`；`api/routers/misc_routes.py:99/:525`；`wechat_direct/connector_registry.py:55` | 包级出口消费（详见 §2.3） |

**包外（`api/`、`proactive/`、`tools/`、`orchestrator/`、`utils/`、`speaker/`、`llm_provider/`、`shisi/`）按名 import 本三模块的命中：0。**

### 3.3 四类隐形引用排查结论

| 类别 | 证据（模式 + 命中） | 结论 |
|------|----------------------|------|
| `__all__` re-export | `__init__.py:3` 仅列 `WeChatConnector / get_connector / get_wechat_state`；`binding_sync`、`media_upload` 的任何符号均未进包级 `__all__`，两模块自身也无模块级 `__all__` | 无经包名再导出的隐形引用 |
| `getattr(obj, "名")` / `hasattr` 字符串 | 全仓 `getattr(`/`hasattr(`/`setattr(` 命中清单逐条核对：无一处字符串参数取 `binding_sync`/`media_upload`/`sync_login_binding`/`upload_bytes`/`voice_item`/`file_item`/`image_item`/`BindingPlan`/`build_message`/`UploadedMedia`（持久化结果文件 grep 复核 0 命中）。仓内 getattr 内省集中在 `utils/humanize_delivery.py:30/:54/:65/:66`（取 connector 的 `humanize_scope/send_reply_segments/_peer_lock/_session_key`，属邻片契约）与 `api/achievement_engine.py`、`tools/builtin/extra_tools.py` 等，均不触达本三模块 | 无内省回访 |
| 字符串动态 import（`importlib` / `__import__`） | 模式 `import_module|__import__|["']binding_sync["']|["']media_upload["']|["']wechat_direct`：`__import__` 仅 `tools/builtin/profile_agent_tools.py:555`（asyncio 线程桥）与 `shisi/character/validator.py:14`（正则扫描规则）；无一处以字符串加载本三模块；`importlib` 全仓 0 命中 | 无动态导入 |
| `try/except ImportError` 兜底 | `wechat_connector.py:1408` 的 `binding_sync` 导入位于 `login` 的 `confirmed` 分支内，**未**包 `except ImportError`；:652/:716 的 `media_upload` 导入同样无 ImportError 兜底。仓内 ImportError 兜底仅见于 `deploy/seed.py:169`、`api/app_factory.py:57`、`tools/builtin/character_crawler_tool.py:25/:30/:35`、`tools/builtin/extra_tools.py:15`，兜底对象均非本三模块 | 无降级兜底掩盖缺失 |

补充排查：`setattr(` 全仓无一处写本三模块符号名；`connector.名(`/实例点号调用已并入 §② 引用点；`tests/rules/` 对本三模块符号 **0 引用**（现役测试不含旧 `test_media_upload_cdn.py` 等，已随 v1.77 归档至 tag `archive-tests-scripts-20261211`）。

## ④ 可删候选

> 裁决总则：`binding_sync` 是 D16 扫码绑定回填入站，属用户隔离与路由基座；只有 `sync_login_binding` 及其内部依赖链被证明在跑，其余批量规划链按"零引用候选"登记，删除前需 owner 确认批量回填入口不做。`media_upload` 语音/文件链在生产，整文件不可删；图片/视频/文本枚举与 `image_item` 为零引用候选。

### 4.1 Top 可删候选（按置信度排序）

| # | 符号 / 整文件 | 行号区间 | 行数 | 零引用证据（模式 + 命中数 + 结论） | 置信度 |
|---|---------------|----------|------|------------------------------------|--------|
| 1 | `image_item`（media_upload.py） | 195–206 | 12 | 模式 `image_item(` 全仓仅定义处 1 命中；`wechat_connector.py:135/:156/:162` 的 `image_item`/`voice_item` 是入站解析局部变量（`item.get(...)` 赋值），非调用。旁证：connector 侧图片出站 `send_image`(:1228) / `_send_image_message`(:781) 亦零外部调用（模式 `send_image\|send_emoji\|_send_image_message\|_send_emoji_message` 全仓 6 命中，全部在 connector 内部定义与委托）；表情出站走 `type:47` 内联报文，media_upload 本就无表情辅助。四类隐形引用均 0（§3.3） | **高** |
| 2 | 图片/视频/文本枚举常量：`MEDIA_TYPE_IMAGE`(:17)、`MEDIA_TYPE_VIDEO`(:18)、`ITEM_TYPE_TEXT`(:21)、`ITEM_TYPE_IMAGE`(:22)、`ITEM_TYPE_VIDEO`(:25) | 17,18,21,22,25 | 各 1，合计 **5** | 逐符号全仓 grep：除定义处与 `image_item` 内部 :197 引用 `ITEM_TYPE_IMAGE` 外，0 命中；`upload_bytes(media_type=...)` 现有两处实参为 `MEDIA_TYPE_VOICE`(:655)、`MEDIA_TYPE_FILE`(:719)，无图片/视频类型传入；`ITEM_TYPE_TEXT` 无任何 item 构造使用。`MEDIA_TYPE_IMAGE/VIDEO`、`ITEM_TYPE_TEXT/VIDEO` 为完全死常量；`ITEM_TYPE_IMAGE` 仅服务候选 #1 | **高** |
| 3 | `plan_bindings`（binding_sync.py） | 123–188 | 66 | 模式 `plan_bindings` 全仓 0 外部命中；模块内亦无调用点。仅与同文件未接线的 `BindingPlan`/`read_existing_bindings`/`read_active_characters`/`apply_plan` 构成一套批量规划-回填纯函数链。无替代实现证据，也无现存调度点；按代码事实当前零引用，但属绑定子系统预留链 | **中**（建议保留至 owner 明确批量回填入口不做） |
| 4 | `BindingPlan` dataclass（binding_sync.py） | 112–122 | 11 | 模式 `BindingPlan` 全仓 0 外部命中；模块内仅 :127/:128/:145/:157/:168/:179 被候选 #3 构造，随 #3 同生共死；`writable` 属性 :120–122 仅服务 `apply_plan`(:228) | **中** |
| 5 | `read_existing_bindings`(:189–209) + `read_active_characters`(:210–225) + `apply_plan`(:226–236)（binding_sync.py） | 189–236 | 21 + 16 + 11 = **48** | 三函数模式全仓 0 外部命中、模块内 0 调用；`apply_plan` 内部复用 `upsert_binding`(:233)。这套读-规划-写闭环在仓内没有任何入口挂接；`sync_login_binding` 走的是另一条直写路径（§5.2），不经过它们 | **中** |

### 4.2 重点核查结论一：media_upload 图片/表情上传辅助是否整链零调用

**是，整链零调用（图片侧）；表情侧 media_upload 无辅助实现。** HEAD 证据：
- 出站图片 CDN 报文构造器 `image_item`（:195–206）：外部 0 调用，模块内 0 调用。
- 图片/视频类型枚举 `MEDIA_TYPE_IMAGE`、`MEDIA_TYPE_VIDEO`、`ITEM_TYPE_IMAGE`、`ITEM_TYPE_VIDEO`、`ITEM_TYPE_TEXT`：除 `image_item` 内部一处外 0 命中。
- 对照连接器侧：`send_image`(:1228)、`send_emoji`(:1257)、`_send_image_message`(:781)、`_send_emoji_message`(:801) 四个出站函数全仓 0 外部调用者；`_send_image_message` 用内联旧协议 `type:3/image_data`，不经 CDN 上传。
- 即"出站图片/表情能力"在 **connector 与 media_upload 双端均未接线**；media_upload 内图片链符号 = `image_item` 12 行 + `MEDIA_TYPE_IMAGE` 1 行 + `MEDIA_TYPE_VIDEO` 1 行 + `ITEM_TYPE_TEXT` 1 行 + `ITEM_TYPE_IMAGE` 1 行 + `ITEM_TYPE_VIDEO` 1 行，**合计 17 行**。

### 4.3 重点核查结论二：binding_sync 同步入口是否仍有调度点

**生产入口 `sync_login_binding` 仍有调度点，判保留；批量规划链无调度点，登记为候选 #3–#5。**
- 调度点：`wechat_connector.py:1408–1409`，位于 `login()` 扫码 `confirmed` 分支——拿到 bot token/身份后、置 CONNECTED 状态前，回填扫码人绑定。
- 该入口直连 `users_db_path` → `_connect` → `active_character_id` → `upsert_binding` → `_utc_stamp`/`_normalize_character_id`/`ACTION_*`，与 `plan_bindings`/`read_existing_bindings`/`read_active_characters`/`apply_plan` 无调用关系。
- 未发现第二处调度点（`api/`、`proactive/`、`tools/`、`orchestrator/`、`utils/` 按名引用 0 命中；getattr/动态 import/ImportError 四类隐形引用 0）。

### 4.4 整文件裁决

- **`media_upload.py` 不可整文件删除**：语音/文件 CDN 链在生产——`upload_bytes`(×2)、`voice_item`、`file_item`、`build_message`(×2)、`MEDIA_TYPE_VOICE/FILE`、`UploadedMedia`、`encrypt_aes_ecb`、`aes_ecb_padded_size`、`_aes_key_field`、`build_upload_url`、`_pick`、`_upload_ciphertext`、`DEFAULT_CDN_BASE_URL`、`UPLOAD_MAX_RETRIES`、`ITEM_TYPE_VOICE/FILE`、`VOICE_ENCODE_TYPES`、`VOICE_SAMPLE_RATES`、`MESSAGE_TYPE_BOT` 均被 connector 调用并经语音发送链进入回复主链与主动线。
- **`binding_sync.py` 不可整文件删除**：`sync_login_binding` 是 D16 扫码绑定回填入站，属用户隔离与路由基座（AGENTS §3）；仅候选 #3–#5 所属批量规划链可在 owner 确认后单独裁剪。
- **`__init__.py` 不可删**：包出口契约，见 §5.1。

## ⑤ 必须保留（生产调用链证据）

1. **包出口三件套（`__init__.py:1,3`）**
   - `WeChatConnector`：`main.py:160` import → :173 实例化；`connector_registry.py:55` import → :84/:86 装配实例。
   - `get_connector`：`api/deps.py:67` import → :68 `get_connector()` 取当前通道。
   - `get_wechat_state`：`api/routers/chat_routes.py:348/:366/:386`、`api/routers/misc_routes.py:99/:525` 共 5 处读取通道状态。
   - 三件套是包对外契约；改名/删出口会直接打断控制台启动、API 依赖装配与状态查询路由。

2. **D16 扫码绑定回填入站：`sync_login_binding`（binding_sync.py:83–111）及其内部依赖链**
   - 调度证据：`wechat_connector.py:1408` import → :1409 调用；登录确认后以 `owner_user_id` + `scanner_wxid`（`ilink_user_id`）回填 `wechat_bindings`，并回读 `user_active_characters` 当前角色卡，保证"谁扫码谁聊"、角色随绑定落库。
   - 连带保留：`users_db_path`(:18)、`_connect`(:25)、`_connect_ro`(:30)、`_utc_stamp`(:37)、`_normalize_character_id`(:39)、`active_character_id`(:41)、`upsert_binding`(:51)、`BindingPlan.writable` 所依赖的 `ACTION_INSERT/ACTION_UPDATE`(:12–13)，以及 `ACTION_NOOP/ACTION_CONFLICT/ACTION_SKIP/ACTION_ERROR`(:14–17)、`DEFAULT_CHARACTER_ID`(:11)。
   - 约束：绑定同步是用户隔离与路由基座（AGENTS §3 多用户隔离、D16 裁决），除证明零调用外一律保留；本链已有生产调度点，不得删。

3. **media_upload 语音/文件 CDN 生产链**
   - 调用链：connector `_send_voice_message`(:642) → `media_upload.upload_bytes`(:653, `MEDIA_TYPE_VOICE`) → `build_message`(:669) + `voice_item`(:671)；`_send_audio_file_message`(:711) → `upload_bytes`(:717, `MEDIA_TYPE_FILE`) → `build_message`(:726) + `file_item`(:728)。
   - 上游触达：`send_voice_clip`(:1209) → `send_audio_file`(:1179)/`send_voice`(:1151)；入站回复链 `:2213 self.send_voice_clip(...)`；主动线 `send_voice_clip_to`(:741) ← `wechat_connector.py:1708` 与 `utils/proactive_voice_delivery.py:215–216`。
   - 连带保留：`UploadedMedia`(:55)、`encrypt_aes_ecb`(:39)、`aes_ecb_padded_size`(:37)、`_aes_key_field`(:46)、`build_upload_url`(:48)、`_pick`(:62)、`_upload_ciphertext`(:72)、`DEFAULT_CDN_BASE_URL`(:15)、`UPLOAD_MAX_RETRIES`(:16)、`ITEM_TYPE_VOICE/FILE`(:23–24)、`VOICE_ENCODE_TYPES`(:27)、`VOICE_SAMPLE_RATES`(:36)、`MESSAGE_TYPE_BOT`(:26)。

## ⑥ 行为契约草案（可直接翻译成 pytest）

1. **`sync_login_binding` 入参闸门**：`owner_user_id` 为空/≤0 或 `scanner_wxid` 为空串时返回 `ACTION_SKIP`，不写库；`users_db_path()` 解析失败（非 SQLite 部署）或 users.db 不存在时同样返回 `ACTION_SKIP` 并记 warning。
2. **绑定回填语义**：wxid 无既有行 → INSERT `wechat_bindings`（user_id / wxid / character_card_id / bound_at）返回 `ACTION_INSERT`；既有行 `user_id` 与 `character_card_id` 均未变 → `ACTION_NOOP`；任一变化 → UPDATE 返回 `ACTION_UPDATE`；角色卡 id 空/空白归一化为 `DEFAULT_CHARACTER_ID`（`"default"`）。
3. **DB 异常不炸登录链**：写库过程抛 `sqlite3.Error` 时记 warning 并返回 `ACTION_ERROR`，不向上抛；激活角色读取失败（表/列缺失）回落 `DEFAULT_CHARACTER_ID`，不阻断回填。
4. **`upload_bytes` 前置校验**：`data` 为空/空字节 → `ValueError("上传内容为空")`；`getuploadurl` 返回非 dict → `RuntimeError`；响应既无 `upload_full_url` 也无 `upload_param` → `RuntimeError`；`upload_param` 路径经 `build_upload_url` 拼 `cdn_base_url/upload?encrypted_query_param=…&filekey=…`，两参数均 URL quote。
5. **加密与重试**：AES-128-ECB + PKCS7(128)，key 必须 16 字节否则 `ValueError`；密文 POST 到 CDN，`4xx` 直接 `RuntimeError`（不重试），`5xx`/缺 `x-encrypted-param` 按 `UPLOAD_MAX_RETRIES`(2) 重试；用尽仍失败抛最后一个 `RuntimeError`；成功返回 `UploadedMedia{filekey, download_encrypted_query_param, aeskey_hex, file_size, file_size_ciphertext}`。
6. **item 构造**：`voice_item` 输出 `type=ITEM_TYPE_VOICE(3)`，`encode_type` 按 `VOICE_ENCODE_TYPES` 映射（未知格式回落 silk=6），采样率按 `VOICE_SAMPLE_RATES`（未知回落 24000），`playtime` 钳为非负整数；`file_item` 输出 `type=ITEM_TYPE_FILE(4)`，`file_name` 空回落 `"voice.mp3"`，`len` 为字符串形态的 `file_size`；两者 `media.aes_key` 均为 `_aes_key_field` 产出的 base64(ascii(aeskey_hex))。
7. **`build_message` 报文骨架**：输出 `message_type=MESSAGE_TYPE_BOT(2)`、`message_state=2`、`item_list=[item]`，携带 `to_user_id`、`client_id`（uuid4 hex 16）、`context_token`；`from_user_id` 固定空串。
8. **批量规划链（候选 #3–#5，若保留则契约如下）**：`plan_bindings` 先按 uid 归一并去重 wxid；同一 wxid 被第二个 uid 认领 → `ACTION_CONFLICT`；库内无既有行 → `ACTION_INSERT`；既有行同人同卡 → `ACTION_NOOP`；其余 → `ACTION_UPDATE`；`read_existing_bindings`/`read_active_characters` 只读连接（`mode=ro`），DB 异常按空 dict 处理；`apply_plan` 仅落地 `writable=True`（INSERT/UPDATE）计划，返回各 action 计数 dict。

## ⑦ 阻塞 / 风险

- **R1（同名混淆风险）**：`binding_sync.upsert_binding`（SQLite 行写，:51）≠ `user_scheduler.UserManager.upsert_binding`（进程内缓存写，:357）≠ `character_routes.py:636/:672/:712` 调用的该缓存方法；`active_character_id`(:41) ≠ `character_routes.py:154 get_active_character_id()`；`_connect_ro`(:30) ≠ `proactive/target_eligibility.py:131 _connect_ro`。引用统计、改名、写测试必须按模块路径区分，勿把后者命中记到本符号头上。
- **R2（图片/表情链双端未接线）**：connector 侧 `send_image`/`send_emoji`/`_send_image_message`/`_send_emoji_message` 零外部调用；media_upload 侧 `image_item` 零调用。若后续恢复出站图片，两侧都需重新接线；裁剪 media_upload 图片辅助不影响现有语音/文件链，但应与 connector 侧图片函数的处置结论一并收口，避免单侧残留死协议。
- **R3（规划链去留待 owner 裁决）**：`plan_bindings`/`read_existing_bindings`/`read_active_characters`/`apply_plan`/`BindingPlan` 代码事实为零引用，但形态是"批量回填/对账"预留链，与 D16 绑定基座同域；按 AGENTS §3 除证明零调用外一律保留，本卡仅登记候选，不自行删除。
- **R4（测试覆盖缺口）**：现役 `tests/rules` 对本三模块 0 引用；旧 `test_media_upload_cdn.py`（14 例）等已随 v1.77 归档至 tag `archive-tests-scripts-20261211`。任何裁剪落地前，需补契约测试或至少跑通 import 冒烟（`main.py` / `api.run_api` 可导入、`tests/rules` 仍 12 passed）。
- **R5（历史文档行号失效）**：`CODE_GRAPH.md:275`/`LOG.md:4568` 记 media_upload 为 287 行，与 HEAD 实测 222 行不符；`aoci.code.txt`、旧验证报告中的"零调用/在跑"结论以 HEAD `e128297` 代码实况为准。
- 阻塞项：无。
