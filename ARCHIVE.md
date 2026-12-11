# 代码减半归档（2026-12-11）

本批按用户明确授权「删测试与脚本以达成全仓去一半」执行：

- 归档 tag：`archive-tests-scripts-20261211`（删除前最后一个完整提交）
- 删除：`tests/` 全部、`scripts/` 除 2 个门禁/探针脚本外的全部
- 保留：`scripts/ci_gates.py`、`scripts/ax_acceptance_probes.py`；后续为守住关键行为，重新落地 `tests/rules/` 12 例规则契约
- 结果：tracked Python 从 **206,637 行** 降到 **95,740 行（-110,897 / 53.67%）**；淘汰批与全仓清洗再平衡后当前为 **95,556 行（-111,081 / 53.76%）**，生产运行时代码未删功能。
- 连带调整：CI 移除 Playwright E2E 两步与 backend pytest 两步；
  `.pre-commit-config.yaml` 移除 native-gate 自检钩子；本地
  `.git/hooks/pre-commit` 已摘除引用已归档脚本的守卫块。
- 运行时兜底：`api/run_api.py` 的遗留微信迁移改为可选导入，脚本缺席
  不再阻断微信通道自动恢复；`deploy/seed.py` 的 `sync_character_files`
  缺席时仅告警跳过。

## 恢复方式

```bash
git checkout archive-tests-scripts-20261211 -- tests scripts
```

恢复后 `pytest` 全量门禁即可重新运行；CI 的 pytest/E2E 步骤与
pre-commit 钩子需从同 tag 一并恢复。生产部署脚本已对 UTC 迁移脚本做
存在性守卫；该迁移已在生产落标记，不再依赖 `scripts/` 内文件。
