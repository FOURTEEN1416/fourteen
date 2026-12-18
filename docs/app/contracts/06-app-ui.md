# 06 · App 信息架构与设计语言

> 技术：Expo (React Native) + TypeScript + Zustand + TanStack Query + expo-sqlite + expo-secure-store。
> 视觉：沿用 `docs/app/prototype-v2` 的 IM 语言（气泡、绿色主色、九宫格、底部 tab、宋体标题），但结构按 `2026-12-13-终极架构` §7 —— 原型是参考，不是规范。

## 1. 四个 Tab（没有第五个）

```text
登录
└─ 世界（首页）      世界此刻 / 生活线 / 关系网 / 回放 / 日报
   消息              单聊 · 群聊 · 通话（会话列表统一，底部 tab 角标）
   角色              角色库（卡片墙 + 列表）/ 资料 / 角色设置
   我                账号（与 Web 同）/ 外观主题 / 通知 / 数据与备份
```

- **没有**：文件传输助手、公众号、管理员入口、控制台、导演器面板、普通用户「无权限」提示。
- 角色级入口**只**从「角色」和「消息」进入，绝不放进「我」。
- 通话作为「消息」内的一级会话类型（`thread_id = call:<cid>`），不作为独立 tab。

## 2. 路由树（`app/src/navigation/routes.ts`）

```text
RootStack
├─ Login                未登录
├─ Consent              需要协议
└─ Main (Tabs)
   ├─ WorldStack        index → Chapter → RelationDetail → ReplayDetail
   ├─ MessagesStack     index → DirectChat(character_id) → GroupChat(room_id)
   │                    → Call(character_id, mode) → ChatInfo → CharacterProfile
   ├─ CastStack         index → CharacterProfile(character_id) → CharacterSettings
   │                    → CreateCharacter → CharacterCard
   └─ MeStack           index → Appearance → Notifications → Account → DataBackup
```

所有页面参数只传 **ID**，不传对象（缓存与刷新以 ID 为键）。

## 3. 设计 tokens（`app/src/theme/tokens.ts` 唯一来源）

### 3.1 色板（三套主题，对齐原型实测）

| token | daylight | ink（默认，夜间深色） | paper（纸感） |
|---|---|---|---|
| `bg` | `#EDEDED` | `#111111` | `#EFE7D6` |
| `surface` | `#FFFFFF` | `#1E1E1E` | `#FBF6EA` |
| `surfaceAlt` | `#F7F7F7` | `#242424` | `#F5EDDD` |
| `text` | `#191919` | `#EDEDED` | `#1B1A17` |
| `textDim` | `#8A8A8A` | `#8C8C8C` | `#8A7F6B` |
| `brand` | `#07C160` | `#E7B36A` | `#2C5A43` |
| `bubbleMe` | `#95EC69` | `#2D4A3D` | `#C9D9B8` |
| `bubbleThem` | `#FFFFFF` | `#1F2729` | `#FFFDF7` |
| `hair` | `rgba(0,0,0,.075)` | `rgba(255,255,255,.08)` | `rgba(90,70,40,.12)` |
| `danger` | `#FA5151` | `#FF6B6B` | `#9E4E5C` |

### 3.2 字阶

| token | size/lineHeight | 用途 |
|---|---|---|
| `display` | 28/36 衬线（Songti SC / Noto Serif SC） | 世界标题、日报头条 |
| `title` | 20/28 衬线 | 页面标题、章节名 |
| `body` | 16/24 | 正文、消息 |
| `chat` | 17/24 | 气泡内文（与原型 `--chat-font:17px` 一致） |
| `meta` | 13/18 | 时间、未读、次要说明 |
| `mono` | 12/16 | 事件因果卡、开发者信息 |

### 3.3 尺度

`radius: {sm:8, md:12, lg:18, pill:999}` · `space: 4/8/12/16/24/32` · `hairline: StyleSheet.hairlineWidth` · 消息气泡最大宽 `78%` · 列表行高 `64`（通讯录）/`72`（会话）。

### 3.4 动效

- 气泡入场 `translateY(6)→0 + opacity` 180ms `ease-out`；流式追加不重放入场。
- 打字态三点跳动 1.2s 循环；群聊 `consider` 时头像环亮起 300ms。
- 世界页因果卡切换 `crossFade 220ms`；不做得意的大转场。
- 全局 `reduceMotion` 尊重系统设置。

## 4. 页面职责（一个能力只有一个家）

| 页面 | 读 | 写 | 禁止 |
|---|---|---|---|
| 世界·此刻 | `GET /world/{cid}/now` | — | 不在这里改人格 |
| 世界·生活线 | `/life` | — | 不做任务清单语气 |
| 世界·关系网 | `/relations` | — | 不显示「导演」「权重」字样 |
| 世界·回放 | `/replay` | — | 不暴露内部 ID 给用户 |
| 消息列表 | `/bootstrap` 的 `conversations` | — | 不放「新的朋友」等假入口 |
| 单聊 | `/chat/{cid}/thread` + `/stream` | 发消息 | 不做文件传输助手 |
| 群聊 | `/groups/{room}/transcript` + `/messages` | 发消息、@ | 不显示导演面板 |
| 通话 | `/calls` + `/calls/{id}/turn/stream` | 开/流式轮/挂 | 不做 WebRTC 端到端视频流；视频通话主画面是角色立绘/场景 + 本机摄像头画中画 |
| 语音通话页 | 同上（App 本地 VAD 自动断句） | 静音/免提/打断/挂断/文字兜底 | 不做聊天气泡列表 + 输入框为主体的布局；不出现第三方 IM 品牌字样 |
| 视频通话页 | 同上（`mode=video`） | 静音/扬声器/翻转/切语音/挂断 | 不做静态灰底；无相机权限时优雅降级为本机小窗占位提示 |
| 角色库 | `/characters` | activate | 不做完整人格编辑 |
| 角色资料 | `/characters/{id}` | 备注 | 不直接改人格 |
| 角色设置 | `/characters/{id}` + `my-settings` | PUT persona/settings/voice | 不做角色切换列表 |
| 我 | `/me/settings` | 主题/通知 | 不放角色级入口、不放控制台 |
| 登录 | `POST /api/auth/login` | — | 不造第二套账号 |

### 4.1 通话页（1.6.0 体验重做）

- **语音通话**：全屏深色氛围背景；居中大尺寸角色立绘/头像 + 角色名 + 真实通话计时；状态文案三态（正在接通 / 正在听你说 / 她正在说话，以及接通前/重连/静音/免提）；底部圆形按钮组（免提 / 静音 / 红色挂断）；说话时头像外圈声波/光晕动效；对方转写字幕居中显示；文字输入默认收起为角落兜底入口。不得以聊天气泡列表 + 输入框为主体，不得出现第三方 IM 品牌字样。
- **视频通话**：全屏主画面为角色立绘/场景，说话时带呼吸/声波/光晕等活体动效（不是静态灰底）；右上角本机摄像头小窗（`expo-camera`，支持前后翻转，权限拒绝/无相机时显示占位与说明）；计时、翻转、静音、扬声器、切到语音、挂断；对方字幕叠加在底部。
- **交互**：接通后自动监听 → 本地 VAD（`expo-audio` metering）说完一句自动停 → 自动上传/ASR → 流式编排/分段 TTS → 边到边播 → 播完自动重新监听；支持点击打断、静音、免提、挂断；录音设最长上限与长时间无声重置，失败可自动恢复；段间停顿 150–300ms。

## 5. 视觉红线

1. 不用「AI 味」：无紫色渐变、无发光描边、无「智能助手」拟人吉祥物。
2. 时间戳用 `meta` 灰，未读用 `danger` 圆点；品牌色只用于主按钮、发送、选中态。
3. 中文排版：标题衬线、正文无衬线、数字与时长用 `mono`。
4. 群聊里每个角色有稳定头像位与底色（由 `character_id` 哈希到色板，不随机每帧变）。
5. 世界页的「因果卡」永远三段式：**刚刚 / 因此 / 接下来** —— 这是产品主张，不是装饰。

## 6. 离线与降级（UI 表现）

| 状态 | 表现 |
|---|---|
| 冷启动无网 | 进 READY，横幅「离线 · 数据 12 分钟前」，世界页显示缓存 |
| 发消息失败 | 气泡右侧红色感叹号，点重发（复用 `client_msg_id`） |
| LLM 超时 | 「她走神了一下」+ 重试按钮，不暴露 504 |
| 群聊全员沉默 | 显示「她们这会儿都没接话」+ 「推她们一下」（`/simulate`） |
| 推送关闭 | 设置页显示「通知未开启」，可跳系统设置，不假装已开 |

## 7. 并行开发的目录约定

```text
app/
├─ app.json / package.json / tsconfig.json / babel.config.js / metro.config.js
├─ index.ts
├─ src/
│  ├─ App.tsx                    # 根：Provider + 导航 + 登录门（主控）
│  ├─ navigation/                # 路由表与 tab（主控）
│  ├─ theme/tokens.ts            # 设计 tokens（主控冻结）
│  ├─ shared/contracts.ts        # DTO 类型镜像（主控冻结）
│  ├─ api/                       # client / appApi / sse / audio / queue（主控冻结）
│  ├─ store/                     # zustand slices（主控冻结骨架）
│  ├─ components/ui.tsx          # 共享 UI 原语（主控冻结）
│  └─ features/
│     ├─ auth/index.tsx          # 登录 / 协议（默认导出登录页，另导出 ConsentScreen）
│     ├─ world/index.tsx         # 世界四视图（此刻/生活线/关系网/回放）
│     ├─ messages/index.tsx      # 会话列表 + 单聊 + 群聊 + 通话（一个 IM 竖切片）
│     ├─ cast/index.tsx          # 角色库/资料/角色设置
│     └─ me/index.tsx            # 我 / 外观 / 通知 / 数据
```

每个 `features/<name>/index.tsx` **默认导出**一个组件，props 为 `{}`（内部自取路由参数），且必须先实现「空态 + 错误态 + 加载态」三态，再谈交互。主控预置同路径占位文件，任何模块缺失时 App 仍可启动。

**import 白名单（feature 只准用这些）**：`react` / `react-native` / `react-native-safe-area-context` / `@react-navigation/*` / `expo-*`（已装：`expo-audio`、`expo-camera` 1.6.0 起） / `../../theme/ThemeProvider` / `../../theme/tokens` / `../../shared/contracts` / `../../api/client` / `../../api/appApi` / `../../api/sse` / `../../api/audio` / `../../api/queryClient` / `../../store/appStore` / `../../components/ui`。除 1.6.0 明确的 `expo-camera` 外禁止新增 npm 依赖，禁止自己拼 URL。

