//! agf-scorer — BM25 打分 sidecar。
//!
//! 公式严格对齐 Python `shisi/knowledge/retriever.py::BM25Retriever._compute_score`：
//!
//! ```text
//! 对每个查询词 q（缺词跳过）：
//!   tf         = 文档内 q 的频次
//!   idf        = idf.get(q, 1.0)
//!   numerator  = tf * (k1 + 1)
//!   denominator= tf + k1 * (1 - b + b * doc_len / avg_doc_len)
//!   score     += idf * numerator / max(denominator, 0.001)
//! 空 tf 或 avg_doc_len == 0 时返回 0。
//! ```
//!
//! 环境变量：
//! - `AGF_SCORER_BIND`：监听地址，默认 `127.0.0.1:8766`
//!   （8765 在生产是主服务 WebSocket 通道，不可占用）。
//! - `AGF_SCORER_TOKEN`：可选 Bearer 鉴权；不设则本地无鉴权。

use axum::{
    http::HeaderMap,
    routing::{get, post},
    Json, Router,
};
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::env;
use std::net::SocketAddr;
use std::sync::OnceLock;

const VERSION: &str = "0.1.0";

static TOKEN: OnceLock<Option<String>> = OnceLock::new();

#[derive(Debug, Deserialize)]
struct ScoreDoc {
    id: usize,
    /// 文档词项总数（Counter.total()），对应 Python `doc_len`。
    len: usize,
    tf: HashMap<String, f64>,
}

#[derive(Debug, Deserialize)]
struct ScoreRequest {
    k1: f64,
    b: f64,
    avg_doc_len: f64,
    idf: HashMap<String, f64>,
    /// `(词, q_count)` 列表；q_count 在 BM25 公式中不参与计算（与 Python 一致）。
    query: Vec<(String, f64)>,
    docs: Vec<ScoreDoc>,
}

#[derive(Debug, Serialize, PartialEq)]
struct ScoreEntry {
    id: usize,
    score: f64,
}

#[derive(Debug, Serialize)]
struct ScoreResponse {
    scores: Vec<ScoreEntry>,
}

#[derive(Debug, Serialize)]
struct HealthResponse {
    ok: bool,
    service: &'static str,
    version: &'static str,
}

/// 单篇文档 BM25 评分，对齐 Python `BM25Retriever._compute_score`。
fn bm25_score(
    k1: f64,
    b: f64,
    avg_doc_len: f64,
    idf: &HashMap<String, f64>,
    query: &[(String, f64)],
    doc_len: usize,
    tf: &HashMap<String, f64>,
) -> f64 {
    if tf.is_empty() || avg_doc_len == 0.0 {
        return 0.0;
    }
    let doc_len_f = doc_len as f64;
    let mut score = 0.0;
    for (q, _q_count) in query {
        let Some(&term_freq) = tf.get(q) else {
            continue;
        };
        let idf_val = idf.get(q).copied().unwrap_or(1.0);
        let numerator = term_freq * (k1 + 1.0);
        let denominator = term_freq + k1 * (1.0 - b + b * doc_len_f / avg_doc_len);
        let denom = denominator.max(0.001);
        score += idf_val * numerator / denom;
    }
    score
}

fn check_token(headers: &HeaderMap) -> bool {
    match TOKEN.get().and_then(|t| t.as_ref()) {
        Some(expected) => {
            let prefix = format!("Bearer {expected}");
            headers
                .get(axum::http::header::AUTHORIZATION)
                .and_then(|v| v.to_str().ok())
                .map(|s| s == prefix)
                .unwrap_or(false)
        }
        None => true,
    }
}

async fn health() -> Json<HealthResponse> {
    Json(HealthResponse {
        ok: true,
        service: "agf-scorer",
        version: VERSION,
    })
}

async fn score(
    headers: HeaderMap,
    Json(req): Json<ScoreRequest>,
) -> Result<Json<ScoreResponse>, axum::http::StatusCode> {
    if !check_token(&headers) {
        return Err(axum::http::StatusCode::UNAUTHORIZED);
    }
    let mut entries: Vec<ScoreEntry> = req
        .docs
        .iter()
        .map(|doc| {
            let score = bm25_score(
                req.k1,
                req.b,
                req.avg_doc_len,
                &req.idf,
                &req.query,
                doc.len,
                &doc.tf,
            );
            ScoreEntry { id: doc.id, score }
        })
        .collect();
    // 按 score 降序；同分按 id 升序稳定排序。
    entries.sort_by(|a, b| {
        b.score
            .partial_cmp(&a.score)
            .unwrap_or(std::cmp::Ordering::Equal)
            .then(a.id.cmp(&b.id))
    });
    Ok(Json(ScoreResponse { scores: entries }))
}

async fn shutdown_signal() {
    tokio::signal::ctrl_c().await.ok();
    #[cfg(unix)]
    {
        if let Ok(mut sig) = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate())
        {
            sig.recv().await;
        }
    }
}

#[tokio::main]
async fn main() {
    let bind = env::var("AGF_SCORER_BIND").unwrap_or_else(|_| "127.0.0.1:8766".to_string());
    let token = env::var("AGF_SCORER_TOKEN").ok();
    let _ = TOKEN.set(token);

    let addr: SocketAddr = bind
        .parse()
        .unwrap_or_else(|_| panic!("invalid AGF_SCORER_BIND: {bind}"));

    let app = Router::new()
        .route("/health", get(health))
        .route("/bm25/score", post(score));

    let listener = tokio::net::TcpListener::bind(addr)
        .await
        .unwrap_or_else(|_| panic!("failed to bind {addr}"));
    eprintln!("agf-scorer {VERSION} listening on {addr}");

    axum::serve(listener, app)
        .with_graceful_shutdown(shutdown_signal())
        .await
        .expect("serve failed");
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 与 Python `BM25Retriever._compute_score` 逐行等价的参考实现，用于数值对照。
    fn py_reference(
        k1: f64,
        b: f64,
        avg_doc_len: f64,
        idf: &HashMap<String, f64>,
        query: &[(String, f64)],
        doc_len: usize,
        tf: &HashMap<String, f64>,
    ) -> f64 {
        if tf.is_empty() || avg_doc_len == 0.0 {
            return 0.0;
        }
        let doc_len_f = doc_len as f64;
        let mut score = 0.0;
        for (q, _) in query {
            let Some(&term_freq) = tf.get(q) else {
                continue;
            };
            let idf_val = idf.get(q).copied().unwrap_or(1.0);
            let numerator = term_freq * (k1 + 1.0);
            let denominator = term_freq + k1 * (1.0 - b + b * doc_len_f / avg_doc_len);
            let score_part = idf_val * numerator / denominator.max(0.001);
            score += score_part;
        }
        score
    }

    fn sample_request() -> ScoreRequest {
        let mut idf = HashMap::new();
        idf.insert("猫".to_string(), 1.234);
        ScoreRequest {
            k1: 1.5,
            b: 0.75,
            avg_doc_len: 10.0,
            idf,
            query: vec![("猫".to_string(), 1.0)],
            docs: vec![],
        }
    }

    #[test]
    fn score_matches_python_reference() {
        let req = sample_request();
        // 文档 0：len=10, tf={"猫":2}
        // denominator = 2 + 1.5*(1-0.75+0.75*10/10) = 3.5
        // numerator   = 2*(1.5+1) = 5.0
        // score      = 1.234*5.0/3.5 = 1.7628571428571428
        let tf0: HashMap<String, f64> = [("猫".to_string(), 2.0)].into_iter().collect();
        let score0 = bm25_score(
            req.k1,
            req.b,
            req.avg_doc_len,
            &req.idf,
            &req.query,
            10,
            &tf0,
        );
        let expected0 = 1.234 * 5.0 / 3.5;
        assert!((score0 - expected0).abs() < 1e-9, "score0={score0} expected={expected0}");
        assert!(
            (score0 - py_reference(req.k1, req.b, req.avg_doc_len, &req.idf, &req.query, 10, &tf0))
                .abs()
                < 1e-12
        );

        // 文档 1：len=5, tf={"猫":1}
        // denominator = 1 + 1.5*(0.25+0.75*5/10) = 1.9375
        // numerator   = 2.5
        // score      = 1.234*2.5/1.9375 = 1.592258064516129
        let tf1: HashMap<String, f64> = [("猫".to_string(), 1.0)].into_iter().collect();
        let score1 = bm25_score(
            req.k1,
            req.b,
            req.avg_doc_len,
            &req.idf,
            &req.query,
            5,
            &tf1,
        );
        let expected1 = 1.234 * 2.5 / 1.9375;
        assert!((score1 - expected1).abs() < 1e-9, "score1={score1} expected={expected1}");
        assert!(
            (score1 - py_reference(req.k1, req.b, req.avg_doc_len, &req.idf, &req.query, 5, &tf1))
                .abs()
                < 1e-12
        );
    }

    #[test]
    fn missing_term_skipped_and_guards_zero_avg() {
        let req = sample_request();
        let tf: HashMap<String, f64> = [("狗".to_string(), 3.0)].into_iter().collect();
        // 查询词「猫」不在文档 tf 中 → 跳过 → 0。
        assert_eq!(
            bm25_score(req.k1, req.b, req.avg_doc_len, &req.idf, &req.query, 10, &tf),
            0.0
        );
        // avg_doc_len == 0 → 0（对齐 Python `not self._avg_doc_len`）。
        assert_eq!(
            bm25_score(req.k1, req.b, 0.0, &req.idf, &req.query, 10, &tf),
            0.0
        );
        // 空 tf → 0。
        let empty: HashMap<String, f64> = HashMap::new();
        assert_eq!(
            bm25_score(req.k1, req.b, req.avg_doc_len, &req.idf, &req.query, 0, &empty),
            0.0
        );
    }

    #[test]
    fn idf_defaults_to_one_when_absent() {
        let mut idf = HashMap::new();
        idf.insert("猫".to_string(), 1.234);
        let query = vec![("虎".to_string(), 1.0)];
        let tf: HashMap<String, f64> = [("虎".to_string(), 2.0)].into_iter().collect();
        // 缺 idf 时取 1.0；公式同文档 0 结构。
        let score = bm25_score(1.5, 0.75, 10.0, &idf, &query, 10, &tf);
        let expected = 1.0 * 5.0 / 3.5;
        assert!((score - expected).abs() < 1e-12);
    }

    #[test]
    fn sorting_is_score_desc_tie_id_asc() {
        let mut idf = HashMap::new();
        idf.insert("猫".to_string(), 1.0);
        let query = vec![("猫".to_string(), 1.0)];
        let docs = vec![
            ScoreDoc { id: 2, len: 10, tf: [("猫".to_string(), 2.0)].into_iter().collect() },
            ScoreDoc { id: 0, len: 10, tf: [("猫".to_string(), 1.0)].into_iter().collect() },
            ScoreDoc { id: 1, len: 10, tf: [("猫".to_string(), 1.0)].into_iter().collect() },
        ];
        let mut entries: Vec<ScoreEntry> = docs
            .iter()
            .map(|doc| ScoreEntry {
                id: doc.id,
                score: bm25_score(1.5, 0.75, 10.0, &idf, &query, doc.len, &doc.tf),
            })
            .collect();
        entries.sort_by(|a, b| {
            b.score
                .partial_cmp(&a.score)
                .unwrap_or(std::cmp::Ordering::Equal)
                .then(a.id.cmp(&b.id))
        });
        let order: Vec<usize> = entries.iter().map(|e| e.id).collect();
        assert_eq!(order, vec![2, 0, 1]);
    }
}
