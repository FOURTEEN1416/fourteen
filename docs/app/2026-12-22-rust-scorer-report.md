# Rust BM25 sidecar（agf-scorer）落地报告

> 日期：2026-12-22（Asia/Shanghai）
> 范围：`rust/agf-scorer/`、`shisi/knowledge/rust_scorer.py`、`shisi/knowledge/retriever.py`、
> `tests/app_v1/test_rust_scorer.py`、`scripts/bench_rust_scorer.py`、`deploy/agf-scorer.service`、
> `rust/README.md`、`.gitignore`。
> 本次**未 commit / 未 push**；主服务 `ai-girlfriend` **未重启**，`/opt/ai-girlfriend/.env` 与主服务
> systemd unit **未改**。主服务接入由主控完成（见 §6）。

## 1. 架构与数据流

- **sidecar 进程**：Rust + Axum（tokio / serde），独立 systemd 服务 `agf-scorer`，只监听回环。
- **Python 适配层**：`rust_scorer.py` 按 env 开关调用 sidecar；任何失败（超时 / 非 2xx / 网络异常）
  返回 `None` 并由检索器回退 Python 循环打分，适配层不向上抛异常。
- **检索器分支**：`BM25Retriever.search` 先构造 compact payload 走 Rust；`None` 时退回原
  Python `_compute_score` 循环。`KeywordRetriever` 不受影响；`save/from_file` 索引结构不变。

### 端口裁决（与任务书 8765 的偏差，已实证）

生产 `127.0.0.1:8765` **不是空闲端口**：它是主服务 WebSocket 推送通道
（`api/websocket_server.py:33`，nginx 反代 `/ws/`）。实测 `curl http://127.0.0.1:8765/` 返回
`426 Upgrade Required`，占用进程为主服务 python 多进程 fork。

为不冲击在线 WS 通道且不重启主服务，sidecar 改用 **`127.0.0.1:8766`**（`AGF_SCORER_BIND`
可覆盖）。主控接入时 `AGF_RUST_SCORER_URL` 指向 8766，不要写 8765。

## 2. 文件清单（file:line）

| 文件 | 作用 | 关键行 |
|------|------|--------|
| `rust/agf-scorer/Cargo.toml` | crate 元数据与依赖（axum 0.7 / tokio 1 / serde / serde_json），release 优化 + strip | `Cargo.toml:1-21` |
| `rust/agf-scorer/src/main.rs` | HTTP 服务 + BM25 打分 + Rust 单测 | `bm25_score` `:73`；`health` `:114`；`score` `:122`；`shutdown_signal` `:155`；`main` `:167`；`mod tests` `:192` |
| `shisi/knowledge/rust_scorer.py` | Python 适配层：env 开关、复用 `httpx.Client`、模块级统计、不抛异常 | `_base_url` `:35`；`is_configured` `:44`；`_client_get` `:49`；`get_stats` `:57`；`reset_stats` `:62`；`score_bm25` `:69` |
| `shisi/knowledge/retriever.py` | `BM25Retriever` 增加 Rust 分支 | `__init__`（`use_rust`）`:118-128`；`rust_stats` `:184-186`；`_score_with_rust` `:188-208`；`search` `:210-229`；原 `_compute_score` `:231-244`（未改公式） |
| `tests/app_v1/test_rust_scorer.py` | 适配层成功/失败/超时替身、payload 构造、Python 一致性、真实 sidecar 回环对照 | 7 个用例（含 `test_real_sidecar_roundtrip_matches_python_reference`） |
| `scripts/bench_rust_scorer.py` | 合成语料基准：Python 循环 vs Rust sidecar，p50/p95 + 分数一致性 | `benchmark_python` / `benchmark_rust` / `agreement_check` |
| `deploy/agf-scorer.service` | systemd unit：`Restart=always`、回环 8766、加固项 | `deploy/agf-scorer.service:1-26` |
| `rust/README.md` | 端点契约、环境变量、本地构建、生产部署（交叉编译 / 服务器编译）、启用验证 | `rust/README.md:1-88` |
| `.gitignore` | 忽略 `rust/agf-scorer/target/`（Cargo.lock 随源码保留） | `.gitignore:111-112` |

## 3. 公式对齐与测试结果

### 3.1 公式（严格对齐 `retriever.py:231-244`）

对每个查询词 `q`（缺词跳过）：

```text
tf          = 文档内 q 频次
idf         = idf.get(q, 1.0)
numerator   = tf * (k1 + 1)
denominator = tf + k1 * (1 - b + b * doc_len / avg_doc_len)
score      += idf * numerator / max(denominator, 0.001)
```

空 tf 或 `avg_doc_len == 0` 返回 0；全程 f64。Rust 侧 `doc_len` 取词项计数 `Counter.total()`，
与 Python `doc_len = chunk_tokens.total()` 一致。

### 3.2 Rust 单测（`cargo test --release`）

```text
running 4 tests
test tests::idf_defaults_to_one_when_absent ... ok
test tests::missing_term_skipped_and_guards_zero_avg ... ok
test tests::score_matches_python_reference ... ok
test tests::sorting_is_score_desc_tie_id_asc ... ok
test result: ok. 4 passed; 0 failed
```

硬编码对照用例（k1=1.5, b=0.75, avg=10.0, idf={猫:1.234}）：

- 文档 0：len=10, tf=2 → `1.234 * 5.0 / 3.5 = 1.7628571428571428`
- 文档 1：len=5, tf=1 → `1.234 * 2.5 / 1.9375 = 1.592258064516129`

另有缺词跳过 / 空 tf / avg=0 守卫、缺 idf 取 1.0、score 降序 + 同分 id 升序排序用例。

### 3.3 Python 测试（pytest）

- `tests/app_v1/test_rust_scorer.py`：**7 passed**（默认 env 关闭返回 None；替身客户端成功分支
  校验 payload；非 2xx / 传输异常回退；retriever Rust 分支 compact payload；Python 基线一致性；
  真实 sidecar 回环数值对照）。
- 既有知识检索回归：`test_app_knowledge_v18.py` + `test_knowledge_bff.py` **14 passed**。
- 合计 **21 passed**；ruff check 全过（新文件 `ruff format` 已过）。

### 3.4 分数一致性（本地基准前 5 条查询）

- `max_abs_diff = 8.88e-16`（f64 浮点噪声级）。
- top10 一致 **4/5**；未一致的 1 条来自同分浮点边界：Python 按 score 稳定排序，Rust 按
  score 降序、同分 id 升序。分数本身正确，排序边界差异不影响检索命中。

## 4. 基准（本机 Windows，合成语料）

配置：2000 文档 × 20 词，20 条查询，5 轮；脚本 `scripts/bench_rust_scorer.py`。

| 路径 | 调用次数 | 平均 ms | p50 ms | p95 ms | 最大 ms |
|------|---------|---------|--------|--------|---------|
| Python 循环（`_compute_score`） | 100 | 2.489 | 2.347 | 3.249 | 3.859 |
| Rust sidecar（含回环 HTTP + Python 序列化） | 100 | 5.969 | 5.605 | 7.574 | 16.607 |

**解读（如实记录）**：该规模下，回环 HTTP 开销 + Python 侧 payload 序列化（2000 篇 tf 字典）
占主导，Rust 端到端**未快于** Python 循环。sidecar 卸载的是打分循环本身；大批量语料 / 多核
并行场景的收益需在真实语料上复测。基准为单机合成语料，不代表生产真实数据分布。

复跑命令：

```powershell
.venv-verify\Scripts\python.exe scripts\bench_rust_scorer.py --docs 2000 --tokens 20 --queries 20 --rounds 5
```

## 5. 生产部署状态（agf-prod / 139.199.199.174，OpenCloudOS 9.4 x86_64）

### 5.1 构建与投递

- 本机为 standalone MSVC Rust 1.96（无 rustup，无法本地交叉编译 Linux 目标）；服务器有 gcc 但
  无 Rust 工具链。在服务器安装 Rust stable **1.100.1**（rsproxy 镜像），源码置于 `/tmp/agf-scorer`，
  `cargo build --release`（`CARGO_BUILD_JOBS=2` 防内存压力），35.18s 完成。
- 已投递：
  - 二进制：`/opt/ai-girlfriend/rust/agf-scorer`（1,472,632 B，0755）
  - unit：`/etc/systemd/system/agf-scorer.service`（仓库模板 `deploy/agf-scorer.service`）
- 服务器 `/tmp/agf-scorer/target` 与 `rustup-init` 已清理；Rust 工具链保留在 `/root/.cargo` 供重建。

### 5.2 服务状态

```text
● agf-scorer.service - AGF BM25 Scorer sidecar (Rust agf-scorer)
   Loaded: loaded (/etc/systemd/system/agf-scorer.service; enabled)
   Active: active (running) since Tue 2026-12-22 11:03:10 CST
   Main PID: 3583374 (agf-scorer)
   Memory: 2.0M (peak: 2.3M)
```

`systemctl is-enabled agf-scorer` → `enabled`；`is-active` → `active`。

### 5.3 验证证据（服务器实机 curl）

监听：

```text
LISTEN 0 128 127.0.0.1:8766 0.0.0.0:* users:(("agf-scorer",pid=3583374,fd=9))
```

健康检查：

```text
$ curl -s http://127.0.0.1:8766/health
{"ok":true,"service":"agf-scorer","version":"0.1.0"}
```

真实打分（payload：k1=1.5, b=0.75, avg=10.0, idf={猫:1.234}, 两篇文档）：

```text
$ curl -s -X POST http://127.0.0.1:8766/bm25/score -H 'Content-Type: application/json' -d @/tmp/score.json
{"scores":[{"id":0,"score":1.762857142857143},{"id":1,"score":1.592258064516129}]}
```

- id0 = `1.234*5.0/3.5` ✓；id1 = `1.234*2.5/1.9375` ✓；降序 ✓。
- 8765 仍为主服务 WS python 进程，未被占用；主服务 `ai-girlfriend` 保持 active（本次未重启），
  `/opt/ai-girlfriend/.env` mtime 仍为 Dec 18 16:00，主服务 unit 未改。

## 6. 主控接入步骤（主服务开启 Rust 打分）

1. 在主服务环境（`/opt/ai-girlfriend/.env` 或主服务 unit 的 Environment）追加：
   ```bash
   AGF_RUST_SCORER_URL=http://127.0.0.1:8766
   # 可选 Bearer 鉴权，两侧同时设置：
   # AGF_SCORER_TOKEN=<强随机串>
   ```
2. 重启主服务 `ai-girlfriend`（由主控统一执行；本次未动）。
3. 验证：
   - sidecar 健康：`curl -s http://127.0.0.1:8766/health`
   - 日志关键字：`[rust-scorer]`（适配器 debug 日志；非 2xx / 超时 / 异常记 fallback）。
   - 运行统计：`BM25Retriever.rust_stats()` 或 `rust_scorer.get_stats()` →
     `{"rust_calls": N, "rust_fallbacks": N, "rust_errors": N}`。
   - 一致性：抽查检索命中分数与 Python `_compute_score` 参考值（误差 ~1e-15 量级）。
4. 回滚：摘除 `AGF_RUST_SCORER_URL` 重启即回到纯 Python 打分路径；sidecar 停不停止都不影响
   主服务可用性。

> 未设 env 时，主服务保持纯 Python 打分路径（测试环境默认行为已由测试固化）。

## 7. 遗留与说明

- 本机 Windows 构建产物：`rust/agf-scorer/target/release/agf-scorer.exe`（target/ 已 gitignore，
  不入库）。
- 生产侧 crate 源码未留在仓库目录（在 `/tmp/agf-scorer`，target 已清）；如需在服务器重建，
  参考 `rust/README.md` 方式 B。
- top10 4/5 的排序边界差异见 §3.4；分数正确性已由 Rust 单测 + Python 一致性用例 + 生产实机
  打分三方对照确认。
- 基准为合成语料；生产真实语料的性能收益需主控接入后复测。

## 8. 实际生产接入与缺陷修复（2026-12-22 主控补记）

- **二进制路径冲突修复**：tracked 目录 `rust/agf-scorer/` 与生产旧二进制同名冲突；crate 在服务器 `rust/agf-scorer/` 构建后，二进制落到 `/opt/ai-girlfriend/rust/bin/agf-scorer`，`/etc/systemd/system/agf-scorer.service` 与仓库模板 `deploy/agf-scorer.service` 的 `ExecStart` 已改 `/opt/ai-girlfriend/rust/bin/agf-scorer`；`.gitignore` 增 `rust/bin/`，`rust/README.md` 同步。
- **404 回退根因**：适配层原把 `AGF_RUST_SCORER_URL` 根地址直接当 endpoint POST → sidecar 返回 404 → `rust_calls=1, rust_fallbacks=1, rust_errors=1`，实际退回 Python 打分。修复：`shisi/knowledge/rust_scorer.py` 新增 `_score_url()`：配置为根地址自动补 `/bm25/score`，已带 `/bm25/score` 原样使用；生产 `.env` 同时把 `AGF_RUST_SCORER_URL` 设为 `http://127.0.0.1:8766/bm25/score`（对旧代码/新代码均有效）；`tests/app_v1/test_rust_scorer.py` 断言实际 POST URL。
- **修复后生产实测**：加载生产 `.env` 直接 `BM25Retriever(use_rust=True).search("昆明天气")` → scores `[('a',0.797457),('b',0.202091)]`，Python 路径结果完全相同；`rust_stats={'rust_calls': 1, 'rust_fallbacks': 0, 'rust_errors': 0}`；主服务 `/api/app/v1/health` 返回 `{"ok":true,"version":"2.0.0",...}`。
- **诚实保留**：§4 的 2000 docs 合成基准仍是旧数据（Rust 回环 HTTP 端到端未快于 Python 循环）；本次修复后未重跑同口径基准，不据此宣称性能收益。
