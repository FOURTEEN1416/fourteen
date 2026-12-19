# AGENTS.md — 唯一的你（ai-girlfriend）项目契约

> **真源指针**
> 行为域：`C:\Users\FOUR\.agents\memory\rules\RULES.md`（索引）＋ `rules/B01`–`B10` 细则
> 用户画像：`C:\Users\FOUR\.agents\memory\profile\PROFILE.md`
> 本文件只定义本仓**工程域**。行为域冲突以真源为准；本文件只能收紧（B08）。
>
> **数字不写进本文件**：测试基线、版本号、行数、端点口径一律见 `LOG.md` 对应批次与 `docs/HANDOFF_REPORT.md` 顶栏。
> 版本流水账、历史设计快照、修订历史表、AOCI 说明、事故经过已迁 `docs/ARCHIVE-AGENTS-HISTORY.md`（原文一字未改）。
> 体检：`python C:\Users\FOUR\.agents\scripts\check-agent-md.py D:\Desktop\ai-girlfriend`
>
> **各节摘要**：§0 身份｜§1 技术原则＋用户偏好｜§2 Owner Map｜§3 硬约束（三端 / 部署 / 合规）｜§4 工程约定｜§5 验证命令｜§6 防漂移｜§7 教训 L1–L8｜§8 并行纪律｜§9 安全审查｜§10 索引

---

## 0. 项目身份

- **产品形态**：微信扫码即用的 LLM 智能情感陪伴系统，扫码绑定 bot 后在控制台调角色与语音（D16：谁扫码谁聊，一对一）
- **技术栈**：Python 3.10+ / React 19 / Vite 8 / TypeScript 6 / Tailwind 4 / Zustand 5 / MIT
- **核心能力**：微信聊天（官方 iLink 机器人平台）｜ 角色系统（每用户绑卡，性格 / 风格 / 口头禅可调）｜ 情感引擎（亲密度、情感阶段）｜ 主动搭话 ｜ 语音合成（MiMo 云唯一 + SAPI 本地兜底）｜ 记忆系统（短期 / 情景 / 长期）｜ 工具（天气 / 日历 / 提醒 / 搜索）｜ 剧情线 ｜ 开放注册 + 邀请码并存（D13）+ 管理控制台
- **D16 裁决（2026-10-12）「谁扫码谁聊」**：注册用户扫码绑定 bot，bot 即「角色化身」出现在本人微信里一对一聊天，角色在控制台切换（activate 链同步扫码人绑定）。**一人一 bot 一条通道**（D16 补裁取代 09-19「一人两条」）。旧「好友回复『角色』自选」已退役，非扫码人消息按异常拒绝。
- **启动**：后端 `python main.py`（控制台 / 微信模式）或 `python -m uvicorn api.run_api:app --host 0.0.0.0 --port 8000`；前端 `cd frontend && npm run dev`；部署 `deploy/`（systemd + nginx 模板）
- **远程仓库**：`https://github.com/FOURTEEN1416/fourteen.git`

---

## 1. 顶层原则

### 1.1 技术原则

1. **广泛调研优先**：新模块启动前完成多方案调研（论文 / GitHub / 工业界），结果入 `docs/` 或 `.codebase-memory/`
2. **必要时自研**：允许自主开发专用算法（DL / RL / Transformer / GNN / LLM 等）
3. **不择手段达成目标**：不受预设技术栈限制
4. **深度优先而非浅层包装**：追求真实情感效果，不满足于"能跑通"

### 1.2 sliver-vibe-coding 执行法则

路由先于行动 ｜ Owner 先于补丁 ｜ 契约先于跨 owner 实现 ｜ 无新鲜验证无完成声明 ｜ 不引入兜底层 / 兼容 shim / 重复 owner / 生成文件编辑 / 投机抽象

### 1.3 本仓用户偏好（与全局重复者不复述）

- 权限预先授予（技术权限，不豁免方向，见 B01）｜ 持续执行不报进度｜ 工作流＝根因分析＋完整修复＋验证步骤＋质量复测＋清死码＋同步文档
- 数据利用：最大化复用 `config/characters/` / `my_character/` / `data/`｜ 设计用真实数据｜ 软件行为透明，反对模型别名伪装｜ 质量优先于提速
- **调研分域（2026-08-30 裁决）**：代码开发类 GitHub-First 且**禁止 `WebSearch`**；信息 / 新闻类可用通用搜索与爬虫；产品内降级链到 Crawl4AI；用户书面许可可覆盖
- **商讨协议**：本仓属受治项目（`docs/FUNCTION_INVENTORY.md`），改功能走 B03 五步制，`docs/history/` 为意图基准
- **真值裁决**：代码实况（`CODE_GRAPH.md` + 实际路由 / 端点）> 现行文档 > `docs/history/`（有效性见 `INDEX.md`）

---

## 2. Owner Map（责任模块）

| 模块 | Owner | 路径 |
|------|-------|------|
| 入口 | 后端开发 | `main.py`；`python -m uvicorn api.run_api:app --host 0.0.0.0 --port 8000`（`start_all.cmd` 08-28 已删） |
| 编排器 | 编排开发 | `orchestrator/`。**跨目录 owner 例外**：`utils/stream_guard.py`（主链增量出站守卫状态机）owner 亦为「编排开发」，它是 `_stream_mixin` 的规则执行器而非通用工具 |
| API 服务 | 后端开发 | `api/` |
| 角色系统 | 角色开发 | `config/characters/`（卡真源） / `my_character/` / `persona_extractor/` / `shisi/character/`（PNG tEXt chunk 编解码 + SillyTavern V2/V3 卡子系统） |
| LLM 提供商 | LLM 开发 | `llm_provider/` |
| 记忆系统 | 记忆开发 | `context/` / `shisi/memory/legacy/`（WorkingMemory / EpisodicMemory / MemoryPipeline 生产路径；`legacy` 仅表历史迁移非待删除）。`memory_ext/` 已于 2026-09-28 整删（防复活契约见 `tests/test_w4_memory_ext_disposition.py`）；`memory-config.json` 是文档化石（磁盘从未有此文件） |
| 知识检索 | 知识开发 | `shisi/knowledge/`（Retriever / CharacterKnowledgeService / CrawlerAdapter；`shisi/knowledge/legacy/` 已于 2026-09-21 整删） |
| 多模态 | 多模态开发 | `multimodal/` |
| 主动搭话 | 主动开发 | `proactive/`（含 `proactive/topic_recall.py`：parked 话题复提候选、三重闸候选侧，2026-10-27 话题状态机 Q3） |
| 语音 | 语音开发 | `voice/` |
| 剧情线 | 剧情开发 | `plugins/` / `shisi/storyline/` |
| 微信集成 | 集成开发 | `wechat_direct/` / `shisi/`（DDD 核心 plane：affinity / emotion_stage / persona / stats / vital_signs） |
| 风格提取（训练管线） | 训练开发 | `clone_training/`（提取说话风格并注入提示词，**不是模型微调**；weclone_adapter 08-28 已删，克隆收敛为本地提取 + JSON 上传） |
| 前端 | 前端开发 | `frontend/`（React 19 + Vite 8） |
| 部署 | 部署开发 | `deploy/`（bat/ps1 双版本部署脚本 08-28 已删） |
| 可观测性 | 运维开发 | `observability/` |
| 安全 | 安全开发 | `security/` |
| 测试 | QA | `tests/`（现役 `tests/rules` + `tests/app_v1`，见 §4.3） |
| 工具与脚本 | 工具开发 | `tools/` / `scripts/` / `utils/`（含 `utils/topic_state.py`：话题状态机三表 `topic_state` / `thread_plan` / `topic_meta` 的唯一 owner） |

---

## 3. 项目硬约束（不可违反）

- **三端统一（2026-09-02 用户裁决，09-03 分档修订，09-06 补充"参赛文档三不入"，最高优先）**
- **服务器准入原则（2026-09-14 用户裁决，原话「云服务器上消费不了文档，文档都不进去服务器，服务器能消费的再入」）**：**服务器只放它能消费的东西**——代码 / 依赖 / 配置模板 / 部署件 / 测试（A 档）。**文档类一律不上服务器**。**但文档类必须 `commit → push` 到 GitHub 作备份**：GitHub 是文档的备份端，服务器不是。
- **参赛文档三不入（2026-09-06 用户裁决）**：`大创赛报名以及后期发展/` 下参赛材料（md / docx / PDF）不入 git、不入 GitHub、不上云服务器（gitignore 覆盖、git 历史 0 track、服务器 sparse-checkout 排除三重保障）。其版本管理只在本地目录内闭环（md → docx → PDF 同目录互为版本对）。LOG 中只记"文档已更新"事实，不推送文档本体。
- **A 档细则（部署相关）**：
  - **A 档 · 部署相关**（源代码、前端源码、依赖定义、配置模板、`deploy/`、`tests/`）：commit → push origin → 服务器 `cd /opt/ai-girlfriend && git pull`（服务器是 git 克隆且可连 GitHub，**禁止 archive 单向覆盖**——archive 会静默吞掉服务器本地修改）→ 代码 / 依赖变更时跑 `deploy/remote_deploy.sh` → 服务 health 核验 + md5 抽验 A 档关键文件三端一致。**A 档任一端落后即任务未完成**；禁止只改本地不推送、只推送不部署。
  - **B 档 · 纯文档**（`docs/`、根目录 `.md`）：commit → push origin 即为完成（GitHub 即文档备份端），**不上服务器**——服务器 sparse-checkout 只拉 A 档。
  - 边界：服务器 B 档对象仍存于服务器 `.git` 对象库（`git checkout` 可随时取回）；服务器上的本地修改必须先回仓库再 pull；`git archive` 覆盖式同步**已废弃**。
- **微信合规**：不得使用违反微信 ToS 的自动化手段，不得造成账号封禁
- **数据隐私**：用户聊天记录、角色卡、记忆数据属敏感信息，不得外泄，`.env` 必须在 `.gitignore`；参赛报名 / 个人资料类目录不得进入公开仓库
- **多用户隔离**：不同微信用户的数据（角色、记忆、剧情）必须严格隔离，不得串扰
- **质量门槛**：改动前先跑基线，改动后与 `LOG.md` 最近批次口径比对，回归即阻塞；新功能必须附测试（当前基线见 `LOG.md`）
- **Windows 优先**：目标用户环境
- **真实情感优先**：角色互动必须自然真实，不得使用生硬模板回复
- **LLM 透明**：不得伪装模型身份

---

## 4. 工程约定

### 4.1 代码风格

Python PEP 8 + 类型注解（3.10+）｜ 前端 React 19 + TypeScript 6 ｜ Ruff + mypy + pyright（`pyproject.toml` / `pyrightconfig.json`）｜ Conventional Commits 中文 ｜ 注释跟随用户最新消息语言

### 4.2 依赖管理

Python `pyproject.toml`（`sqlalchemy` 必须带 `asyncio` extra，否则干净环境缺 `greenlet`）｜ Node `frontend/package.json` + lockfile

### 4.3 测试约定

- **当前状态（2026-12-19，1.8.0）**：现役测试为 `tests/rules/`（行为契约）与 `tests/app_v1/`（App BFF 回归，1.8.0 恢复并在用）。门禁：`python -m pytest tests/rules -q` 与 `tests/app_v1` 分块串行（见下「已知环境问题」），基线数字只在 `LOG.md` 对应批次登记。历史 `tests/` 与 `scripts/` 归档在 tag `archive-tests-scripts-20261211`（恢复：`git checkout archive-tests-scripts-20261211 -- tests scripts`）。
- **基线数字不写在本文件**：各版本实测见 `LOG.md` 对应批次与 `docs/ARCHIVE-AGENTS-HISTORY.md` §C。
- **基线口径纪律**：引用任何基线必须同时声明 ① 角色卡是否在位 / 卡数（`config/characters/` 不随 git 复现，用例数 = 2 × 卡数 + 13）；② 工作树是否含并行窗口在制品。缺一则数字不可比。
- 反对采样验证，要求完整验证；验证报告归档 `docs/`。
- **已知环境问题**：单进程整跑 `pytest -q` 会在随机位置停住（相关文件单独跑全过），属聚合态资源问题。分块跑：`find tests -name 'test_*.py' | sort` 后按 `NR%4` 切四块串行；清单必须 `find` 递归生成（四段 glob 会漏 `tests/core/`）；**分块期间禁跑其他测试**——并行 pytest 污染共享 `data/` 与锁。

### 4.4 Git 约定

主分支 `main`；单人开发不强制 PR，但关键变更 commit message 要清晰；禁止 `git add .`，按文件添加（B06）。

---

## 5. 验证命令映射

| 目标 | 命令 |
|------|------|
| 后端测试 | `python -m pytest tests -q`（现役 `tests/rules`；恢复全量见 §4.3） ／ 前端 `cd frontend && npm test` |
| 类型检查 | `mypy .` / `pyright` |
| 一键启动 | `python main.py` + `cd frontend && npm run dev` |
| 部署 | `deploy/`（systemd + nginx 模板 + `remote_deploy.sh`） |

## 6. 防漂移规则

触发漂移检查：计划与 truth 文档冲突 / 提议当前阶段外的功能 / 请求影响技术栈·数据流·权限·部署 / 变更无明确 owner 放置 / 验证证据与声称完成矛盾 / 对**技术调研任务**调用 `WebSearch`。

处理：记录变更 → 识别受影响模块 → 评估是否触及 foundation → 选择（拒绝 / 更新设定 / 重新设计阶段 / 停止等用户决策）。

## 7. 经验教训（Lessons Learned）

| # | 教训 |
|---|------|
| L1 | 技术调研禁止 `WebSearch`，走 GitHub-First。详见 §1.3 |
| L2 | 微信 iLink 接口易变，`wechat_direct/` 需版本追踪与失效快速响应 |
| L3 | 三层记忆按 user_id / 身份组（D15）严格隔离，串扰即严重 bug |
| L4 | LLM 输出 JSON 必须 Pydantic 双重校验 |
| L5 | `config/characters/` 与 `my_character/` 人格必须同步 |
| L6 | **MiMo Cloud TTS 唯一引擎**，故障走告警，不得静默切到已删引擎 |
| L7 | 改动前跑基线，改动后比对 `LOG.md`，回归即阻塞 |
| L8 | 完成后清理一次性脚本与构建产物（`deploy_payload.tar.gz` 等） |

---

## 8. 并行纪律（多窗口 worktree 协议）

1. **新窗口一律 worktree**：`git worktree add ..\ai-girlfriend-<窗口名> -b wt/<窗口名>`；读写只在自己的 `..\ai-girlfriend-<窗口名>` 内。原 `scripts/new_window_worktree.ps1` 已随 `scripts/` 归档，需要时从 tag `archive-tests-scripts-20261211` 恢复
2. **主检出只做协调合并**：`git merge --no-ff wt/<名>`；收编前跑主检出回归门
3. **白名单提交**：精确 `git add`，禁用 `git add .`（B06）
4. **`data/` 与 `frontend/node_modules` 为 Junction 共享**：生成物带窗口前缀或唯一 seed
5. **跨窗看板**：跨窗信息直接追加 `docs/board/BOARD.md`（原 `scripts/window_board.ps1` 已归档）；开窗先读看板再读 `docs/HANDOFF_REPORT.md`
6. **记忆库双写**：重大裁决写 BOARD 同时 memory MCP（`agent_id=shared`）
7. **收编门禁**：窗口自检（`pytest tests` + vitest 绿）→ `merge --no-ff` → 主检出回归门 → 卸窗
8. **🔴 Owner 唯一制（2026-09-15 事故驱动，血泪条款）**：
   - 任何文件同一时刻只能有一个 owner 窗口；owner 写在 `docs/board/BOARD.md` 登记表，改前先查表
   - `BOARD.md` owner 恒为「主控」；其它窗口只能追加到追加区，不得改登记表与他人历史条目
   - `tests/**` owner 恒为「W4 验证窗口」（全量测试已归档，现役只保留 `tests/rules`）；W3 只改实现，改完由 W4 复核收编
   - 主检出不是共享草稿区；确需改主检出，须先在 BOARD 声明并取得主控同意
   - **主控写入即提交**：同一帧内 `git add` + `commit`（必要时 push）
   - **恢复类操作（clone / checkout / reset）前先看 `git status`**
   - 事故经过见 `docs/ARCHIVE-AGENTS-HISTORY.md` §D

---

## 9. 安全硬约束（2026 安全审查 P0/P1 落地）

> 完整依据与背景见 `docs/ARCHIVE-AGENTS-HISTORY.md` §E。下列为当前可执行条款。

| 项 | 规则 |
|----|------|
| `JWT_SECRET` | **非显式 dev 必填**（≥32），缺失 → `api/auth_jwt.py` 拒绝启动。生成：`openssl rand -base64 48` |
| `API_KEY` 占位符 | API 认证启用且非显式 dev 时 → `main.py` / `app_factory` fail-closed 拒启动 |
| 环境真源 | `api/runtime_config.py`：`AI_GF_ENV > APP_ENV > ENV`，`is_production()` / `is_explicit_dev()` 唯一判定 |
| `.env` 加载顺序 | `main.py` 在 import `api.*` **之前**加载 `.env` |
| LLM 密钥 | 管理端 `api_key` **只**写 `config/llm_providers.local.json`（已 gitignore）或环境变量；tracked `config/llm_providers.json` 保持 `api_key: ""`，运行时由 local overlay / env 注入 |
| 部署信息 | **不要删除** `deploy/` 脚本；生产 IP / 账号用 `DEPLOY_HOST` / `DEPLOY_DOMAIN` 环境变量注入，真实值只放私密运维文档 |
| `config/characters/` | **`.gitignore` 忽略、不入公开仓**；部署需单独投递，克隆仓不带 |
| `config/system.yaml` | tracked 默认 `env: dev` / `debug: true`，**仅本地开发**；生产必须 env 覆盖，`debug: false` |
| 生产启动检查清单 | `AI_GF_ENV=prod`、`JWT_SECRET`（≥32）、强随机 `API_KEY`、`API_KEY_ENABLED=true`、`debug: false` |
| 历史遗留 | `start_all.cmd` / `deploy_ai_girlfriend.bat` 已删；曾与生产主机同用的凭据必须轮换；历史 commit 含 `.env` 占位符，若写过真实 key 必须轮换 |

---

## 10. 按需索引

| 要查什么 | 去哪 |
|---------|------|
| 历史变更 / 版本流水账 | `LOG.md` + `docs/ARCHIVE-AGENTS-HISTORY.md` |
| AOCI 仓库认知工具用法 | `docs/ARCHIVE-AGENTS-HISTORY.md` 末段 |
| 当前状态与遗留 | `docs/HANDOFF_REPORT.md` 顶栏、`LOG.md` |
| 功能清单编号 | `docs/FUNCTION_INVENTORY.md` |
| 历史设计意图 | `docs/history/`（有效性见 `INDEX.md`） |
| 代码图 | `CODE_GRAPH.md` / `aoci.txt` |
| 归档恢复 | `ARCHIVE.md` |
