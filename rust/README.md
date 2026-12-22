# agf-scorer（Rust BM25 sidecar）

为 `shisi/knowledge/retriever.py::BM25Retriever` 提供 Rust 实现的 BM25 打分 HTTP 服务。
公式与 Python `_compute_score` 逐行对齐；sidecar 不可用时 Python 侧自动回退循环打分。

## 端点

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/health` | `{"ok":true,"service":"agf-scorer","version":"0.1.0"}` |
| POST | `/bm25/score` | 批量 BM25 打分，返回按 score 降序、同分 id 升序的 `scores` |

请求体：

```json
{
  "k1": 1.5,
  "b": 0.75,
  "avg_doc_len": 12.0,
  "idf": {"词": 1.2},
  "query": [["词", 1]],
  "docs": [{"id": 0, "len": 10, "tf": {"词": 2}}]
}
```

响应体：`{"scores": [{"id": 0, "score": 1.23}]}`。

## 环境变量

- `AGF_SCORER_BIND`：监听地址，默认 `127.0.0.1:8766`。
  > 生产 `127.0.0.1:8765` 是主服务 WebSocket 推送通道（`api/websocket_server.py`，nginx
  > 反代 `/ws/`），sidecar 不得占用。
- `AGF_SCORER_TOKEN`：可选 Bearer 鉴权；设置后请求须带
  `Authorization: Bearer <token>`。

## 本地构建与测试

```powershell
cd rust/agf-scorer
cargo test --release          # 公式对照单测（含 Python 参考值硬编码用例）
cargo build --release         # 产物 target/release/agf-scorer.exe
```

## 部署到生产（Linux x86_64）

二进制路径（生产）：`/opt/ai-girlfriend/rust/bin/agf-scorer`
systemd unit：`/etc/systemd/system/agf-scorer.service`（仓库内模板 `deploy/agf-scorer.service`）。

### 方式 A：本机交叉编译后上传

```powershell
# 一次性安装 Linux 目标（musl 静态链接，不依赖服务器 glibc）
rustup target add x86_64-unknown-linux-musl
cargo build --release --target x86_64-unknown-linux-musl

# 上传二进制与 unit
scp rust/agf-scorer/target/x86_64-unknown-linux-musl/release/agf-scorer `
    agf-prod:/opt/ai-girlfriend/rust/bin/agf-scorer
scp deploy/agf-scorer.service agf-prod:/etc/systemd/system/agf-scorer.service
```

### 方式 B：服务器上直接构建（需 Rust 工具链）

```bash
cd /opt/ai-girlfriend/rust/bin/agf-scorer
cargo build --release
mkdir -p /opt/ai-girlfriend/rust/bin && cp target/release/agf-scorer /opt/ai-girlfriend/rust/bin/agf-scorer
```

### 启用并验证

```bash
systemctl daemon-reload
systemctl enable --now agf-scorer
systemctl status agf-scorer --no-pager
curl -s http://127.0.0.1:8766/health
curl -s -X POST http://127.0.0.1:8766/bm25/score \
  -H 'Content-Type: application/json' \
  -d '{"k1":1.5,"b":0.75,"avg_doc_len":10.0,"idf":{"猫":1.234},"query":[["猫",1]],"docs":[{"id":0,"len":10,"tf":{"猫":2}}]}'
```

> 主服务接入（由主控完成）：在主服务环境设
> `AGF_RUST_SCORER_URL=http://127.0.0.1:8766` 后重启 `ai-girlfriend`；
> 未设置时主服务保持纯 Python 打分路径。

