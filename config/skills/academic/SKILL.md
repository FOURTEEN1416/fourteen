---
name: academic-workflow
description: 学术流程助手：论文写作与润色、文献综述、数模竞赛、课程论文 / 报告、开题与基金材料、科研绘图与交付审计。当用户提到论文、综述、数模、开题、参考文献、审稿返修、学术报告、课程材料等学术任务时使用；通过学术工作流 sidecar 的 8 个工具推进，每步产物留痕可审计。
---

# 学术工作流技能包

本技能包是宿主侧入口，执行后端为云主机学术工作流 sidecar（薄 MCP，8 工具）。
技能正文（284 个随仓 SKILL.md）留在学术工作流仓库，不在此复制全量；命中具体任务后
经 `academic_skill_read` 按技能名读取对应规程。

## 触发词

论文、期刊、综述、文献、参考文献、引用、数模竞赛、CUMCM、华为杯、开题报告、
毕业论文、课程论文、实验报告、基金申请、软著、专利交底、科研绘图、审稿、返修、
AI 味、查重、交付审计。

## 可用工具（学术 sidecar）

| 工具 | 用途 |
|------|------|
| `academic_boot` | 读取引擎协议契约与能力候选（启动自检） |
| `academic_probe` | 能力探测与工具缺口 |
| `academic_start` | 按模板创建工作流（数模 / 论文 / 综述 / 课程材料等） |
| `academic_next` | 领取下一步动作与当前技能正文 |
| `academic_session_run` | 会话内按计划执行命令并留痕 |
| `academic_skill_read` | 读取指定学术技能的 SKILL.md 正文 |
| `academic_audit` | 读取工作区操作审计报告 |
| `academic_status` | 只读健康态 / 工具 / 工作区清单 |

## 工作方式

1. 先 `academic_boot` / `academic_probe` 确认后端可用；只读探测工具可自动放行。
2. 据任务选模板 `academic_start`（如 `full_pipeline` / `literature_review` /
   `comp_cumcm` / `course_paper` 等），返回工作流 ID。
3. 循环 `academic_next` 领取动作；需要具体规程时 `academic_skill_read` 读技能正文。
4. 真实执行走 `academic_session_run`；产物留工作区，回传摘要与相对路径。
5. 收尾 `academic_audit` 交叉比对命令、产物哈希与执行申报。

## 边界

- 只读查询 / 状态类工具默认自动放行；推进工作流、执行命令类默认需用户确认。
- 不代签、代学、代答；学术诚信责任由用户承担。
- 技能目录与清单见同目录 `manifest.json`。
