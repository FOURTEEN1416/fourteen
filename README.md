# 唯一的你——十四

## App 1.8.1（2026-12-20 当前交付）

1.8.1 在 1.8.0 基础上做**无需产品讨论的默认最优收口**：① 数据隔离 P0——情绪趋势 / 日记按 `user_id` 严格归属、成就补角色可见性守卫（`api/app_v1/routes_insight_v18.py`）；② 把 1.8.0 已写好但未接线的能力全部接上——应用锁设置入口、离线消息队列接入发送链路（断网入队 / 回网 FIFO 重发 / 失败重试）、persona-card 编辑面、记忆角色 scope 关联与回显、多端同步线程偏好删除、群聊记录导出（新增 `GET /groups/{room_id}/export`）、账号导出为文件并分享、日记详情查看、群成员刷新、启动水合 `me/settings`；③ 视觉与安全清理——朋友圈视频弹窗改浅色纸感、群聊前端补推理清洗纵深防御、生产 IP 移出公开源码改构建期 `EXPO_PUBLIC_API_BASE` 注入、删过期原型垃圾文件。冻结项（消息列表页、单聊顶栏仅「⋯」、聊天信息页结构、无通话记录、全 App 浅色）未动。

- 安装包：`release/唯一的你-1.8.1.apk`（70,141,530 B，versionCode 29，ABI `arm64-v8a` + `x86_64`）
- SHA256：`6DC10EA233390F25F4681E990C436F9A0030F5F135D24838F2DF172448313E50`
- 云后端：`http://139.199.199.174`（真实腾讯云，nginx 80 → uvicorn 8000，systemd `ai-girlfriend.service`），health `/api/app/v1/health` → `{"ok":true,"version":"1.8.1"}`
- 交付说明：`docs/app/2026-12-20-1.8.1-默认最优收口.md`；设计基线 / 改动纪律：`docs/app/DESIGN-BASELINE.md`、`docs/app/CHANGE-DISCIPLINE.md`
- 1.8.0 交付：`docs/app/2026-12-18-1.8.0-交付.md`；1.8.0 后功能复审：`docs/app/2026-12-19-APP功能差距复审.md`；全面扫描与清理：`docs/app/2026-12-19-全面扫描与清理报告.md`
- 当前状态与遗留：`docs/HANDOFF_REPORT.md` 顶栏；版本流水账：`LOG.md`

<p align="center">
  <img src="https://img.shields.io/badge/version-3.1.0-blue">
  <img src="https://img.shields.io/badge/Python-3.10+-blue">
  <img src="https://img.shields.io/badge/React-19-61dafb">
  <img src="https://img.shields.io/badge/Vite-8-646cff">
  <img src="https://img.shields.io/badge/TypeScript-6-3178c6">
  <img src="https://img.shields.io/badge/Tailwind-4-38bdf8">
  <img src="https://img.shields.io/badge/Zustand-5-orange">
  <img src="https://img.shields.io/badge/Tests-291%20(FE)-brightgreen">
  <img src="https://img.shields.io/badge/license-MIT-yellow">
</p>

微信扫码就能聊，控制台调角色和语音。基于 LLM 的智能情感陪伴系统。

> **当前状态（2026-12-20）**：App 1.8.1 / versionCode 29。门禁（2026-12-20 实跑）：`pytest tests/rules` 36 passed；`tests/app_v1` 分块串行 **321 passed + 1 skipped**（详见 `LOG.md` 1.8.1 批）；`cd app && npx tsc --noEmit` 0 错；`npx jest --ci` **29 suites / 274 passed**；`ruff check api tests group_runtime` 全绿。批次详情见 `LOG.md`，当前状态见 `docs/HANDOFF_REPORT.md`。
>
> **历史快照（2026-12-11 代码减半 + 业务代码瘦身批）**：tracked Python 206,637 → 66,900 行；`tests/` 与大部分 `scripts/` 已归档到 tag `archive-tests-scripts-20261211`（恢复命令见 `ARCHIVE.md`）。该批测试旧口径（23 passed / 前端 291）已被上条现行口径取代。

---

## 安全须知（公开仓库必读）

本仓库远程为 **Public**。启动与部署前请阅读：

1. **JWT**：非显式 dev（`AI_GF_ENV`/`APP_ENV`/`ENV` 不是 `dev`/`development`）时 **必须** 设置 `JWT_SECRET`（≥32 字符，`openssl rand -base64 48`），否则 `api/auth_jwt.py` 拒绝启动。公开 DEV 兜底密钥不可用于任何真实环境。
2. **API Key**：`.env.example` 中的占位符在认证启用且非显式 dev 时会导致启动失败（fail-closed）。生产请替换为 `openssl rand -base64 32` 的随机值。
3. **部署目标**：`deploy/` 脚本中的主机已改为占位符/环境变量（`DEPLOY_HOST` / `DEPLOY_DOMAIN`）。**若历史版本曾暴露** `139.199.199.174` 或相关 SSH 凭据，请 **轮换凭据** 并复查该主机暴露面；真实 IP/端口/路径只放私密运维文档。
4. **LLM 供应商密钥**：管理控制台保存的 key 只写入 `config/llm_providers.local.json`（已 gitignore）或环境变量；**不要**把真实 key 提交进 `config/llm_providers.json`。
5. **历史**：旧 commit 曾提交过 `.env` 占位符（`4d67ca2`）；若当时写过真实凭据，必须轮换。

```bash
# 本地开发（允许 DEV 兜底，仍建议配置密钥）
cp .env.example .env   # 确认 AI_GF_ENV=dev，并填写 LLM key
# JWT_SECRET=$(openssl rand -base64 48)   # 写入 .env 更稳妥

# 生产
export AI_GF_ENV=prod
export JWT_SECRET="$(openssl rand -base64 48)"
export API_KEY="$(openssl rand -base64 32)"
export API_KEY_ENABLED=true
```

---

## 快速开始

```bash
git clone https://github.com/FOURTEEN1416/fourteen.git
cd fourteen

python -m venv .venv && .venv\Scripts\activate
pip install -e ".[dev]"

cp .env.example .env   # 填 LLM 的 key
python main.py
```

终端会打印二维码，微信扫一下就开始聊。

**前提：** Python 3.10+。FFmpeg 和 Redis 是可选的（语音转码 / 缓存用，没有也能跑）。

---

## 它能做什么

| 能力 | 说明 |
|------|------|
| **微信聊天** | 微信官方 iLink 机器人平台，文字/语音消息都支持。**D16「谁扫码谁聊」**：注册用户扫码绑定 bot，bot 即角色化身出现在其本人微信里一对一聊天，角色在控制台自由切换；一人一 bot 一条通道（D16 补裁）；非扫码人消息按异常拒绝 |
| **角色系统** | 每个微信用户绑一个角色卡，性格、说话风格、口头禅都能调 |
| **情感引擎** | 聊得越久越了解你，有亲密度和情感阶段变化 |
| **主动搭话** | 不全是等你发消息，系统也会主动找话题 |
| **话题状态机** | 多话题并行跟踪（active 上限 3）、收尾话题转 parked 并按三重闸（≥6h + 非静默 + LLM judge 允许）复提、每 4 轮稀疏 LLM 仲裁（8s 硬超时失败保留原状态）、全部状态 7 天 TTL、主动线按下一步计划（thread_plan）全周期衔接；管理端「话题状态」区可视（默认开启，回滚走管理端显式开关） |
| **主动骰子闸** | 零 token 掷骰闸（dsh-speak-up）：主动发言先掷骰、命中才进 LLM 生成，未命中零成本跳过；默认关闭、dry_run 默认开，管理端与前端配置面可调 |
| **语音合成** | 文字回复能自动转语音发到微信。MiMo Cloud TTS（基础合成 / 语音克隆 / 音色设计），云端失败可降级 Windows SAPI 本地兜底 |
| **记忆系统** | 会记住你说过的事（三层记忆：短期+情景+长期） |
| **工具** | 天气、搜索、日历、计算器、提醒、时间感知等 17 个内置工具（默认注册 14 个） |
| **剧情线** | 和角色的关系可以按"剧情"推进，有支线和进度追踪 |
| **注册准入** | 开放注册为主链路（所有人可注册），邀请码注册并存可选（2026-10-04 D13 裁决），管理员在控制台生成邀请码 |
| **管理控制台** | React 前端，18 个页面，角色管理/语音设置/系统配置一站式 |

> **语音引擎现状**：2026-08-28 起收敛为 **MiMo Cloud 单一引擎**，
> Edge-TTS / GPT-SoVITS / CosyVoice / Bert-VITS2 已从代码库删除。
> 云端失败可降级 Windows SAPI 本地兜底（`voice.fallback_local`）。

---

## 配置

一个文件搞定：`config/system.yaml`。主要改这几块：

```yaml
llm:
  provider: auto          # auto = 自动 fallback 链
  # fallback_chain: agnes → zhipu → xunfei → baidu
  temperature: 0.85

voice:
  engine: "mimo-tts"      # 唯一引擎（2026-08-28 MiMo-only 收敛；失败时降级 Windows SAPI 本地兜底）
  mimo-tts:
    enabled: true
    api_key: "${MIMO_API_KEY}"
    model: "mimo-v2.5-tts"

wechat: {}                # 微信直连，扫码自动配
```

`.env` 里放 LLM 的 key。不填也能跑——fallback 链最底层有免费模型兜底。

> **配置注意（审查修正）**
> - tracked 的 `config/system.yaml` 默认 `env: dev` / `debug: true`，**仅供本地开发**。
>   生产必须用环境变量覆盖或部署 prod 配置（`debug: false`，`AI_GF_ENV=prod`）。
> - `config/characters/` 在 `.gitignore` 中，**不会**随公开仓克隆分发。
>   文档中的「角色卡库」指运行/部署侧需单独投递的目录（私有包或服务器本地），不是 git 真源。
> - `config/llm_providers.json` 只存供应商元数据（`api_key` 恒为空）；
>   真实 key 走 `config/llm_providers.local.json`（gitignored）或 `*_API_KEY` 环境变量。

---

## 怎么跑

```bash
# 控制台模式（后端 + 微信通道，默认入口）
python main.py

# 仅启动 API（:8000）
python -m uvicorn api.run_api:app --host 0.0.0.0 --port 8000

# 单独启动前端（:5173，Vite 代理 /api → :8000、/ws → :8765）
cd frontend && npm run dev
```

> `start_all.cmd` 等一键启动脚本已于 2026-08-28 删除，请使用上表命令。

启动后：
- 管理控制台：`http://localhost:5173`
- API 文档：`http://localhost:8000/docs`

---

## 怎么测

```bash
# 后端现役门禁（规则契约 + 当前并行测试）
python -m pytest tests -q

# 恢复全量测试后（归档 tag）
# git checkout archive-tests-scripts-20261211 -- tests scripts
# python -m pytest -q

# 前端
cd frontend && npm test          # vitest
cd frontend && npm run typecheck # tsc --noEmit
```

---

## 项目结构

```
├── api/                  FastAPI 后端（生产 openapi 165 路径 / 200 操作，2026-12-11 实测）
│   ├── app_factory.py    create_api_app() —— 唯一 app 工厂
│   ├── routers/          25 个域路由模块（tracked；character/chat/misc/personality/voice/
│   │                     mimo_voice/training/tools/safety/clone/auth/admin/invite/
│   │                     storyline/wechat_channel/emotion/memory/knowledge/persona_card/
│   │                     llm_providers/agent_plane/character_template/topic/announcement）
│   └── achievement_engine.py / database.py / auth_jwt.py / deps.py ...
├── orchestrator/         编排器（9 文件）：主类 + _InitPhasesMixin + _StreamPipelineMixin
│                         + session_locks + voice_detector + console_chat
│                         + tool_gate（工具意图分级）+ context_budget（上下文预算/信封）
├── shisi/                DDD 领域层（94 文件）：application / core / infrastructure /
│                         character / knowledge / memory / affinity / voice / vault ...
├── utils/                公共工具（33 文件）：local_time（墙钟真源）/ llm_bridge /
│                         session_key / json_state / fallback_lines / affinity_state /
│                         reply_mode / async_utils / important_dates /
│                         topic_state（话题状态机三表唯一 owner）/ stream_guard（主链增量出站守卫）...
├── voice/                MiMo Cloud TTS + 音频转码（silk）
├── wechat_direct/        微信直连（每人独立通道·D16 谁扫码谁聊：connector_registry
│                         + channel_paths + wechat_connector）
├── user_scheduler.py     多用户调度（每个微信用户独立情感状态）
├── my_character/         情感引擎 + 角色卡
├── llm_provider/         LLM 接入层（多供应商 fallback）
├── proactive/            主动搭话调度（APScheduler；15 文件：ASE 引擎 / 调度 /
│                         topic_recall（parked 话题复提候选）/ frequency（零 token 骰子闸））
├── persona_extractor/    人格提取 / PAD 检测 / 网络画像增强
├── security/             5 安全模块（content_safety / encryption /
│                         pii_anonymizer / prompt_injection 等）
├── tools/                内置工具（已实现 17 个，默认注册 14 个）
├── frontend/             React 管理控制台
│   └── src/
│       ├── api/          18 个 API 模块（按域拆分）
│       ├── pages/        18 个页面（设置页含 SettingsAccount；/templates、/psych 已重定向）
│       ├── store/        Zustand 4 个（authStore / characterBuilderStore / errorStore / globalViewStore）
│       ├── hooks/        React Query hooks
│       └── components/   layout + auth + shared + common + admin + llm + storyline
├── tests/                `rules/` 12 例行为契约（全量 Python 测试已归档，恢复见 ARCHIVE.md）+ 前端 291 例（42 文件）
├── config/               YAML 配置（角色卡 config/characters/ 为 gitignore 本地/部署投递，非公开仓内容；现役 45 张 = 41 策展 + 2026-11-08 用户自建 4 张）
└── main.py               入口
```

> **注：** 早期文档中的 `rag_engine/` 目录已不存在，检索能力现位于
> `shisi/knowledge/`（Retriever / CharacterKnowledgeService / CrawlerAdapter；RAGEngineV2 已于 2026-09-21 批6b 整删）。
> `start_all.cmd` / `deploy_ai_girlfriend.bat` 等一键脚本已于 2026-08-28 删除，部署统一走 `deploy/`。

---

## 架构

- **架构地图**：`docs/CODEMAPS/ARCHITECTURE.md`
- **设计原则**：`docs/architecture/design-principles.md`
- **架构决策记录**：`docs/adr/`（**12 份**，ADR-0001~0007 + ADR-0011~**0015**；0015 = 系统提示词分层与按需注入）
- **代码图谱**：`CODE_GRAPH.md`
- **知识图谱**：`docs/architecture/knowledge-graph.md`

---

## 开发约定

```bash
ruff check .            # lint（提交前须零错误）
ruff format .           # 格式化
mypy .                  # 类型检查
cd frontend && npm run build      # 前端构建（tsc -b && vite build）
cd frontend && npm test           # Vitest 前端单元测试
cd frontend && npm run test:e2e   # Playwright E2E
```

CI 会自动跑 lint / type / test / build（规则见 `.github/workflows/ci.yml`；原 `docs/architecture/fitness-functions.md` 已不存在）。

---

## 许可证

MIT


