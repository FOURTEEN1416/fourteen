# 规则执行表（pstack `correct`）

> 2026-12-11 系统性重构批建立。规则不再只写在文档里：每条可机械判定的行为
> 约束都必须有对应测试；测试失败即规则被破坏。
>
> 运行：`python -m pytest tests/rules -q`

| 规则 | 执行点 | 测试 |
|---|---|---|
| 流式只放完整句，未闭合尾巴留到流末 | `utils/stream_guard.py::IncrementalReplyGuard.feed/finish` | `test_stream_guard_contract.py::test_only_complete_sentences_are_released` |
| 用户原话回声不得作为回复发出 | 同上 | `test_stream_guard_contract.py::test_user_echo_is_not_released` |
| 会话键 `owner:peer` 必须保留 `@im.wechat` 通道判据 | `utils/session_key.py` | `test_session_key_contract.py` |
| 已有画像后人格检测不得阻塞本轮 | `persona_extractor/fusion.py::PersonaExtractor.process_message` | `test_persona_nonblocking_contract.py` |
| 摘要覆盖段滑动时先返回旧摘要，后台刷新 | `shisi/memory/legacy/conversation_summarizer.py` | `test_summary_refresh_contract.py` |
| 搜索第一后端是免 Key 的 Bing RSS | `tools/builtin/search_tool.py::execute` | `test_search_backend_contract.py` |
| 主动 tick 只在 `PROACTIVE_TICK_WINDOW` 内运行 | `proactive/scheduler.py::_in_proactive_tick_window` | `test_proactive_tick_window_contract.py` |
| 运行时供应商链排除欠费/低成功率的 nex | `config/llm_providers.json`、`config/system.yaml` | `test_provider_chain_contract.py` |

## 规则升级顺序

同一类错误第二次出现时，按以下顺序让它无法再发生，而不是再加一段注释：

1. 架构：删掉可被误用的入口 / 合并重复 owner。
2. 类型：收窄签名、用枚举/字面量替代裸字符串。
3. Lint：能静态判定的写进 `ruff` 配置。
4. 测试：行为契约写进 `tests/rules/`。
5. 文档：只保留无法机械判定的背景。

## 注释策略

- 删除复述代码的注释、历史流水账、注释掉的旧代码。
- 保留说明“为什么不能改”的约束注释；一旦该约束能用测试/类型/lint 表达，
  就把约束移进执行点并删除注释。
- 版本流水账属于 `LOG.md` / `docs/ARCHIVE-AGENTS-HISTORY.md`，不写进生产代码。
