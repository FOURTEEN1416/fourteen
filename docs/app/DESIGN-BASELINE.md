# 《唯一的你》App 设计基线（已验收 · 不可回退）

> 本文是 App（`app/`，Expo React Native + TypeScript）**已验收、不可回退**的设计基线与改动纪律。
> 代码锚点：main HEAD **`1a2ff50`**（2026-12-22 App/BFF **1.9.1**：角色单聊工具化（取消独立 Agent 工作台）、桌宠透明立绘重做 + Android 系统桌面悬浮窗、Rust 混合架构调研、world 老库迁移与流式 `user_id` 修复；已 push `origin/main` 并部署生产，health/portal = `1.9.1`）。上一锚点 `90952fd`（桌宠拖拽修复）/ `b85d334`（world 迁移）/ `5bfc451`（1.9.1 初版）；上一生产/交付锚点 `9271780` + 1.9.0 收尾（App/BFF 1.9.0）。1.9.1 冻结基线（§1.0 消息列表页、单聊顶栏仅 ⋯、`ChatInfoScreen` 结构、无通话记录、全 App 浅色、逐条头像、推理过滤、MOSS 链）保持未动，不新增独立 Agent 页面/入口/任务中心；工具过程只呈现极轻中文状态与真实来源折叠。
> 1.9.1 commit 序列：`5bfc451`（1.9.1 初版：角色聊天多步工具循环/文件/桌宠/悬浮窗/对标）→ `77bfe2a`（工具调用提示修复 + agent 日志）→ `f3d4c60`（启动导航崩溃修复）→ `ee1f3f1`（文件能力提示）→ `b85d334`（world/store `turn_id` 迁移）→ `90952fd`（桌宠拖拽实时坐标）→ `1a2ff50`（流式后处理补传 `user_id`）。APK `release/唯一的你-1.9.1.apk`（versionCode 32，见 `docs/app/2026-12-22-1.9.1-角色聊天工具化与桌宠交付.md`）。
> commit 序列：`1f2aa8a`（1.8.0 全量）→ `ec64957`（内置角色音色 + alert/background 数据层）→ `c59c175`（单聊聊天信息页）→ `8db40d7`（消息列表页回退 + 设置页收藏入口）→ `72d2f0f`（文档）→ `994cdde`（基线同步）→ `b07170e`（应用锁回前台修复）→ `645b46d`（通话记录整体下线，已部署生产）→ `1a5d365`（下线后口径同步）→ `7d056b4`（2026-12-19 全面扫描 + P0 契约修复 + 清理留痕）→ `bc2d2f3`（1.8.1 默认最优收口，82 文件 +3725/−13141）→ `163778f`（health VERSION 1.8.1）。版本 `app/package.json` / `api/app_v1/__init__.py` = `1.8.1`；APK `release/唯一的你-1.8.1.apk`（versionCode 29，见 `docs/app/2026-12-20-1.8.1-默认最优收口.md`；1.8.0 APK 保留未覆盖）。冻结项（§1.0 消息列表页、单聊顶栏仅 ⋯、`ChatInfoScreen` 结构、无通话记录、全 App 浅色、逐条头像、推理过滤、MOSS 链）未动；1.8.1 只在 `GroupInfoScreen` 增「刷新成员 / 导出聊天记录」两行。
> 配套纪律文件：`docs/app/CHANGE-DISCIPLINE.md`（变更流程、回归页清单、报告单格式）。
>
> 证据口径：下文每条 `file:line` 均已逐行读代码核对；区分「已读代码确认」与「待验证」。注释 / docstring / 文件名 / grep 命中不作为结论依据。

---

## 0. 定位口径（用户原话语义，不得改写）

1. **体验还原微信**：交互层级、手感、信息架构按微信 IM 还原；四格底部导航（消息 / 通讯录 / 发现 / 我）、会话列表、双侧气泡、输入栏、发现分组、朋友圈结构等沿用其操作感。
2. **视觉保持纸感浅色设计**：PaperBackdrop 纸纹底、墨色文字、暖色点缀（陶土 / 苔绿 / 青石墨），细发丝线、衬线标题（`serifFamily`）。**禁止深色页、禁止微信绿白皮肤**；色值唯一来源是 `app/src/theme/tokens.ts`，组件不得硬编码色值。
3. **功能是增强版 Web**：换皮不得删功能——原型 / 参考项目的结构与能力在 App 侧只增不减，不能因为视觉换皮把既有入口、能力、媒体类型、设置项拿掉。
4. **未经用户指出不得改动已满意部分**；改动过程中发现「改一处坏一处」视为**阻塞级事故**：立即停止扩散，回退到改动前状态，按事故流程登记。

### 0.1 真值裁决

- 代码实况（`app/src/` 实际路由 / 组件 / 数据流）> 现行文档 > `docs/history/`。
- 契约 `docs/app/contracts/06-app-ui.md` §3.1 旧色板表（绿主色 / 夜间深色）已被 1.7.0 纸感浅色主题取代，**不得作为配色依据**；现行视觉真源 = `theme/tokens.ts`。

---

## 1. 基线条目（逐条 file:line 证据）

### 1.0 事故驱动冻结：消息列表页（`app/src/features/messages/index.tsx`）

**已读代码确认。** 本文件自本轮起是**冻结文件**。用户认可的形态（与 1.7.0 基线逐字节一致，`8db40d7` 用 `git checkout 7eef837` 还原，与该基线 0 行差异）：

- **顶栏**：左空占位 + 居中标题「消息」+ 右「+」（两项菜单：发起群聊 / 添加朋友）。
  - `index.tsx:257-275` 顶栏容器；`:259` 左侧空占位 `headerSide`；`:260` 居中标题「消息」（衬线、字距 2）；`:261-270` 右侧「+」按钮（`accessibilityLabel="更多操作"` `:265`，`add` 图标 `:269`）。
- **搜索框**：顶栏下方一个本地搜索框，`:286-307`（占位文案「搜索」`:302`）；仅本地过滤会话标题 / 副标题。
- **会话列表**：搜索框之下直接是会话列表（`ScrollView` `:374-408`，行 `:388-399`），行结构为叠头像 / 头像 + 标题 + 时间 + 副标题 + 未读角标。
- **明确不存在（不得加回）**：顶栏左侧 / 右侧的搜索图标；「通话记录 / 收藏」胶囊行或入口行。**通话记录同理**：全 App 无通话历史 / 重拨入口（详见 §1-k，用户裁决明确不做）。
- **冻结纪律**：除用户明确点名该页外，任何需求一律不得改此文件；提交前须与上述形态逐项比对（顶栏 / 搜索框 / 列表行 / 「+」菜单）。违反冻结条款按阻塞级事故处理。

### a. 1.6.0 通话 / 视频通话 + MOSS 主链 + Agnes 降级

**已读代码确认。**

- App 通话屏：
  - `app/src/features/messages/CallScreen.tsx:1-7`——语音通话全屏页（纸间浅色、大头像 / 暖色光晕、真实计时、状态文案；自动循环由 `useCallLoop` 驱动）。
  - `app/src/features/messages/VideoCallScreen.tsx:1-7`——视频通话全屏页（角色立绘 + 氛围背景、本机摄像头小窗 / 翻转 / 权限降级；复用 `useCallLoop`）。
  - `app/src/features/messages/useCallLoop.ts:1-10`——本地 VAD → 录音上传 → SSE turn 流 → 段序播放 → 回到监听的无人值守多轮循环；异常可恢复，挂断 / 卸载清理流、录音器、播放器与定时器。
  - 路由注册：`app/src/navigation/routes.tsx:29-30`（import `CallScreen` / `VideoCallScreen`）、`:687-688`（`Call` / `VideoCall` 栈页）。
- 服务端通话链（MOSS Live 主链，失败回落现行链）：
  - `api/app_v1/routes_calls.py:46-47`——import `moss_bridge` / `MossError`。
  - `api/app_v1/routes_calls.py:257-282`——`moss_bridge.live_primary_enabled()` 开时走 `run_live_turn`；`MossError` / 缺 key / 空结果回落 `None`，`provider="fallback"`。
  - `api/app_v1/routes_calls.py:323,484-487`——回落现行 ASR → LLM 流式 → 短句分段 TTS 链。
  - `api/app_v1/routes_calls.py:387-487`——SSE turn 流：`transcript` → `segment` × N → `done`，按句切分逐段合成即时下发。
- 视觉理解 MOSS 主链 + Agnes 降级：
  - `api/app_v1/routes_chat.py:418-437`——`moss_bridge.describe_image` 成功则用 MOSS-VL 描述进编排；失败回退把图片附件直传现行 Agnes 视觉链。
  - `multimodal/moss_bridge.py:7-8`（`MOSS_VISION_PRIMARY` / `MOSS_LIVE_PRIMARY` 开关判定）、`:134-135`（图片理解返回 `None` 即降级信号）。
  - LLM 供应商降级链：`llm_provider/multi_provider_gateway.py:47`——`DEFAULT_FALLBACK_CHAIN = ["agnes", "zhipu", "xunfei", "baidu"]`。

### b. 1.7.0 全 App 浅色纸感、无深色页（主题层）

**已读代码确认。**

- `app/src/theme/tokens.ts:1-2`——全 App 唯一色值 / 尺寸来源；头注明确「全 App 不提供深色主题」。
- `tokens.ts:15`——`ThemeName = 'daylight' | 'paper'`，主题联合类型内无 dark。
- `tokens.ts:63-106`——`daylight` 浅纸面（纸 `#F4EFE4` / 纸面 `#FFFDF9` / 墨 `#2D2B27` / 青石墨 `#46606F` / 陶土 `#8A4F39`）。
- `tokens.ts:107-148`——`paper` 暖米浅变体，仍为浅色。
- `tokens.ts:194-201`——纸感层：纸纹透明度、硫酸纸衬、墨笔短条；去硬边界不等于删纸感层（硫酸纸衬 / 纸纹 / 墨笔条保留，以毛边 / 羽化呈现）。
- `tokens.ts:251-259`——`rowH` 行高刻度；`:276`——`touch.min = 44` 触控最小尺寸；`:290-294`——`serifFamily` 衬线标题字体栈。
- `app/src/theme/ThemeProvider.tsx:16-21`——默认主题 `daylight`；`:23-37`——主题上下文注入。
- `app/src/navigation/routes.tsx:577-589`——导航主题 `dark: false`，背景 / 卡片 / 文字 / 边线全部取主题 token。
- `app/app.json:7`——`"userInterfaceStyle": "light"`。
- **已知例外（媒体播放器层，非页面主题）**：朋友圈视频回放弹层 `app/src/features/moments/MomentItem.tsx:499` 用深色底 `#1B1A16`；该层是视频播放器遮罩，不构成深色页面。改动播放器层时不得把深色带进普通页面。

### c. 每条消息都有头像（消息气泡组件）

**已读代码确认。**

- `app/src/features/messages/MessageBubble.tsx:10-11`——头像口径：左侧 assistant 与右侧 user 的**每一条消息、每一段气泡**都渲染头像，不再按分组 / 连续消息隐藏；`showAvatar` 仅为兼容调用方保留，不参与显隐判定。
- 她侧头像渲染点：表情包 `:199-202`、图片 `:241-244`、语音 `:293-296`、视频 `:365-368`、文本 `:432-435`。
- 我侧头像渲染点：表情包 `:222-225`、图片 `:274-277`、语音 `:346-349`、视频 `:399-402`、文本 `:549-553`。

### d. 推理泄漏过滤（reasoning / think 过滤处）

**已读代码确认。**

- 后端过滤模块：`utils/reply_sanitizer.py:27-36`——`<think>` 开 / 闭标签正则（大小写不敏感、允许属性 / 空白，含分片边界宽松形态与未闭合兜底）；`:143-145`——`clean_reasoning` 一次性最终清洗（剥思考块 / 未闭合 think / 残留标签，折叠空行）。
- 后端调用点：
  - `api/app_v1/routes_chat.py:546,803,1067,1257`（出包前 / 落库前 / 历史还原清洗）。
  - `api/app_v1/routes_calls.py:285,348,433,579`（通话链回复清洗）。
  - `llm_provider/openai_compatible_provider.py:266,332,426,562`；`llm_provider/llm_gateway.py:161,200,348`（供应商层兜底清洗）。
- App 兜底：`app/src/features/messages/model.ts:85-97`——剥除模型思考标签块（含跨段未闭合与残留标签）。
- 回归测试：`tests/app_v1/test_reasoning_guard.py:47,70,86,90,94`（think 块剥离 / 英文正文保留 / 空输入 / 无标签正文不误伤）。

### e. 引路人造人对话页（引路人 / navigator）

**已读代码确认。**

- `app/src/features/character/index.tsx:1-14`——`/character/new` 入口；1.7.0 起为「引路人对话式造人」，页面编排交给 `InterviewChat`。
- `app/src/features/character/InterviewChat.tsx:1-9`——对话只负责采集（真实调 `POST /characters/interview`，draft 服务端合并）；`ready=true` 后走 `previewCharacter` → 可编辑设定卡 → `createCharacter` 落库；不做纯对话直接落库。
- `app/src/features/character/interviewModel.ts:9-14`——`GUIDE_WELCOME` / `GUIDE_WELCOME_HINT` / `RELATION_CHIPS`（引路人文案与关系 chips）。
- 路由：`app/src/navigation/routes.tsx:690`（`CharacterNew` 栈页）；深链 `:511`（`character/new`）。

### f. 设置页入口（模型 / 语音 / 关于 / 收藏分组等实际入口）

**已读代码确认。** 入口全部为真实跳转，非假开关。

- **模型与语音分区**（`app/src/features/settings/index.tsx`）：
  - `:266-271`——「模型设置」→ `/settings/ai`（供应商、模型与自有密钥），跳转 `:270`。
  - `:273-278`——「语音供应商」→ `/settings/voice-ai`（引擎、接口地址与音色），跳转 `:277`。
- **支持与关于分区**：
  - `:297-302`——「关于」→ `/settings/about`（版本、服务状态），跳转 `:301`。
- **收藏分组**（`8db40d7` 从消息列表页迁入；通话记录随用户裁决整体下线删除，见 §1-k；其余设置分区与布局未动）：
  - 分区标题「收藏」`:168`；`:170-175`——「收藏的消息」→ `/favorites`（副标题「你收藏过的消息，都在这里」`:173`，跳转 `:174`）。
- **账号与安全分区**：`index.tsx:212-217` 账号总览、`:219-224` 修改密码、`:226-231` 协议与同意、`:233-238` 数据导出、`:240-245` 已登录设备。

### g. 消息列表页结构 + 「+」两项菜单（冻结，见 §1.0）

**已读代码确认。**

- 页面结构冻结形态见 §1.0：顶栏（左空占位 + 居中「消息」+ 右「+」）→ 一个本地搜索框 → 会话列表；**无顶栏搜索图标、无通话记录 / 收藏入口行**。
- 「+」两项菜单：`index.tsx:277-284` `PlusMenu` 挂载；`plusMenuConfig.ts:27-46`——`buildPlusMenuItems` 按 FeatureFlags 组装「发起群聊」（`/group/new`）/「添加朋友」（`/character/new`），`group` / `create_character` 关则隐藏对应项。
- 历史沿革：1.8.0 误加的顶栏全局搜索图标（原 `/search` 入口）与页内「通话记录 / 收藏」行已在 `8db40d7` 回退移除；全局搜索路由 `/search` 仍在 `routes.tsx:686` 注册；收藏入口留在设置页收藏分组（见 §1-f），**通话记录随用户裁决整体下线删除**（见 §1-k，不得加回）。

### h. 全 App 用户可见文案无「微信」二字

**已读代码确认。**

- 检索命令（PowerShell，仓库根目录）：
  - 全量命中：`Select-String -Path app/src/**/*.ts,app/src/**/*.tsx -Pattern '微信'`
  - 字符串字面量：`Select-String -Path app/src/**/*.ts,app/src/**/*.tsx -Pattern '["'']微信'`
- 结论：
  - 字符串字面量 **0 命中**；全量命中均为 `//` 行注释或 `*` 块注释（描述「微信式结构」「微信绿」等设计来源），不渲染进界面。
  - 后端 `api/app_v1` 命中同为注释 / docstring，不下发给 App；`app.json` 与原生工程无「微信」字样或图标。
- 历史验收记录：`docs/app/2026-12-18-清除App内微信字样.md`（1.4.7 实机 uiautomator 逐页核对，`has微信=False`）。

### i. 1.8.0 已验收功能清单

**已读代码确认（路由注册 + 组件文件头 + 单测）。** 下表按能力分组，证据指向实现文件；路由注册集中在 `app/src/navigation/routes.tsx`。

| 能力 | 实现文件 / 证据 |
|---|---|
| 线程内搜索 | `features/messages/ThreadSearchBar.tsx:1-3`；`ChatShell.tsx:1201` 挂载线程搜索条 |
| 转发（单条 / 批量） | `features/messages/ForwardSheet.tsx:1-3`；批量 `batchMessages` 走 `ChatShell`（`:954,976,993`） |
| 多选 | `features/messages/SelectionBar.tsx:1-3`（已选数量 + 转发 / 删除 / 收藏 / 退出多选） |
| 收藏 | `features/messages/FavoritesScreen.tsx:1-3`；`favoriteMessage` 调用点 `ChatShell.tsx:929`；入口在设置页收藏分组 `settings/index.tsx:170-175`（`/favorites`） |
| 导出 / 清空聊天记录 | 动作收口于 `features/messages/chatThreadActions.ts`（`exportThreadAndShare` `:26-31`、`clearThreadMessagesOnly` `:34-36`）；群聊入口仍在 `ChatShell.tsx:1311-1322` ActionSheet |
| 全局搜索 | `features/messages/GlobalSearchScreen.tsx:1-3`；路由 `routes.tsx:704`（消息列表页入口随 `8db40d7` 回退移除，路由保留） |
| 通话记录 / 详情 | **明确不做（用户裁决 2026-12-18，见 §1-k）**：`CallHistoryScreen` / `CallDetailScreen`、`calls` 路由与深链、`GET/DELETE /calls*` 与 redial、`app_v18_call_log` 表均已物理删除；不得加回消息列表页 / 设置页 / 任何入口。 |
| 设置 11 屏 | 账号 / 改密 / 协议 / 导出 / 设备 / AI / 语音 / 诊断 / 反馈 / 关于 / 通知：import `routes.tsx:57-67`，注册 `:709-718`、`:708` |
| 人设与音色 | `features/cast/PersonaFields.tsx:1-5`（性格 / 锚点 / 示例对话 / 系统提示词）、`VoicePicker.tsx:1-5`（目录 / 试听 / 绑定解绑）、`ProfileScreen.tsx:1-5`（基础 / 人设 / 语气分区） |
| 角色资产 | `features/cast/AssetsScreen.tsx:1-6`（角色卡导出 / 预设模板 / 语音克隆入口 / 训练状态与数据集） |
| 剧情线 / 世界书 | `features/world/StorylineEditorScreen.tsx:1-4`（章节 → 节点 → 走向分支 + 检测）、`WorldBibleScreen.tsx:1-4`（设定条目 CRUD）；路由 `routes.tsx:719-720` |
| 洞察 / 成就 / 日记 | `features/me/InsightsScreen.tsx:1-5`（情绪趋势 + 心理快照）、`AchievementsScreen.tsx:1-4`（成就墙）、`DiaryScreen.tsx:1-4`（分页日记）；路由 `routes.tsx:700-702` |
| 朋友圈多模态 | `features/moments/MomentItem.tsx:175-179,236-261`（配图 + 视频回放弹层）；`moments/index.tsx` 封面 / 赞评块 / 发表页 |
| 群管理 | `features/messages/GroupInfoScreen.tsx:1-7`（改名 / 成员列表 / 退群）；`GroupChat.tsx:14,47` 覆盖层挂载；`CreateGroup.tsx` 建群 |
| @ 成员 | `features/messages/AtPicker.tsx:1-5`（按名搜索群成员，点选插入 `@名字 `） |
| 生物识别锁 | `lib/appLock.ts:13,89-114`（`expo-local-authentication` 探测 / 生物识别认证，失败回退 6 位 PIN）；`App.tsx:23-27,139-140,170`（`LockGate` 接线） |
| 触觉反馈 | `lib/haptics.ts:1-10`（light / success / warn 三档，不可用静默回退）；`Composer.tsx:30`、`share/ShareSheet.tsx:21` 调用 |
| 离线队列 | `lib/offlineQueue.ts:21-33,281-314,420-451`（入队 / FIFO 重发 / 失败标记 / 缓存读写）；单测 `app/__tests__/mobileEnhance.test.ts`（入队顺序 / 成功出队 / 失败标记） |
| 跨端草稿 | `Composer.tsx:128,215-216,224-225`（读远端草稿、变更 debounce 上行、清空上行）；`lib/syncPrefs.ts:303`（`queueThreadSync`）；`lib/useServerDraft.ts:31-64` |

### j. 单聊顶栏收口 + 消息列表页结构（不可回退）

**已读代码确认。**

- **单聊对话页顶栏** = 返回 + 标题 / 副标题 + 唯一「⋯」（`accessibilityLabel="聊天信息"`），点开进聊天信息页；**不再有通话图标与搜索图标**。
  - `app/src/features/messages/ChatHeader.tsx:17-29`——右侧动作全部为可选 prop：`onInfo` `:22`、`onSearch` `:24`、`onMore` `:26`、`showCall` `:27`、`onOpenCall` `:28`；谁传谁渲染。
  - 渲染点：`onSearch` `:85-95`、`onInfo` `:96-106`（标签「聊天信息」`:101`）、`onMore` `:107-117`、通话 `:118-128`。
  - `app/src/features/messages/ChatShell.tsx:1140-1147`——顶栏动作按会话类型分档：`kind === 'direct'` 只传 `{ onInfo: onOpenInfo }`；群聊传 `{ onSearch, onMore }`。
  - 路由透传：`app/src/navigation/routes.tsx:275`（`onOpenInfo → navigate('ChatInfo', { cid })`）。
- **群聊顶栏保持原状**：仍传 `onSearch` + `onMore`（沿用原有搜索 / 更多，本轮未改）；群信息走 `GroupChat.tsx:14,47` 覆盖层。
- **消息列表页结构**：冻结形态见 §1.0（顶栏左空占位 + 居中「消息」+ 右「+」；下方一个搜索框；再下直接是会话列表）；`index.tsx:260` 标题、`:286-307` 搜索框、`:261-270` 「+」按钮。该页为冻结文件，不得改动。

### k. 通话记录 / 通话历史 / 重拨 = 明确不做（用户裁决 2026-12-18）

**已读代码确认（已随 `645b46d` 提交并部署生产）。**

- 裁决：通话记录（历史列表、详情、重拨）**整体不做，不是搬家**。任何窗口**不得**把它加回消息列表页、设置页或任何入口。
- 已物理删除：
  - App：`app/src/features/messages/CallHistoryScreen.tsx`、`app/src/features/messages/CallDetailScreen.tsx`；`routes.tsx` 的 import / `Calls`·`CallDetail` 路由类型 / `CallDetailRoute` / 两处 `Stack.Screen` / linking `calls`·`calls/:callId`；`appNavigate.ts` 的 `calls` 与 `calls/:id` 深链解析；`chatManageApi.ts` 的 `CallKind/CallDirection/CallResult/CallRecord/CallListResult` 类型、`listCalls/getCall/deleteCall/redialCall`、`formatCallDuration/formatCallTime`。
  - 后端：`api/app_v1/store_v18_calls.py`（`app_v18_call_log` 表）、`tests/app_v1/test_app_call_log_v18.py`；`routes_calls.py` 删除 `GET /calls`、`GET /calls/{id}`、`DELETE /calls/{id}`、`POST /calls/{id}/redial` 及 `_log_item`、`store_v18_calls` import、`_ACTIVE_CALLS` 进程内映射；`start_call` 不再写记录、`end_call` 只剩 `store.end_call` + `{"ended": …}`。
- **保留的通话主链**：`CallScreen` / `VideoCallScreen` / `useCallLoop`；后端 `POST /calls`、`POST /calls/{call_id}/turn`、`POST /calls/{call_id}/turn/stream`、`POST /calls/{call_id}/end` 四条原样可用（运行时路由清单实测只剩这 4 条 `/calls*`）。

---

## 2. 1.8.0 新增：单聊聊天信息页（已交付）

> **状态：已交付，属不可回退基线的一部分。** 锚点 commit `c59c175`（已 push）。页内所有开关 / 入口均接真实链路，无假开关；群聊同名页复用同一组件（群名编辑 / 成员网格 / 退群）。

### 2.1 入口与路由

- 入口：单聊顶栏唯一「⋯」→ 全屏栈页 `ChatInfo`（见 §1-j）。
- 路由注册：`app/src/navigation/routes.tsx:684`（`Stack.Screen name="ChatInfo"`）；深链 `:567`（`chat/:cid/info`）；参数类型 `:95`。
- 路由装配：`routes.tsx:289-318` `ChatInfoRoute`——`kind="direct"`、`targetId=cid`，并接线真实跳转：
  - 角色资料 `:305` → `CastProfile`；语音通话 `:306` → `Call`；视频通话 `:307` → `VideoCall`；
  - 记忆 `:308` → `MemoryBank`；知识库 `:309` → `KnowledgeBase`；剧情线 `:310` → `WorldStoryline`；
  - 投诉 `:311-316` → `SettingsFeedback`（`kind='complaint'`，内容预填角色上下文）。

### 2.2 页内分区与真实链路（`app/src/features/messages/ChatInfoScreen.tsx`）

- **角色卡 + 语音 / 视频通话**：`:278-324`——角色卡 `:280-296`（点进资料）；语音通话 `:299-310`、视频通话 `:311-322`。
- **聊天记录**：`:396-429`——
  - 查找聊天记录 `:399-405` → `openSearch` `:175-178`（写一次性意图 `search` 后返回聊天页，由聊天页打开线程内搜索）；
  - 导出聊天记录（单聊）`:409-416` → `doExport` `:180-193`；
  - 清空聊天记录 `:420-428` → `askClear` `:195-221`（二次确认 Alert；清空只删这段消息，不动记忆事实 / 情景；成功后写意图 `reload` 重拉历史）。
- **消息设置**：`:431-457`——免打扰 `:434-440`、置顶聊天 `:442-448`、提醒 `:450-456`；开关先落本地 `setPref` 回显，再 `queueThreadSync` 上行 `/sync/threads`（`patchPref` `:153-173`，字段 `pinned` / `muted` / `alert` / `background`）。
- **聊天背景**：`:459-504`——4 套浅色纸感预设（`CHAT_BACKGROUNDS`，来自 `lib/chatBackground`），点选写 `background` 偏好并跨端同步；聊天页底衬叠对应 wash 膜。
- **她的设定与内容**：`:506-559`——角色资料与设置 `:512-523`、她的记忆 `:524-535`、她的知识库 `:536-547`、她的剧情线 `:548-556`，全部为 §2.1 已登记的真实路由。
- **投诉**：`:561-571` → `onComplain`，跳反馈页预填「投诉」+ 角色上下文。
- **群聊退群**：`:573-583`——`askLeave` `:239-260`（二次确认后 `leaveGroup`，收尾回消息列表）。

### 2.3 通知偏好真实生效

- `app/src/lib/notifications.ts:76` `configureHandler()`——前台通知真实消费线程偏好：`:83` 免打扰 `muted`、`:84` 提醒 `alert`；`:86` `shouldShowBanner = !muted && alertOn`、`:88` `shouldPlaySound = !muted`（免打扰不响不弹；提醒关不弹 banner，列表与角标照旧）。
- 偏好读 `threadPrefs` 进程内镜像（`getPrefSync` `:14`）；未加载时按默认（提醒开）处理。

### 2.4 动作收口、一次性意图与背景膜

- 动作收口：`app/src/features/messages/chatThreadActions.ts`——`exportThreadAndShare` `:26-31`（导出正文 → 缓存文件 → 系统分享）；`clearThreadMessagesOnly` `:34-36`（只调清空接口，返回删除条数）。
- 一次性意图总线：`app/src/features/messages/chatInfoBus.ts`——`requestThreadIntent` `:15-18`（信息页写下意图）；`consumeThreadIntents` `:21-26`（聊天页 focus 时取出并清空，不会返回后重复触发）。
- 聊天页消费：`ChatShell.tsx:284-297`——`useFocusEffect` 重读背景偏好（`:287-289`）、消费意图（`:290-292`：`reload` 重拉历史、`search` 打开线程内搜索）。
- 背景膜：`ChatShell.tsx:174,1186-1187`——`bgWash` 状态叠 `StyleSheet.absoluteFill` 膜，`pointerEvents="none"` 不挡操作。

### 2.5 门禁与本轮未改范围

- 门禁（按 `c59c175` 提交记录；测试文件已读代码确认）：`npx tsc --noEmit` 0 错；`npx jest --ci` 21 suites / 200 tests 全绿；新增 `app/__tests__/chatInfo.test.ts`（背景预设解析 / 意图一次性消费 / 偏好默认值与同步镜像）。
- **`c59c175` 交付时未改范围**：`GroupChat.tsx`、`GroupInfoScreen.tsx`（git diff 确认无改动）；消息列表页 `messages/index.tsx` 在 `8db40d7` 物理回退到用户认可基线并冻结（见 §1.0）。

---

## 3. 改动纪律（摘要）

完整流程见 `docs/app/CHANGE-DISCIPLINE.md`。要点：

1. **变更前先对照本基线**：逐条核对需求落在哪条基线内，凡触碰 §1 / §2 条目必须先判「基线保持 / 基线变更」。
2. **逐项映射需求**：每条需求 → 涉及文件 → 所属 ownership → 回归页；不允许夹带未映射的改动。
3. **只改 ownership 文件**；禁止无关重构、禁止顺手改名 / 抽抽象 / 整理格式。
4. **禁止改主题色、已有布局、已有文案**（除非需求明确要求）；色值只走 `tokens.ts`。
5. **提交前逐页回归**（回归页清单见纪律文件）；报告单列「基线保持 / 变更文件 / 回归结果」三栏。
6. 发现「改一处坏一处」立即停止扩散、回退改动前状态，按阻塞级事故处理。

---

## 4. 1.9.0 增量（不碰 §1 / §2 冻结项）

**已读代码确认（最终 APK 实机核对）；冻结项逐条保持。**

- **设置「运行状态」页（原诊断日志，用户反馈重做）**：入口 `app/src/features/settings/index.tsx:288-289`「运行状态 / 服务状态与异常提示」；`DiagnosticsScreen.tsx:204` AppBar「运行状态 / 看看她是否正常在线」。默认界面只展示用户语言：顶部总览（当前状态、服务连接 `version.health.db && version.health.llm`、最近检查时间）、最近提醒聚合卡（次数+最近时间+类别 pill+人话说明+建议）、空态「一切正常，最近没有需要你处理的问题」、action 级「重试」+所有提醒「复制信息反馈」。原始日志仅在底部默认收起「开发者详情」（`DiagnosticsScreen.tsx:316-365`）中，展开后「复制诊断信息」、等宽小字可换行可滚动无裁切。纯函数 `app/src/features/settings/diagnosticsModel.ts`（`isNoiseLog:80`、`isCandidateLog:87`、`friendlyLogTime:97`、`categoryOf:135`、`buildDeveloperText:214`、`analyzeDiagnostics:248`）；单测 `app/__tests__/diagnosticsModel.test.ts` 7 例。默认界面不得出现 URL / session / msg_id / tool 名 / redis TTL / 原始堆栈。
- **群聊引用回复条**：`app/src/features/messages/MessageBubble.tsx:506` 在 `bubbleCol` 首气泡前 `i === 0 ? renderQuote() : null`；引用条满宽显示引用人+引用内容；仅 multi + !mine + showName 保留 `headCol` 名字。冻结的 `messages/index.tsx` 未动。
- **世界页伪 3D 立绘卡**：`app/src/features/world/Pseudo3DCharacterCard.tsx` + `pseudo3dLogic.ts`（四层视差 rotateX/Y≤10° + 呼吸 + 按压 + 轻触觉；reduce-motion 静态；无新依赖/新图）；`world/NowView.tsx` hero 使用该卡。单测 `app/__tests__/worldPseudo3d.test.ts` 10 例。
- **App 内桌宠**：`app/src/features/pet/{petLogic.ts,petPrefs.ts,petStore.ts,PetOverlay.tsx,PetPanel.tsx}`；`App.tsx:34,110` 在 LockGate 内 `(status==='ready'||status==='offline') ? <PetOverlay/> : null`；`world/index.tsx:152,160` 入口「桌面宠物」。默认关闭；悬浮、拖动、轻点状态/气泡、收起/关闭；`PetOverlay.tsx:71-113,160` 默认右下安全区、`minTop = insets.top + 52`、首帧 0 尺寸不落盘、旧顶栏位置迁右下、预览态不写全局；跨应用系统悬浮窗未实现（底部说明已标明）。单测 `app/__tests__/petLogic.test.ts` 12 例。
- **世界状态 / 记忆隔离（1.9.0 新增且不可回退）**：`orchestrator/world_context.py:21 world_state_block()` 注入单聊 `# 她此刻的状态`（`optimized_orchestrator.py:1442,1445`）；`world/service.py:109-114` 回写去重 + `optimized_orchestrator.py:1690-1715` 后台回写；`world/service.py:175` / `proactive/scheduler.py:566-577,959` 60min 结算；`shisi/memory/legacy/structured_memory.py:107,312,352` `user_facts.character_id` 过滤（空角色兼容可见）。测试 `tests/app_v1/test_wave2_world_memory_agent.py` 16 passed。
- **性能优化不可回退**：`api/app_v1/_db.py` 线程本地连接池、12 store + world/store 复用、`deps.py` 角色卡缓存+可见列表 10s TTL、`routes_search_v18.py` 四路并行、`world/projection.py` 2s TTL + 写后 invalidate、`structured_memory.py` 索引 `idx_chat_char_session(character_id,session_id,id)`。真实口径：连接层 60.8x；端点级最高 20.71x，未达 50x（不得在文档/汇报中虚报）。
- **实机截图**：外部工作区 `v190/shots/` 的 `v190_status_final_default2.png`、`v190_status_final_copied.png`、`v190_status_final_dev.png`、`v190_settings_bottom2.png`、`v190_group_quote_fixed.png`、`v190_multiselect_on.png`、`v190_achievements_after.png`、`v190_about_after.png`、`v190_world_final_top.png`、`v190_pet_panel_final_off/on.png`、`v190_pet_fixed_main.png`。
- **交付报告**：`docs/app/2026-12-21-1.9.0-视觉性能Agent世界增强交付.md`。
