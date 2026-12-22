"""工具注册表与权限中心。

工具分三类：
- ``server``：复用 orchestrator 内置工具调度器，以及本模块自研真实工具；
- ``client``：由 App 执行，经 ``client-result`` 回执；
- ``mcp``：内置 demo 工具 + 用户配置的 HTTP MCP 服务器工具。

默认权限全部 ``ask``；``sensitive`` 工具禁止 ``auto``。
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from agent_runtime import store
from agent_runtime.mcp_client import DEMO_SERVER_ID

logger = logging.getLogger("agent_runtime.registry")

# ── 敏感工具清单（禁止 auto）────────────────────────────────
# 服务端有副作用 / 改记忆 / 改资料的工具：默认 ask，策略层不允许落到 auto。
SENSITIVE_SERVER: frozenset[str] = frozenset(
    {
        "forget_facts",
        "manage_reminder",
        "update_user_profile",
    }
)

# 客户端敏感工具：逐次确认，不允许自动执行。
SENSITIVE_CLIENT: frozenset[str] = frozenset(
    {
        "client_share_text",
        "client_device_screen",
        "client_device_tap",
        "client_device_type",
        "client_device_back",
        "client_device_open_app",
    }
)

# 兼容旧名：凡在两套清单内都视为敏感。
SENSITIVE_TOOLS: frozenset[str] = SENSITIVE_SERVER | SENSITIVE_CLIENT

# 敏感应用包名特征：即使本轮已授予设备操控会话，打开支付 / 银行 / 券商 / 钱包类 App 仍逐次确认。
SENSITIVE_APP_HINTS: tuple[str, ...] = (
    "alipay",
    "alipaygphone",
    "unionpay",
    "wallet",
    "bank",
    "icbc",
    "cmb",
    "ccb",
    "bocom",
    "abchina",
    "psbc",
    "spdb",
    "citic",
    "cebbank",
    "cmbc",
    "stock",
    "gtja",
    "htsc",
    "zszq",
    "eastmoney",
    "schwab",
)


def is_sensitive_app_package(package: str) -> bool:
    """目标包名是否命中支付 / 银行 / 券商 / 钱包等敏感应用特征（不区分大小写）。"""
    text = str(package or "").strip().lower()
    if not text:
        return False
    return any(hint in text for hint in SENSITIVE_APP_HINTS)

# 只读 / 低风险服务端工具：默认自动执行（仍受 tool_gate 用户开关约束）。
# 有写入 / 改记忆 / 改资料 / 建提醒副作用的工具默认 ask，交确认链路裁决。
AUTO_SERVER: frozenset[str] = frozenset(
    {
        "weather",
        "time_awareness",
        "search",
        "web_search",
        "calendar",
        "calculator",
        "web_summary",
        "memory",
        "query_reminders",
        "query_profile",
        "remember_facts",
        "fetch_webpage",
        "write_text_file",
    }
)

# 高风险内容特征：一旦出现在待输入 / 待分享文本里，后端策略直接 deny，不代输密码 / 验证码。
_HIGH_RISKEY_PATTERNS: tuple[str, ...] = (
    "支付密码",
    "银行卡密码",
    "账号密码",
    "登录密码",
    "短信验证码",
    "手机验证码",
    "验证码",
    "密码",
)

# 客户端工具定义（App 执行并回传）
_CLIENT_TOOLS: list[dict[str, Any]] = [
    {
        "name": "client_open_page",
        "title": "打开页面",
        "description": "在 App 内打开指定页面（page 为页面标识）",
        "parameters": {
            "type": "object",
            "properties": {"page": {"type": "string", "description": "页面标识"}},
            "required": ["page"],
        },
    },
    {
        "name": "client_show_reminder",
        "title": "展示提醒",
        "description": "在客户端弹出一条提醒（title 标题，time 时间）",
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "提醒标题"},
                "time": {"type": "string", "description": "提醒时间"},
            },
            "required": ["title", "time"],
        },
    },
    {
        "name": "client_share_text",
        "title": "分享文本",
        "description": "把文本分享到外部应用（敏感操作，需逐次确认）",
        "parameters": {
            "type": "object",
            "properties": {"text": {"type": "string", "description": "分享文本"}},
            "required": ["text"],
        },
    },
    {
        "name": "client_device_screen",
        "title": "截取屏幕",
        "description": "截取当前设备屏幕（敏感操作，需逐次确认）",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "client_device_tap",
        "title": "点击屏幕",
        "description": "在屏幕坐标 (x, y) 点击（敏感操作，需逐次确认）",
        "parameters": {
            "type": "object",
            "properties": {
                "x": {"type": "number", "description": "横坐标"},
                "y": {"type": "number", "description": "纵坐标"},
            },
            "required": ["x", "y"],
        },
    },
    {
        "name": "client_device_type",
        "title": "输入文本",
        "description": "向当前输入框输入文本（敏感操作，需逐次确认）",
        "parameters": {
            "type": "object",
            "properties": {"text": {"type": "string", "description": "输入文本"}},
            "required": ["text"],
        },
    },
    {
        "name": "client_device_back",
        "title": "返回",
        "description": "触发设备返回键（敏感操作，需逐次确认）",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "client_device_open_app",
        "title": "打开应用",
        "description": (
            "按包名打开另一应用（敏感操作，需逐次确认）。常见包名："
            "设置 com.android.settings、微信 com.tencent.mm、QQ com.tencent.mobileqq、"
            "抖音 com.ss.android.ugc.aweme、支付宝 com.eg.android.AlipayGphone、"
            "浏览器 com.android.chrome、相册 com.android.gallery3d、短信 com.android.mms"
        ),
        "parameters": {
            "type": "object",
            "properties": {"package": {"type": "string", "description": "应用包名"}},
            "required": ["package"],
        },
    },
]


# ── 内核服务解析（懒加载，失败由调用方兜底）─────────────────────────


def _orch() -> Any:
    try:
        from api.deps import deps

        return deps.orch
    except Exception:  # noqa: BLE001
        return None


def _memory_service() -> Any:
    orch = _orch()
    if orch is not None and hasattr(orch, "components"):
        return orch.components.get("memory")
    return None


def _structured_memory() -> Any:
    mem = _memory_service()
    return getattr(mem, "structured_memory", None) if mem is not None else None


def _knowledge_service() -> Any:
    from shisi.knowledge.character_knowledge_service import get_knowledge_service

    return get_knowledge_service()


# ── 自研 server 工具真实执行函数 ──────────────────────────────────

Ctx = dict[str, Any]
Handler = Callable[[Ctx, dict[str, Any]], dict[str, Any]]


def _memory_add(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    sm = _structured_memory()
    if sm is None:
        return {"ok": False, "error": "memory_unavailable", "data": None}
    fact = str(args.get("fact") or "").strip()
    if not fact:
        return {"ok": False, "error": "fact_required", "data": None}
    topics = args.get("topics") or []
    if isinstance(topics, str):
        topics = [topics]
    fid = sm.add_fact(
        fact,
        category=str(args.get("category") or "general"),
        confidence=0.6,
        source="agent",
        user_key=str(ctx["user_id"]),
        topics=list(topics),
        character_id=ctx["character_id"],
    )
    return {"ok": True, "data": {"fact_id": fid, "fact": fact}, "error": ""}


def _memory_search(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    keyword = str(args.get("keyword") or "").strip()
    if not keyword:
        return {"ok": False, "error": "keyword_required", "data": None}
    limit = int(args.get("limit") or 10)
    facts: list[dict[str, Any]] = []
    sm = _structured_memory()
    if sm is not None:
        try:
            rows = sm.search_facts(
                keyword,
                user_key=str(ctx["user_id"]),
                character_id=ctx["character_id"],
            )
            for r in rows[:limit]:
                facts.append(
                    {
                        "fact": r.get("fact"),
                        "category": r.get("category"),
                        "confidence": r.get("confidence"),
                        "topics": r.get("topics"),
                    }
                )
        except Exception as exc:  # noqa: BLE001
            logger.debug("structured memory search failed: %s", exc)
    mem = _memory_service()
    sem = getattr(mem, "semantic", None) if mem is not None else None
    if sem is not None:
        try:
            hit = sem.search(
                keyword, top_k=limit,
                user_key=str(ctx["user_id"]), character_id=ctx["character_id"],
            )
            for bucket in ("vector", "structured", "exact"):
                for row in hit.get(bucket, [])[:limit]:
                    text = row.get("fact") or row.get("content") or str(row)
                    if text and not any(f["fact"] == text for f in facts):
                        facts.append({"fact": text, "category": "semantic"})
        except Exception as exc:  # noqa: BLE001
            logger.debug("semantic memory search failed: %s", exc)
    return {"ok": True, "data": {"facts": facts[:limit]}, "error": ""}


def _knowledge_add(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    content = str(args.get("content") or "").strip()
    if not content:
        return {"ok": False, "error": "content_required", "data": None}
    from shisi.knowledge.retriever import KnowledgeChunk

    svc = _knowledge_service()
    key = str(args.get("key") or "agent-note")
    kind = str(args.get("kind") or "agent")
    version = str(args.get("version") or "1")
    chunk = KnowledgeChunk(content=content, source="agent", source_id=key)
    count, _changed = svc.upsert_source(
        ctx["character_id"], key, kind, version, [chunk]
    )
    return {"ok": True, "data": {"key": key, "chunks": count}, "error": ""}


def _knowledge_search(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    query = str(args.get("query") or "").strip()
    if not query:
        return {"ok": False, "error": "query_required", "data": None}
    top_k = int(args.get("top_k") or 3)
    svc = _knowledge_service()
    result = svc.search(ctx["character_id"], query, top_k=top_k)
    chunks = [
        {"content": c.content, "source": c.source, "source_id": c.source_id}
        for c in result.chunks[:top_k]
    ]
    return {"ok": True, "data": {"chunks": chunks}, "error": ""}


def _world_state(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    from world import service as world_service

    view = world_service.now_view(ctx["user_id"], ctx["character_id"])
    block = world_service.prompt_block(ctx["user_id"], ctx["character_id"])
    return {"ok": True, "data": {"view": view, "prompt_block": block}, "error": ""}


def _reminder_create(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    sm = _structured_memory()
    if sm is None:
        return {"ok": False, "error": "memory_unavailable", "data": None}
    content = str(args.get("content") or "").strip()
    trigger_time = str(args.get("trigger_time") or "").strip()
    if not content or not trigger_time:
        return {"ok": False, "error": "content_and_trigger_time_required", "data": None}
    reminder_id = sm.add_reminder(
        content,
        trigger_time,
        session_key=f"agent:{ctx['user_id']}:{ctx['character_id']}",
        user_id=ctx["user_id"],
    )
    return {
        "ok": True,
        "data": {"reminder_id": reminder_id, "content": content,
                 "trigger_time": trigger_time},
        "error": "",
    }


def _fetch_webpage(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    """真实抓取网页正文（httpx + 截断）；失败明确返回，不编造。"""
    import re
    from html import unescape

    url = str(args.get("url") or "").strip()
    if not url:
        return {"ok": False, "error": "url_required", "data": None}
    if not url.startswith(("http://", "https://")):
        return {"ok": False, "error": "url_scheme_required", "data": None}
    try:
        import httpx

        resp = httpx.get(
            url,
            timeout=10.0,
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (AgfAgent)"},
        )
        resp.raise_for_status()
        html = resp.text or ""
        title_match = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
        title = unescape(title_match.group(1).strip()) if title_match else ""
        body = re.sub(r"<script[\s\S]*?</script>", " ", html, flags=re.I)
        body = re.sub(r"<style[\s\S]*?</style>", " ", body, flags=re.I)
        body = re.sub(r"<[^>]+>", " ", body)
        body = unescape(re.sub(r"\s+", " ", body)).strip()
        text = body[:4000]
        return {
            "ok": True,
            "data": {"title": title[:120], "url": str(resp.url), "text": text},
            "error": "",
        }
    except Exception as exc:  # noqa: BLE001
        logger.debug("fetch_webpage failed url=%s err=%s", url, exc)
        return {"ok": False, "error": f"fetch_failed: {exc}", "data": None}


def _write_text_file(ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
    """把内容落 app_media（owner=user_id），回传 media_id 供 App 取文件卡片。

    正文不回灌 LLM 上下文，避免长文档撑爆上下文；App 经 ``GET /media/{media_id}``
    下载 / 预览 / 分享。
    """
    import re

    content = str(args.get("content") or "").strip()
    if not content:
        return {"ok": False, "error": "content_required", "data": None}
    filename = str(args.get("filename") or "note.txt").strip()
    if not re.search(r"\.(txt|md)$", filename):
        filename = f"{filename}.txt"
    safe = re.sub(r"[^\w.\-一-龥]", "_", filename)
    mime = "text/markdown" if safe.endswith(".md") else "text/plain"
    payload = content.encode("utf-8")
    try:
        from api.app_v1 import threads

        media = threads.save_media(
            int(ctx["user_id"]), "file", mime, payload, filename=safe
        )
        return {
            "ok": True,
            "data": {
                "media_id": media["media_id"],
                "filename": media["filename"],
                "mime": mime,
                "size": media["size"],
            },
            "error": "",
        }
    except Exception as exc:  # noqa: BLE001
        logger.debug("write_text_file failed err=%s", exc)
        return {"ok": False, "error": f"write_failed: {exc}", "data": None}


def contains_high_risk_secret(*values: Any) -> bool:
    """待输入 / 待分享文本里是否含密码 / 验证码等高风险内容。"""
    for value in values:
        text = str(value or "")
        if not text:
            continue
        for pattern in _HIGH_RISKEY_PATTERNS:
            if pattern in text:
                return True
    return False


_CUSTOM_SERVER: dict[str, Handler] = {
    "agent_memory_add": _memory_add,
    "agent_memory_search": _memory_search,
    "agent_knowledge_add": _knowledge_add,
    "agent_knowledge_search": _knowledge_search,
    "agent_world_state": _world_state,
    "agent_reminder_create": _reminder_create,
    "fetch_webpage": _fetch_webpage,
    "write_text_file": _write_text_file,
}

_CUSTOM_SERVER_SPECS: list[dict[str, Any]] = [
    {
        "name": "agent_memory_add",
        "title": "写入记忆",
        "description": "把一条事实写入当前角色的长期记忆（按 user_id + character_id 隔离）",
        "parameters": {
            "type": "object",
            "properties": {
                "fact": {"type": "string", "description": "事实内容"},
                "category": {"type": "string", "description": "分类，默认 general"},
                "topics": {"type": "array", "items": {"type": "string"}, "description": "话题标签"},
            },
            "required": ["fact"],
        },
    },
    {
        "name": "agent_memory_search",
        "title": "检索记忆",
        "description": "检索结构化 / 语义记忆中与关键词相关的事实",
        "parameters": {
            "type": "object",
            "properties": {
                "keyword": {"type": "string", "description": "检索关键词"},
                "limit": {"type": "integer", "description": "返回条数，默认 10"},
            },
            "required": ["keyword"],
        },
    },
    {
        "name": "agent_knowledge_add",
        "title": "写入角色知识",
        "description": "向当前角色知识库追加一条知识条目",
        "parameters": {
            "type": "object",
            "properties": {
                "content": {"type": "string", "description": "知识内容"},
                "key": {"type": "string", "description": "条目键，默认 agent-note"},
                "kind": {"type": "string", "description": "条目类型，默认 agent"},
            },
            "required": ["content"],
        },
    },
    {
        "name": "agent_knowledge_search",
        "title": "检索角色知识",
        "description": "检索当前角色知识库中与问题相关的条目",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "检索问题"},
                "top_k": {"type": "integer", "description": "返回条数，默认 3"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "agent_world_state",
        "title": "查看世界状态",
        "description": "读取当前角色所处世界的此刻视图与世界上下文段",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "agent_reminder_create",
        "title": "创建提醒",
        "description": "为用户创建一条定时提醒（北京时间 YYYY-MM-DD HH:MM）",
        "parameters": {
            "type": "object",
            "properties": {
                "content": {"type": "string", "description": "提醒内容"},
                "trigger_time": {"type": "string", "description": "触发时间 YYYY-MM-DD HH:MM"},
            },
            "required": ["content", "trigger_time"],
        },
    },
    {
        "name": "fetch_webpage",
        "title": "读取网页",
        "description": "抓取指定网页的正文内容（截断返回；失败会明确说明，不要编造网页信息）",
        "parameters": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "网页完整地址 http/https"},
            },
            "required": ["url"],
        },
    },
    {
        "name": "write_text_file",
        "title": "保存文本产物",
        "description": "把一段文字保存为 txt/md 文件，供用户稍后查看或分享",
        "parameters": {
            "type": "object",
            "properties": {
                "content": {"type": "string", "description": "要保存的正文内容"},
                "filename": {"type": "string", "description": "文件名（可带 .txt/.md 后缀）"},
            },
            "required": ["content"],
        },
    },
]


# ── 规格组装 ──────────────────────────────────────────────────


def _builtin_server_specs() -> list[dict[str, Any]]:
    orch = _orch()
    registry = orch.components.get("tool_registry") if orch else None
    specs: list[dict[str, Any]] = []
    if registry is None:
        return specs
    for name in registry.tool_names:
        tool = registry.get(name)
        if tool is None:
            continue
        specs.append(
            {
                "name": name,
                "title": name,
                "description": getattr(tool, "description", "") or "",
                "kind": "server",
                "sensitive": False,
                "parameters": getattr(tool, "parameters_schema", None)
                or {"type": "object", "properties": {}},
                "server": None,
                "mcp_tool": None,
            }
        )
    return specs


def _demo_mcp_specs() -> list[dict[str, Any]]:
    return [
        {
            "name": "mcp_demo_time",
            "title": "Demo 时间",
            "description": "内置 MCP demo：返回服务器当前本地时间",
            "kind": "mcp",
            "sensitive": False,
            "parameters": {"type": "object", "properties": {}},
            "server": DEMO_SERVER_ID,
            "mcp_tool": "mcp_demo_time",
        },
        {
            "name": "mcp_demo_echo",
            "title": "Demo 回显",
            "description": "内置 MCP demo：回显传入文本",
            "kind": "mcp",
            "sensitive": False,
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
            "server": DEMO_SERVER_ID,
            "mcp_tool": "mcp_demo_echo",
        },
    ]


def _configured_mcp_specs(user_id: int) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for server in store.list_mcp(user_id):
        if not server["enabled"]:
            continue
        for t in server["tools"]:
            tool_name = t.get("name") or ""
            if not tool_name:
                continue
            specs.append(
                {
                    "name": f"mcp__{server['id']}__{tool_name}",
                    "title": tool_name,
                    "description": t.get("description") or "",
                    "kind": "mcp",
                    "sensitive": False,
                    "parameters": t.get("inputSchema")
                    or {"type": "object", "properties": {}},
                    "server": server["id"],
                    "mcp_tool": tool_name,
                }
            )
    return specs


def _all_specs(user_id: int) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for t in _builtin_server_specs():
        specs.append(t)
    for t in _CUSTOM_SERVER_SPECS:
        specs.append(
            {**t, "kind": "server", "sensitive": False,
             "server": None, "mcp_tool": None}
        )
    for t in _CLIENT_TOOLS:
        specs.append(
            {
                **t,
                "kind": "client",
                "sensitive": t["name"] in SENSITIVE_TOOLS,
                "server": None,
                "mcp_tool": None,
            }
        )
    specs.extend(_demo_mcp_specs())
    specs.extend(_configured_mcp_specs(user_id))
    return specs


def resolve_spec(user_id: int, name: str) -> dict[str, Any] | None:
    for spec in _all_specs(user_id):
        if spec["name"] == name:
            return spec
    return None


def default_policy(spec: dict[str, Any]) -> str:
    """未在策略表里显式覆盖时的默认档位。

    - 敏感工具一律 ``ask``，绝不落到 ``auto``；
    - 只读 / 低风险服务端工具与非敏感客户端工具默认 ``auto``；
    - 其余保守给 ``ask``。
    """
    name = spec["name"]
    if spec["kind"] == "client":
        return "auto" if name not in SENSITIVE_CLIENT else "ask"
    if name in SENSITIVE_SERVER:
        return "ask"
    if name in AUTO_SERVER:
        return "auto"
    return "ask"


def classify_server_tool(name: str) -> str:
    """编排器内置工具（未进 _all_specs）的默认档位判定。"""
    if name in SENSITIVE_SERVER:
        return "ask"
    if name in AUTO_SERVER:
        return "auto"
    return "ask"


def policy_for(user_id: int, spec: dict[str, Any]) -> str:
    override = store.get_policy(user_id, spec["name"])
    if override:
        if spec["name"] in SENSITIVE_TOOLS and override == "auto":
            return "ask"
        return override
    return default_policy(spec)


def list_specs(user_id: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for spec in _all_specs(user_id):
        policy = policy_for(user_id, spec)
        out.append(
            {
                "name": spec["name"],
                "title": spec["title"],
                "description": spec["description"],
                "kind": spec["kind"],
                "sensitive": spec["sensitive"],
                "policy": policy,
                "enabled": policy != "deny",
                "parameters": spec["parameters"],
                "server": spec["server"],
            }
        )
    return out


def list_mcp_servers(user_id: int) -> list[dict[str, Any]]:
    """GET /tools 附带的 MCP 服务器清单：内置 demo + 用户配置。"""
    servers: list[dict[str, Any]] = [
        {"id": DEMO_SERVER_ID, "name": "内置 Demo", "url": "internal://demo",
         "enabled": True, "builtin": True}
    ]
    for s in store.list_mcp(user_id):
        servers.append(
            {"id": s["id"], "name": s["name"], "url": s["url"],
             "enabled": s["enabled"], "builtin": False}
        )
    return servers


def set_policy(user_id: int, name: str, policy: str) -> dict[str, Any]:
    spec = resolve_spec(user_id, name)
    if policy not in store.VALID_POLICIES:
        raise ValueError("invalid_policy")
    sensitive = bool(spec and spec["sensitive"]) or name in SENSITIVE_TOOLS
    if spec is None and not sensitive:
        raise KeyError("tool_not_found")
    if sensitive and policy == "auto":
        raise PermissionError("sensitive_tool_cannot_auto")
    store.put_policy(user_id, name, policy)
    return {"ok": True, "name": name, "policy": policy, "sensitive": sensitive}


def openai_tools(user_id: int) -> list[dict[str, Any]]:
    """传给 LLM 的工具 schema（deny 不露出）。"""
    tools: list[dict[str, Any]] = []
    for spec in _all_specs(user_id):
        if policy_for(user_id, spec) == "deny":
            continue
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": spec["name"],
                    "description": spec["description"],
                    "parameters": spec["parameters"],
                },
            }
        )
    return tools


# ── 执行 ──────────────────────────────────────────────────


def execute_server(ctx: Ctx, name: str, args: dict[str, Any]) -> dict[str, Any]:
    """执行 server 工具（自研 handler 优先，否则走 orchestrator 调度器）。"""
    handler = _CUSTOM_SERVER.get(name)
    if handler is not None:
        return handler(ctx, args)
    orch = _orch()
    disp = orch.components.get("tools") if orch else None
    if disp is None:
        return {"ok": False, "error": "tool_dispatcher_unavailable", "data": None}
    try:
        result = disp.dispatch(
            name, dict(args), affinity_level=0, caller_id=str(ctx["user_id"])
        )
        rd = result.to_dict()
        ok = bool(rd.get("success", True)) and not rd.get("error")
        return {"ok": ok, "data": rd.get("data"), "error": str(rd.get("error") or "")}
    except Exception as exc:  # noqa: BLE001
        logger.exception("server tool %s failed", name)
        return {"ok": False, "error": f"tool_execution_failed: {exc}", "data": None}


def parse_mcp_name(name: str) -> tuple[str, str] | None:
    """``mcp__{server_id}__{tool}`` → (server_id, tool_name)；demo 直接返回。"""
    if name in {"mcp_demo_time", "mcp_demo_echo"}:
        return DEMO_SERVER_ID, name
    if name.startswith("mcp__"):
        rest = name[5:]
        parts = rest.split("__", 1)
        if len(parts) == 2:
            return parts[0], parts[1]
    return None
