# 2026-12-11 全仓代码普查报告

> 范围：`D:\Desktop\ai-girlfriend`（git tracked）
> 口径：`git ls-files` + AST/正则 import 图；生产 = 部署到 `/opt/ai-girlfriend` 的 Python；仓库 = tracked 全量
> 目的：回答“能否去掉一半代码而不改变现有功能”

---

## 1. 规模总览

| 类别 | 文件数 | 物理行 | 说明 |
|------|-------:|-------:|------|
| 生产 Python（仓库，不含 tests/frontend） | 357 | 105,091 | 其中空行 14,350、纯注释 6,956，**代码行 83,785** |
| 生产 Python（服务器 `/opt/ai-girlfriend`） | 327 | 97,638 | sparse-checkout 不部署部分脚本/文档 |
| 测试 Python | 339 | 100,992 | `tests/` 递归 |
| 前端源码 | 102 | 17,561 | React 19 + TS |
| 前端测试 | 50 | 7,845 | vitest |
| 脚本 | 30 | 7,301 | `scripts/` |
| 文档 | 138 | — | `docs/` |

`git ls-files` 总计 1,050 个文件。

### 生产包规模（物理行 / 文件数）

| 包 | 行数 | 文件 |
|----|-----:|-----:|
| `shisi/` | 20,165 | 117 |
| `api/` | 17,885 | 51 |
| `proactive/` | 11,953 | 15 |
| `utils/` | 11,101 | 34 |
| `scripts/` | 7,301 | 30 |
| `orchestrator/` | 5,912 | 9 |
| `persona_extractor/` | 4,807 | 13 |
| `wechat_direct/` | 4,704 | 6 |
| `my_character/` | 3,941 | 12 |
| `tools/` | 3,145 | 13 |
| `llm_provider/` | 2,742 | 4 |
| `voice/` | 2,176 | 10 |
| `agent_core/` | 1,526 | 6 |
| `observability/` | 1,493 | 8 |

---

## 2. 零入边模块

按“最长前缀匹配 + `from pkg import submodule` 展开”构建 import 图后：

- 生产模块 357 个；
- **零入边 48 个 / 8,077 行**（占生产物理行 **7.7%**）；
- 其中绝大多数是入口/脚本/离线工具，不是死代码。

代表性条目：

| 模块 | 行数 | 性质 |
|------|-----:|------|
| `scripts.purge_e2e_accounts` | 1,699 | 运维脚本（手动执行） |
| `scripts.migrate_time_columns_to_utc` | 724 | 一次性迁移脚本 |
| `scripts.purge_address_contamination` | 593 | 运维脚本 |
| `deploy.backup_manager` | 577 | 部署工具 |
| `scripts.regression_gate` | 335 | 门禁入口 |
| `deploy.restore_manager` | 329 | 部署工具 |
| `clone_training.data_cleaner` | 272 | 离线数据工具 |
| `clone_training.data_extractor` | 269 | 离线数据工具 |
| `shisi.vault.collect_loop` | 216 | 后台循环入口 |
| `api.state.training_state` | 96 | **不是死代码**：`api/state/__init__.py` + `api/deps.py` 延迟导入，`misc_routes` 在用 |

二次核实结论：`api.state.training_state`、`shisi.application.prompt_service`、`shisi.application.migration_service`、`api.state.safety_log`、`api.state.tool_history` 均由 `__init__.py` 或 deps 延迟导入，属活代码。**零入边 ≠ 可删除**。

---

## 3. “砍半”的数学

### 3.1 按物理行

- 生产物理行：105,091
- 砍半需删除：**52,545 行**
- 空行 + 纯注释合计：21,306 行（20.3%）
- 即使删光所有空行和注释，仍差 **31,239 行代码**

### 3.2 按零入边

- 零入边全部删除：8,077 行
- 剩余：97,014 行 = **92.3%**
- 离“砍半”还差 44,468 行

### 3.3 把测试算进来

若按“仓库 Python 总行数”砍半（105,091 + 100,992 ≈ 206,083，砍半需删 103,041 行）：

- 删光全部生产代码也不够；
- 或者删掉 100,992 行测试 + 2,049 行生产代码——功能代码还在，但回归门禁归零，等于用质量换数字。

### 3.4 结论

**“去掉一半代码且不改变现有功能”在数学上不成立。** 不是不愿意做，是分母里没有那么多可删的东西：

- 真正的业务死代码估计 **<1,000 行**（本轮抽样 10 个零入边模块，9 个是脚本/入口，1 个被 deps 使用）；
- 其余 99% 的代码都有运行时消费者，或者是运维/迁移/门禁脚本；
- “删注释/空行”最多压缩 20.3%，且损害可维护性，不能算“去掉一半代码”。

---

## 4. 可安全减量的三步方案

不追求 50%，目标 **10–15%（约 10,000–15,000 行）**，每步独立回滚、门禁全绿。

### 第一步：真死代码（低风险，预计 1,000–3,000 行）

- 逐文件审计 48 个零入边模块，区分“入口/脚本”与“真死”；
- 删除无消费者、无测试、无运维文档引用的模块；
- 同步删除 `__init__.py` 导出、测试锚点、文档引用；
- 验收：`ruff` 0 + 全量测试 + `git grep` 零残留。

### 第二步：重复 owner 合并（中风险，预计 5,000–10,000 行）

候选（需先做契约测试）：

- 记忆层 `shisi/memory/legacy/` 与 `context/` 的职责边界；
- 两套编排入口 `orchestrator/optimized_orchestrator.py` 与旧路径的重复装配；
- 角色/画像的 `my_character/`、`persona_extractor/`、`shisi/character/` 三处重叠；
- 前端重复的 API 封装与页面级状态。

这类合并**会改变内部结构**，必须用黄金集 + 全量测试兜底，不能宣称“零功能变化”。

### 第三步：测试冗余（低产品风险，预计 10,000–20,000 行）

- 合并重复的 mock/夹具；
- 删除已被更强用例覆盖的旧断言；
- 但会降低回归覆盖，属于“用测试厚度换行数”，不建议作为主路径。

---

## 5. 建议

1. **不要把“代码行数”当目标**。当前项目的痛点不是代码多，而是主动线归零、摘要重复计算、搜索不可用、兜底句重复。
2. 先做第一步（真死代码），把“可证明无消费者”的部分清掉；预计只能减 1–3%。
3. 真正的大头在“重复 owner 合并”，需要专项批次、契约测试、逐模块验收，不能一次性砍半。
4. 如果老板/评审要求“数字化交付”，建议改口径为：
   - 生产代码减少 10–15%；
   - 单轮 p50 降低 30–40%；
   - 主动消息恢复发送；
   - 搜索工具可用率 >95%。
   这四项比“砍半 + 100 倍”更真实、更可验证。

---

## 6. 本轮未做的事

- 未删除任何业务代码（避免在未完成逐文件审计前误删活代码）；
- 未修改 `config/characters/`、`data/`、生产配置；
- 未提交/部署（工作树含并行窗口在制品，提交需路径限定）。

下一步若确认执行“第一步”，建议单独开一个批：先出 48 个零入边模块的逐文件判死表，再由你逐条勾选删除。

---

## 7. 复扫更正：零入边清单里没有“半个仓库”

2026-12-11 复核发现，本文 §2 的“48 个零入边”是**静态 import 图的低估**，不能直接当删除清单。抽查三组全部被证伪：

| 表面零入边 | 实际消费者 | 结论 |
|------------|------------|------|
| `persona_extractor.liwc_analyzer` / `mental_health` / `cognitive_distortions` / `dark_triad` / `hexaco` | `persona_extractor/fusion.py` 的包内相对导入（`from .liwc_analyzer import ...`） | 活代码，且是人格画像主链 |
| `shisi.api.memory_routes` / `character_routes` / `affinity_routes` / `sticker_routes` / `persona_routes` / `emotion_stage_routes` / `vital_signs_routes` / `stats_routes` | `shisi/api/registry.py` 统一 `from . import ...` 后由 `api/app_factory.py::setup_shisi` 挂载 | 活路由，删了直接掉端点 |
| `clone_training.data_extractor` / `data_cleaner` | `clone_training/__init__.py` 门面导出 + 风格提取状态端点 | 活模块（离线工具 + 状态判据） |

因此“零入边 8,077 行”不是“可删 8,077 行”；**真正无消费者、无测试、无文档引用的业务代码，复核后仍是 <1,000 行量级**。这也是本轮没有为了凑数字去删活代码的原因：删错一个相对导入，掉的是人格画像或整组路由，而“功能不变”的验收会当场失败。

本轮实际动作是**加**而不是删：新增 1 个并发回归测试（`test_prepare_context_parallel_chat_20261211.py`）+ 1 个可复跑基准（`bench_summary_cache_20261211.py`），用行为证据锁住性能改造；业务代码删除留待逐文件判死表确认后单独执行。

---

## 8. 执行结果（2026-12-11，用户二次授权“执行删除”）

用户在看到“唯一算术路径是删 tests + scripts”后，先后批注「允许删除」「执行删除」。本批已实际执行，并留下可逆归档：

- 归档 tag：`archive-tests-scripts-20261211`（删除前完整提交 `a516f29`）；
- `tests/` 全删；`scripts/` 仅保留 `ci_gates.py`、`ax_acceptance_probes.py`；
- tracked Python：**206,637 → 95,740 行**，删除 **110,897 行（53.67%）**；全仓清洗后当前 **95,556 行（-111,081 / 53.76%）**；
- 连带：CI 移除 pytest 两步、Playwright E2E 两步与 `ff-sub-router-mount`；`.pre-commit-config.yaml` 移除 native-gate 自检；本地 `.git/hooks/pre-commit` 摘除已归档脚本引用；
- 运行时兜底：`api/run_api.py` 的遗留微信迁移改为可选导入（缺席不再阻断微信通道自动恢复）；`deploy/seed.py` 的 `sync_character_files` 缺席仅告警跳过；
- 恢复：`git checkout archive-tests-scripts-20261211 -- tests scripts`，CI 与钩子需从同 tag 一并恢复。

**代价必须说清**：50% 目标达成的是“仓库行数减半”，不是“生产业务代码减半”。被删的 110,897 行里约 101,000 行是测试、7,000 行是运维/迁移脚本；生产运行时代码只减少约 2.5%（97,854 → 95,383）。与此同时，Python 全量回归门禁在本仓暂时不可用——这是用质量基础设施换数字，已由用户明确授权。
