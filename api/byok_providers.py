"""用户级 BYOK 供应商目录与配置规范化。

用户 `User.llm_config` 只存当前账号自己的 LLM 配置，隔离于全局 overlay。
存储形状（单供应商）：

```json
{
  "provider": "<后端 provider：deepseek/zhipu/agnes/xunfei/baidu/custom>",
  "provider_key": "<目录 key：openai/kimi/...>",
  "api_key": "<明文密钥，仅库内存储，绝不回显>",
  "api_base": "<OpenAI 兼容端点>",
  "model": "<模型名>"
}
```

`llm_provider.get_user_llm` 直接消费 `provider/api_key/api_base/model` 字段；
`provider_key` 仅供设置页回显选中项。
"""

from __future__ import annotations

from typing import Any

# 目录顺序即设置页芯片顺序。backend 映射到 `llm_provider._build_backend` 可构造的 provider。
PRESET_PROVIDERS: list[dict[str, str]] = [
    {
        "key": "deepseek",
        "name": "DeepSeek",
        "backend": "deepseek",
        "default_base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
    },
    {
        "key": "zhipu",
        "name": "智谱AI",
        "backend": "zhipu",
        "default_base_url": "https://open.bigmodel.cn/api/paas/v4",
        "default_model": "glm-4.5-flash",
    },
    {
        "key": "agnes",
        "name": "Agnes AI",
        "backend": "agnes",
        "default_base_url": "https://apihub.agnes-ai.com/v1",
        "default_model": "agnes-3.0-flash",
    },
    {
        "key": "xunfei",
        "name": "讯飞星火",
        "backend": "xunfei",
        "default_base_url": "https://spark-api-open.xf-yun.com/v1",
        "default_model": "spark-lite",
    },
    {
        "key": "baidu",
        "name": "百度千帆",
        "backend": "baidu",
        "default_base_url": "https://aip.baidubce.com/rpc/2.0/ai_custom/v1/wenxinworkshop/chat",
        "default_model": "ernie-speed-128k",
    },
    {
        "key": "openai",
        "name": "OpenAI",
        "backend": "custom",
        "default_base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o-mini",
    },
    {
        "key": "claude",
        "name": "Claude",
        "backend": "custom",
        "default_base_url": "https://api.anthropic.com/v1",
        "default_model": "claude-3-5-sonnet-latest",
    },
    {
        "key": "gemini",
        "name": "Gemini",
        "backend": "custom",
        "default_base_url": "https://generativelanguage.googleapis.com/v1",
        "default_model": "gemini-1.5-flash",
    },
    {
        "key": "openrouter",
        "name": "OpenRouter",
        "backend": "custom",
        "default_base_url": "https://openrouter.ai/api/v1",
        "default_model": "openai/gpt-4o-mini",
    },
    {
        "key": "kimi",
        "name": "Kimi",
        "backend": "custom",
        "default_base_url": "https://api.moonshot.cn/v1",
        "default_model": "moonshot-v1-8k",
    },
    {
        "key": "qwen",
        "name": "通义千问",
        "backend": "custom",
        "default_base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "default_model": "qwen-plus",
    },
    {
        "key": "minimax",
        "name": "MiniMax",
        "backend": "custom",
        "default_base_url": "https://api.minimax.chat/v1",
        "default_model": "abab6.5s-chat",
    },
    {
        "key": "siliconflow",
        "name": "硅基流动",
        "backend": "custom",
        "default_base_url": "https://api.siliconflow.cn/v1",
        "default_model": "Qwen/Qwen2.5-7B-Instruct",
    },
]

_BY_KEY = {p["key"]: p for p in PRESET_PROVIDERS}


def provider_by_key(key: str | None) -> dict[str, str] | None:
    if not key:
        return None
    return _BY_KEY.get(key.strip().lower())


def build_user_config(
    preset: dict[str, str],
    *,
    api_key: str | None,
    base_url: str | None,
    model: str | None,
    existing: dict[str, Any] | None,
) -> dict[str, Any]:
    """把表单字段规范化为库内存储配置；留空字段沿用既有值 / 目录默认值。"""
    existing = existing if isinstance(existing, dict) else {}
    secret = (api_key or "").strip()
    if not secret:
        secret = str(existing.get("api_key") or "")
    cfg_base = (base_url or "").strip().rstrip("/") or str(
        existing.get("api_base") or preset["default_base_url"]
    )
    cfg_model = (model or "").strip() or str(
        existing.get("model") or preset["default_model"]
    )
    return {
        "provider": preset["backend"],
        "provider_key": preset["key"],
        "api_key": secret,
        "api_base": cfg_base,
        "model": cfg_model,
    }


def masked_entry(cfg: dict[str, Any] | None) -> dict[str, Any]:
    """设置页回显：密钥恒不回显明文，只给 has_key。"""
    cfg = cfg if isinstance(cfg, dict) else {}
    preset = provider_by_key(cfg.get("provider_key"))
    key = cfg.get("provider_key") or (preset["key"] if preset else "custom")
    name = preset["name"] if preset else str(cfg.get("provider") or "custom")
    return {
        "key": str(key),
        "name": name,
        "model": str(cfg.get("model") or ""),
        "api_base": str(cfg.get("api_base") or ""),
        "enabled": True,
        "is_special": False,
        "is_preset": preset is not None,
        "has_key": bool(str(cfg.get("api_key") or "").strip()),
        "api_key": "",
    }
