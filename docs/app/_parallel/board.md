# 并行开发看板（v17 · 100+ 原子单元）

> 主控独占维护。状态：`todo` / `run` / `ok` / `fail` / `merge`（由主控集成）
> 契约：`docs/app/2026-12-14-并行契约冻结.md`；蓝图：`docs/app/2026-12-14-第一性原理蓝图.md`

## 批次 1 · 拆解组（run）

| ID | 单元 | 文件 | 状态 |
|---|---|---|---|
| T1 | 包体/加固/签名/ABI | teardown/aiyu-2.10.5/01-package.md | run |
| T2 | 组件/权限/服务拓扑 | teardown/aiyu-2.10.5/02-components.md | run |
| T3 | 模块系统 manifest | teardown/aiyu-2.10.5/03-modules.md | run |
| T4 | 指令 DSL / 原生桥 | teardown/aiyu-2.10.5/04-dsl.md | run |
| T5 | 离线 ASR / 形象渲染 | teardown/aiyu-2.10.5/05-voice-visual.md | run |

## 待派队列（按优先级）

### 拆解组余量
| T6 | 交互与 IA | teardown/aiyu-2.10.5/06-ia-ux.md | todo |
| T7 | 商业化与增长 | teardown/aiyu-2.10.5/07-business.md | todo |
| T8 | 差距矩阵（核心） | teardown/aiyu-2.10.5/08-gap-matrix.md | todo |
| T9 | 汇总主文档 | teardown/2026-12-14-爱语2.10.5对标拆解.md | todo |

### 后端 I（api/app_v1 + tests）
| B1 | bootstrap 去内部话术（I1） | routes_identity.py / test_bootstrap_copy.py | todo |
| B2 | presence 人话投影（I2） | routes_presence.py（新）/ test_presence.py | todo |
| B3 | relationship（I3） | routes_relationship.py（新）/ test_relationship.py | todo |
| B4 | memories（I4） | routes_memories.py（新）/ test_memories.py | todo |
| B5 | moments（I5） | routes_moments.py（新）/ test_moments.py | todo |
| B6 | 群种子角色 阿岚/小满（I6） | config/characters/*.json / routes_characters.py | todo |
| B7 | 世界日报/回放人话（I7） | routes_world.py / test_world_daily.py | todo |
| B8 | 错误信封统一（I8） | contracts.py / deps.py / test_errors.py | todo |
| B9 | 持久层 store_v17（moments/audit 表） | store_v17.py（新） | todo |
| B10 | 全链路自检脚本（I9） | scripts/backend_smoke.py | todo |
| B11 | 挂载与集成（主控） | api/app_v1/router.py | 主控 |

### 能力层 H
| H1 | manifest 模型 | agent_modules/manifest.py | todo |
| H2 | 注册表/加载/校验 | agent_modules/registry.py | todo |
| H3 | GET /modules + result 上报 | api/app_v1/routes_modules.py | todo |
| H4 | 4 个模块 JSON（含 phone_control 声明） | config/modules/*.json | todo |
| H5 | 审计读写 | agent_modules/audit.py | todo |
| H6 | 契约测试 | tests/app_v1/test_modules.py | todo |
| H7 | 模块契约文档 | docs/app/contracts/08-modules.md | todo |

### 平台 J
| P1 | resolveApiBase | app/src/api/base.ts（新） | todo |
| P2 | client 重构（401/刷新/超时/脱敏） | app/src/api/client.ts | todo |
| P3 | appApi 扩展（presence/relationship/memories/moments/modules/portal） | app/src/api/appApi.ts | todo |
| P4 | portal config | app/src/api/portal.ts（新） | todo |
| P5 | 连接诊断 | app/src/api/diagnostics.ts（新） | todo |
| P6 | 离线缓存 | app/src/lib/cache.ts（新） | todo |
| P7 | 离线队列 | app/src/lib/offlineQueue.ts（新） | todo |
| P8 | 设备/推送 | app/src/lib/device.ts（新） | todo |
| P9 | 日志脱敏 | app/src/lib/log.ts（新） | todo |
| P10 | 全局 store | app/src/store/appStore.ts | todo |
| P11 | 连接/网络 store | app/src/store/connectionStore.ts（新） | todo |
| P12 | 角色素材映射 | app/src/lib/characterImage.ts（新） | todo |
| P13 | 时间/数字格式 | app/src/lib/format.ts（新） | todo |
| P14 | app.json v1.1.0 / 权限 | app/app.json | todo |

### 设计系统 A
| D1 | tokens 重构（双主题） | theme/tokens.ts | todo |
| D2 | ThemeProvider + motion | theme/ThemeProvider.tsx, theme/motion.ts | todo |
| D3 | ui.tsx 重写（保留旧导出） | components/ui.tsx | todo |
| D4 | Avatar（真人+兜底+在线点+群叠） | components/Avatar.tsx | todo |
| D5 | Bubble（尾巴/状态/引用/重试） | components/Bubble.tsx | todo |
| D6 | TypingDots / VoiceBubble / ImageBubble | components/{TypingDots,VoiceBubble,ImageBubble}.tsx | todo |
| D7 | ActionCard（6 态） | components/ActionCard.tsx | todo |
| D8 | 纸纹背景 / 图标系统 | components/{PaperBackground,Icons}.tsx | todo |

### 壳与导航 B
| S1 | App.tsx + routes | App.tsx, navigation/routes.tsx | todo |
| S2 | TabBar（64 高/角标/动效） | components/TabBar.tsx | todo |
| S3 | 网络状态条 | components/NetworkBanner.tsx | todo |
| S4 | Toast / ActionSheet | components/{Toast,ActionSheetMenu}.tsx | todo |
| S5 | 冷启动门（token/bootstrap/失败） | features/auth/SplashGate.tsx | todo |
| S6 | 登录页 | features/auth/LoginScreen.tsx | todo |
| S7 | 同意书 | features/auth/ConsentScreen.tsx | todo |

### 单聊 C
| C1 | 会话列表 | features/messages/index.tsx | todo |
| C2 | 聊天页骨架 | features/messages/DirectChat.tsx | todo |
| C3 | 输入栏 | features/messages/Composer.tsx | todo |
| C4 | 流式 hook | features/messages/useChatStream.ts | todo |
| C5 | + 面板 | features/messages/PlusPanel.tsx | todo |
| C6 | 能力卡宿主 | features/messages/ActionCardHost.tsx | todo |
| C7 | 通话页 | features/messages/CallScreen.tsx | todo |

### 存在 D
| W1 | 此刻 | features/world/NowView.tsx | todo |
| W2 | 今天时间线 | features/world/TimelineView.tsx | todo |
| W3 | 生活线 | features/world/LifeView.tsx | todo |
| W4 | 回放 | features/world/ReplayView.tsx | todo |
| W5 | 日报 | features/world/DailyView.tsx | todo |
| W6 | 关系网 | features/world/RelationsView.tsx | todo |
| W7 | 朋友圈 | features/world/MomentsScreen.tsx | todo |
| W8 | 世界调试页（隐藏） | features/world/DebugWorld.tsx | todo |

### 角色 E
| E1 | 角色库 | features/cast/index.tsx | todo |
| E2 | 资料页 | features/cast/ProfileScreen.tsx | todo |
| E3 | 她记得 | features/cast/MemoryScreen.tsx | todo |
| E4 | 声音 | features/cast/VoiceScreen.tsx | todo |

### 群 F
| F1 | 群列表/创建 | features/messages/CreateGroup.tsx | todo |
| F2 | 群聊页 | features/messages/GroupChat.tsx | todo |
| F3 | 群成员面板 | features/messages/GroupMembers.tsx | todo |

### 我 / 设置 K
| M1 | 我 | features/me/index.tsx | todo |
| M2 | 设置 | features/me/SettingsScreen.tsx | todo |
| M3 | 连接与同步 | features/me/ConnectionScreen.tsx | todo |
| M4 | 关于 + 隐藏服务器入口 | features/me/AboutScreen.tsx | todo |
| K1 | 全量文案审计 | 报告 + 逐文件修复 | todo |
| K2 | 可访问性 | components/* | todo |

### 验收 L
| Q1 | 截图脚本（8 屏） | scripts/shots_app.py | todo |
| Q2 | 端到端冒烟 | tests/e2e/test_smoke.py | todo |
| Q3 | 故障演练（断网/401/500） | tests/e2e/test_failures.py | todo |
| Q4 | APK 构建 | C:\agf / versionName 1.1.0 | todo |
| Q5 | 交付文档 | docs/app/2026-12-14-交付.md | todo |

## 主控集成（我）
1. `api/app_v1/router.py` 挂载新路由（presence/relationship/memories/moments/modules）
2. `app/src/shared/contracts.ts` 唯一作者
3. tsc / pytest 全绿
4. 逐屏截图复核
5. 最终汇报