"""
多供应商网关 — 在多个 LLM 提供商之间按优先级链式 Fallback

工作方式:
  1. 按 fallback_chain 顺序依次尝试 provider
  2. 当前 provider 所有模型失败 → 切换到下一个 provider
  3. 所有 provider 都失败 → 返回错误信息

支持的 provider:
  - agnes:     Agnes AI（agnes-3.0-flash，OpenAI 兼容，首选）
  - nex:       Nex（nex-n2.6，OpenAI 兼容，第二备选；NEX_API_BASE/NEX_API_KEY 注入）
  - zhipu:     智谱AI
  - xunfei:    讯飞星火
  - baidu:     百度千帆
  - deepseek:  DeepSeek API
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import random
import time
from collections.abc import AsyncIterator
from contextlib import suppress
from typing import Any

from .llm_gateway import LLMGatewayV2, ProviderError
from .openai_compatible_provider import OpenAICompatibleProvider

# ═══════════════════════════════════════════════════════════════
#  同步入口的常驻事件循环（2026-09-19 性能修复）
#
#  问题：chat_sync 原用 `asyncio.run(...)`，**每次调用都新建并销毁一个事件循环**。
#  而 OpenAICompatibleProvider._async_client 是按「event loop id」缓存的 ——
#  于是每个 LLM 调用都会重建 httpx.AsyncClient：
#    ① **连接池完全失效**，每次请求都要重做 TCP + TLS 握手（延迟大头）
#    ② 旧 client 的 aclose() 落在已关闭的 loop 上 → 生产日志持续刷
#       "Task exception was never retrieved ... RuntimeError: Event loop is closed"
#  生产实证（09-19 14:1x）：单条微信消息 2 次 LLM 调用累计 11~20s，
#  而同样的 provider 在稳态连接下只需 ~2.7s。
#
#  修法：所有同步调用方（ASE / 内容安全 / 一致性修正）共用**一个常驻守护线程
#  里的事件循环**，让 AsyncClient 与连接池真正复用。
#
#  2026-09-21 审查收敛：本段当时自行实现了一份「常驻循环」；而 P1 批次又在
#  `utils/async_utils` 实现了同样的一份（`get_shared_loop`），两边都不知道对方
#  存在 → **同进程并存两个常驻循环**。后果正是本注释要治的病的一半：跨模块
#  缓存的 asyncio 原语（per-session Lock）与 httpx 连接池分属不同循环，互不复用；
#  `wechat_connector` 走 A 循环、`MultiProviderGateway.chat_sync` 走 B 循环。
#  现统一委托 `utils.async_utils.get_shared_loop`（全项目唯一真源）。
# ═══════════════════════════════════════════════════════════════


def _get_sync_loop() -> asyncio.AbstractEventLoop:
    """返回进程级常驻事件循环（真源：`utils.async_utils.get_shared_loop`）。"""
    from utils.async_utils import get_shared_loop

    return get_shared_loop()


logger = logging.getLogger("llm_provider.multi_gateway")

# ── fallback 统计（可选依赖，缺失时静默降级） ──
try:
    from observability.metrics import record_provider_fallback as _record_fallback
except ImportError:  # pragma: no cover
    def _record_fallback(provider: str, status: str) -> Any:
        return None

def _merge_attachments(
    query: str,
    system_prompt: str,
    history: list | None,
    messages: list | None,
    attachments: list | None,
) -> tuple[list | None, str]:
    """把多模态附件并入末条 user message，返回 (messages, query)。

    与 ``llm_gateway.LLMGateway._build_messages`` 保持同一规则：**不替换整条 messages**，
    否则 system_prompt（角色人设）与 history（对话历史）会被整个丢弃。合并后 query
    已进入 messages，故返回空串避免重复拼接。

    为何必须在网关层处理（2026-09-15 线上故障）：``provider.chat()`` 没有 attachments
    形参，而 ``provider._build_messages`` 只在 messages 为空时才自建 —— 图片只能经
    messages 传递。此前 orchestrator 传 attachments、本网关却无此形参，导致
    ``TypeError: MultiProviderGateway.chat() got an unexpected keyword argument
    'attachments'``，微信每条消息（含纯文本）都返回"处理消息时出现异常"。
    """
    if not attachments or messages:
        return messages, query
    built: list = []
    if system_prompt:
        built.append({"role": "system", "content": system_prompt})
    if history:
        built.extend(history)
    parts: list = [{"type": "text", "text": query}] if query else []
    parts.extend(attachments)
    built.append({"role": "user", "content": parts})
    return built, ""


# ── 默认 fallback 链 ──
# 2026-11-21 nex 接入批：nex（nex-n2.6，OpenAI 兼容）插在 agnes 之后、zhipu 之前
# 作为第二备选。调整优先级 = 调整本列表 / config/llm_providers.json 的
# fallback_chain / config/system.yaml 的 llm.fallback_chain（三处真源必须一致，
# 见 tests/test_provider_description_consistency.py）。
DEFAULT_FALLBACK_CHAIN = ["agnes", "nex", "zhipu", "xunfei", "baidu"]

# ── 熔断冷却总上界（2026-11-22 H1）──
# 无论 Retry-After 提示多大、随机抖动多少，单次开闸的冷却时长不得超过 10 分钟
# ——保证半开重探必然可达：主动决策线（immediate=True）一次 429 即开闸的场景
# 下，若冷却无上界（实测形态：999999999s 提示 → 数年冷却），供应商会被打成
# 「只能重启恢复」的准永久熔断。hint 自身在 parse 层已钳 300s
# （openai_compatible_provider.RETRY_AFTER_HINT_MAX_SECONDS），此处对
# 「base + 抖动」整体再钳一层，双保险。
BREAKER_COOLDOWN_MAX_SECONDS = 600.0

# ── local overlay 允许注入的连接字段（2026-11-22 M1）──
# nex 等新供应商可能只存在于 config/llm_providers.local.json（tracked json 无
# 元数据或 api_base 留空）。overlay 若只拷 api_key，base/model 会被静默丢弃 →
# 网关 fail-soft 跳过 → 供应商永远不入链。base_url 是社区惯用别名（本仓 local
# 文件实际写的键名），读取时归一为网关统一键名 api_base。
_LOCAL_OVERLAY_FIELDS = ("api_key", "api_base", "model")


def _apply_local_overlay(
    file_providers: dict[str, Any], local_providers: dict[str, Any]
) -> None:
    """把 local 密钥文件的 provider 配置合并进 tracked 配置（就地修改）。

    规则（2026-11-22 M1）：
    - ``api_key`` / ``api_base`` / ``model`` 仅在 local 值非空时写入
      （空串不覆盖 tracked 值）；
    - ``base_url`` 作为 ``api_base`` 的别名接受（显式 ``api_base`` 优先），
      归一后不保留 ``base_url`` 键；
    - tracked 里没有该 provider 时，注入含上述非空字段的完整条目
      （``enabled`` 等字段缺省，网关侧视为启用）。
    """
    for key, secret_cfg in (local_providers or {}).items():
        if not isinstance(secret_cfg, dict):
            continue
        incoming = {
            "api_key": secret_cfg.get("api_key", ""),
            # base_url 别名归一：api_base 显式值优先，缺省回落 base_url
            "api_base": secret_cfg.get("api_base") or secret_cfg.get("base_url", ""),
            "model": secret_cfg.get("model", ""),
        }
        incoming = {field: value for field, value in incoming.items() if value}
        if not incoming:
            continue
        target = file_providers.get(key)
        if not isinstance(target, dict):
            # tracked 无该 provider（或条目被写坏成非 dict）：以 local 条目重建
            target = {}
            file_providers[key] = target
        for field in _LOCAL_OVERLAY_FIELDS:
            value = incoming.get(field)
            if value and not target.get(field):
                target[field] = value

# ── Provider 失败哨兵 ──
# 各 provider 的 _handle_error()/_mock_reply() 统一返回**全角括号包裹**的固定文案。
# 2026-09-17 修复：旧实现用 `result.startswith("（")` 判定失败，会误伤正常回复——
# 本项目人设（傲娇）大量使用括号内心独白（默认配置里就有"（其实在等你哄）"），
# 这类正常回复会被当成失败：① 被丢弃；② 触发对下一个 provider 的**重复请求**
# （浪费 token 与延迟）；③ 全链失败时最终返回错误文案。
# 改为精确匹配错误文案特征词：仍以全角括号包裹，且包含下列任一错误标记。
_ERROR_SENTINELS: tuple[str, ...] = (
    "API 请求失败",
    "网络请求失败",
    "服务暂时不可用",
    "生成回复时出现异常",
    "生成已超时",
    "未配置 API",
    "所有 LLM 提供商均不可用",
)


def _is_error_reply(text: str) -> bool:
    """判断 provider 返回值是否为错误哨兵文案（而非正常回复）。"""
    if not text:
        return True
    stripped = text.strip()
    if not (stripped.startswith("（") and stripped.endswith("）")):
        return False
    return any(sentinel in stripped for sentinel in _ERROR_SENTINELS)


_BILLING_ERROR_MARKERS = (
    "insufficient_credits",
    "insufficient credit",
    "insufficient_quota",
    "exceeded your current quota",
    "http 402",
    "status 402",
    "402 payment required",
    "余额不足",
    "欠费",
    "额度不足",
)


def _is_billing_error(error: object) -> bool:
    """额度/欠费类失败：重试无意义，应立即长熔断而不是每轮白打。"""
    text = str(error or "").lower()
    return any(marker.lower() in text for marker in _BILLING_ERROR_MARKERS)

# ── 默认提供商配置 ──
DEFAULT_PROVIDER_CONFIG: dict[str, dict[str, Any]] = {
    "zhipu": {
        "name": "智谱AI",
        "model": "glm-4.5-flash",
        "api_base": "https://open.bigmodel.cn/api/paas/v4",
        "auth_mode": "bearer",
        "max_tokens": 2048,
        "temperature": 0.85,
        # GLM-4.5-Flash 默认**开思考**：实测 max_tokens=60 时预算全被推理吃掉、
        # content 截断成半句，100 时恒空。本项目的回复预算普遍很小，
        # 不换这行就会把「客服腔」换成「空回复」。
        "extra_payload": {"thinking": {"type": "disabled"}},
        "description": "GLM-4.5-Flash 免费档（thinking=disabled），链上第 2 位降级选项",
    },
    "xunfei": {
        "name": "讯飞星火",
        "model": "spark-lite",
        "api_base": "https://spark-api-open.xf-yun.com/v1",
        "auth_mode": "bearer",
        "max_tokens": 2048,
        "temperature": 0.85,
        "description": "Spark Lite 永久免费，无限 Token，并发 5",
    },
    "baidu": {
        "name": "百度千帆",
        "model": "ernie-speed-128k",
        "api_base": "https://aip.baidubce.com/rpc/2.0/ai_custom/v1/wenxinworkshop/chat",
        "auth_mode": "oauth",
        "max_tokens": 2048,
        "temperature": 0.85,
        "description": "ERNIE-Speed-128k 每月 50 万 Token 免费，128K 上下文",
    },
    "deepseek": {
        "name": "DeepSeek",
        "model": "deepseek-chat",
        "api_base": "https://api.deepseek.com/v1",
        "auth_mode": "bearer",
        "max_tokens": 4096,
        "temperature": 0.85,
        "description": "DeepSeek-V3（deepseek-chat）高质量模型，需自行申请 API Key",
    },
    "agnes": {
        "name": "Agnes AI",
        "model": "agnes-3.0-flash",
        "api_base": "https://apihub.agnes-ai.com/v1",
        "auth_mode": "bearer",
        "max_tokens": 8192,
        "temperature": 0.85,
        "request_timeout": 20.0,
        "description": "Agnes agnes-3.0-flash（OpenAI 兼容），首选供应商",
    },
}


def _load_providers_config() -> dict[str, Any]:
    """从 config/llm_providers.json 加载配置，并 overlay gitignored 本地密钥。

    路径锚定项目根（2026-09-17 修复）：旧实现 ``Path("config/llm_providers.json")``
    按进程 CWD 解析，从非仓库根启动时静默返回 ``{}`` —— provider 配置全部丢失，
    fallback 链退化为默认值，且**无任何报错**（只打一条 warning）。

    安全（审查 F-high-2）：tracked json 只含空 api_key；真实密钥优先来自
    ``config/llm_providers.local.json``（gitignored），其次环境变量覆盖。
    """
    from utils.project_paths import project_path

    config_path = project_path("config", "llm_providers.json")
    data: dict[str, Any] = {}
    if config_path.exists():
        try:
            # 用 utf-8-sig 兼容 BOM 头（utf-8 会在首个 BOM 字节处抛 UnicodeDecodeError）
            with open(config_path, encoding="utf-8-sig") as f:
                data = json.load(f)
        except Exception as e:  # noqa: BLE001
            logger.warning("Failed to load llm_providers.json: %s", e)
            return {}

    # overlay：local 密钥文件（admin 控制台写入的真实 key 不进 git）。
    # 2026-11-22 M1：除 api_key 外同步拷贝 api_base/model，并接受 base_url
    # 别名（归一为 api_base）——否则只配 local.json 的供应商（如 nex）会因
    # base 丢失被网关 fail-soft 跳过，文档承诺的注入路径失效。
    local_path = config_path.with_name(config_path.stem + ".local.json")
    if local_path.exists():
        try:
            with open(local_path, encoding="utf-8-sig") as f:
                local = json.load(f)
            _apply_local_overlay(
                data.setdefault("providers", {}), (local or {}).get("providers", {})
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("Failed to load %s: %s", local_path, e)

    return data


def _resolve_env_override(provider_key: str, config: dict[str, Any]) -> dict[str, Any]:
    """用环境变量覆盖配置"""
    env_map = {
        "zhipu": {"key": "ZHIPU_API_KEY", "base": "ZHIPU_API_BASE", "model": "ZHIPU_MODEL"},
        "xunfei": {"key": "XUNFEI_API_KEY", "base": "XUNFEI_API_BASE", "model": "XUNFEI_MODEL"},
        "baidu": {"key": "BAIDU_API_KEY", "base": "BAIDU_API_BASE", "model": "BAIDU_MODEL",
                  "secret": "BAIDU_API_SECRET"},
        "deepseek": {"key": "DEEPSEEK_API_KEY", "base": "DEEPSEEK_API_BASE", "model": "DEEPSEEK_MODEL"},
        "agnes": {"key": "AGNES_API_KEY", "base": "AGNES_API_BASE", "model": "AGNES_MODEL"},
        # 2026-11-21 nex 接入批：nex-n2.6（OpenAI 兼容）。tracked json 里
        # api_base/api_key 恒为空，真实值经 NEX_API_BASE / NEX_API_KEY 注入
        # （或 config/llm_providers.local.json overlay），缺失时网关 fail-soft 跳过。
        "nex": {"key": "NEX_API_KEY", "base": "NEX_API_BASE", "model": "NEX_MODEL"},
    }

    mapping = env_map.get(provider_key)
    if not mapping:
        return config

    cfg = config.copy()

    # API Key
    env_key = os.environ.get(mapping["key"], "")
    if env_key:
        cfg["api_key"] = env_key

    # API Base
    env_base = os.environ.get(mapping["base"], "")
    if env_base:
        cfg["api_base"] = env_base

    # Model
    env_model = os.environ.get(mapping["model"], "")
    if env_model:
        cfg["model"] = env_model

    # P1-3②：oauth 型 provider（百度）还需 secret_key（app secret），
    # 旧实现 env_map 无 secret 位 → 换 token 永远失败且无告警
    secret_key = mapping.get("secret", "")
    if secret_key:
        env_secret = os.environ.get(secret_key, "")
        if env_secret:
            cfg["api_secret"] = env_secret

    return cfg


class MultiProviderGateway:
    """
    多供应商网关 — 自动在多个 LLM 提供商之间 fallback

    按 fallback_chain 顺序尝试:
      Agnes → Nex → 智谱AI → 讯飞星火 → 百度千帆
    如果用户配置了 DeepSeek，自动插入到最前面。
    """

    # P1-2：provider 级熔断参数。
    # 2026-10-13 降级提速批（用户体感「fallback 让整个系统响应变慢」实证：
    # 生产近 20 轮回复中位 16.9s / P90 27.5s / 均值 17.6s，agnes 当日白等
    # 降级 13 次——20s 超时常等满 + 熔断 2 次/60s 太温和攒不起来，每轮都
    # 重新硬试坏供应商）：阈值 2→1（一次失败立即让路）、冷却 60→300s
    # （坏供应商 5 分钟不再打扰；半开重探机制保留）。
    # 2026-10-20 质量悬崖批回调：阈值 1→2、冷却 300→120s。10-20 生产实证
    # agnes 24 次调用 15 次失败、10 次熔断，报障对话（2873/2875）里回复全部由
    # 降级模型 glm-4.5-flash 生成——一次抖动就让首选模型退场 5 分钟，代价是
    # 整段对话质量塌到另一个档。阈值 2 让瞬时抖动不致立刻熔断；冷却 120s 让
    # 恢复更快（agnes 实测延迟 3.8~21s 波动，非持续故障）。
    _BREAKER_THRESHOLD = 2      # 连续失败次数达到即开闸
    _BREAKER_COOLDOWN = 120.0   # 开闸后跳过该 provider 的秒数（到期半开重探）
    # 2026-12-10 欠费/额度类错误：生产 nex 连续 103 次失败（HTTP 402
    # insufficient_credits），每轮仍先打一发必失败请求再降级。这类错误不是
    # 抖动，重试只会白烧时延，开闸 1 小时等待人工充值/换 key。
    _BILLING_COOLDOWN = 3600.0
    # 2026-11-21 429 尊重 Retry-After 批：
    _RETRY_AFTER_BUFFER = 5.0    # Retry-After 提示之上的附加缓冲（秒）
    _BREAKER_JITTER_MAX = 30.0   # 熔断时长随机抖动上限（秒）：错开多 worker 同步重试

    def __init__(
        self,
        fallback_chain: list[str] | None = None,
        providers_config: dict[str, dict[str, Any]] | None = None,
        *, inherit_platform: bool = True,
    ):
        # 用户隔离网关不能读取平台文件或环境凭证。
        file_config = _load_providers_config() if inherit_platform else {}
        self._chain = fallback_chain or file_config.get("fallback_chain", DEFAULT_FALLBACK_CHAIN)
        provider_configs = providers_config or file_config.get("providers", {})

        # 构建 provider 实例
        self._providers: dict[str, Any] = {}
        self._current_index: int = 0  # 当前活跃的 provider 索引
        # P1-2（2026-09-21 审查修复）：无熔断时链首网络黑洞会每轮从链首重探，
        # 30s 整链预算被单个坏 provider 烧光、健康 provider 永远轮不到。
        self._breaker_failures: dict[str, int] = {}
        self._breaker_open_until: dict[str, float] = {}

        for key in self._chain:
            if key == "deepseek":
                # P0-9: 与其他 provider 同规查 key（env DEEPSEEK_API_KEY 或配置文件），
                # 无 key 直接 skip——否则 LLMGatewayV2 无 key 会返回**拟真角色台词**
                # 的 mock（不含任何错误哨兵），既被 chat() 判成功污染路由指针，
                # 又让 chat_stream/chat_with_tools（不降级）整段打到罐头句。
                ds_cfg = provider_configs.get("deepseek") or DEFAULT_PROVIDER_CONFIG.get("deepseek", {})
                if inherit_platform:
                    ds_cfg = _resolve_env_override("deepseek", ds_cfg)
                # enabled 开关（2026-11-21）：管理端显式停用的供应商不入链
                if ds_cfg.get("enabled") is False:
                    logger.info("[MultiGateway] deepseek 已停用（enabled=false），跳过")
                    continue
                ds_key = ds_cfg.get("api_key") or (os.environ.get("DEEPSEEK_API_KEY", "") if inherit_platform else "")
                if not ds_key:
                    logger.info("[MultiGateway] deepseek 未配置 API Key，跳过（避免 mock 入链）")
                    continue
                self._providers[key] = LLMGatewayV2(
                    api_key=ds_key,
                    api_base=ds_cfg.get("api_base") or DEFAULT_PROVIDER_CONFIG["deepseek"]["api_base"],
                    model=ds_cfg.get("model") or DEFAULT_PROVIDER_CONFIG["deepseek"]["model"],
                    # P1-3 同规：与 OpenAICompatibleProvider 一样接受 provider 级
                    # 请求超时，避免 deepseek 挂死时按硬编码 60s 烧穿整链预算
                    request_timeout=ds_cfg.get("request_timeout"),
                )
                continue

            # 从文件配置或默认配置创建
            cfg = provider_configs.get(key, {})
            if not cfg:
                cfg = DEFAULT_PROVIDER_CONFIG.get(key, {})

            # 环境变量覆盖
            if inherit_platform:
                cfg = _resolve_env_override(key, cfg)

            # enabled 开关（2026-11-21 nex 接入批）：管理端显式停用（enabled=false）
            # 的供应商不入链——此前该字段只有管理端展示在消费，网关侧是死配置。
            if cfg.get("enabled") is False:
                logger.info("[MultiGateway] %s 已停用（enabled=false），跳过", key)
                continue

            # 跳过没有 API Key 的 provider
            if not cfg.get("api_key"):
                logger.info("[MultiGateway] %s 未配置 API Key，跳过", key)
                continue

            # fail-soft（2026-11-21）：有 key 但确实解析不出 api_base 的供应商
            # 无法发请求，与其入链后每轮白打一发必失败请求再降级，不如构造期
            # 直接跳过（nex 的 base_url 来自环境变量或 local overlay，均缺失时
            # 在此静默让路，不阻塞现有链）。已知供应商缺省 base 回落
            # DEFAULT_PROVIDER_CONFIG——hermetic 测试/旧调用方只传 api_key 的
            # 行为保持兼容。
            api_base = cfg.get("api_base") or DEFAULT_PROVIDER_CONFIG.get(key, {}).get(
                "api_base", ""
            )
            if not api_base:
                logger.info("[MultiGateway] %s 未配置 API Base，跳过", key)
                continue

            self._providers[key] = OpenAICompatibleProvider(
                provider_name=key,
                api_key=cfg.get("api_key", ""),
                api_base=api_base,
                model=cfg.get("model", ""),
                auth_mode=cfg.get("auth_mode", "bearer"),
                max_tokens=cfg.get("max_tokens", 2048),
                temperature=cfg.get("temperature", 0.85),
                extra_payload=cfg.get("extra_payload"),
                # P1-3②：oauth（百度）换 token 需要 app_id + api_secret，
                # 旧实现构造时不传 → auth_mode=oauth 的 provider 永远拿不到 token
                app_id=cfg.get("app_id", ""),
                api_secret=cfg.get("api_secret", ""),
                request_timeout=cfg.get("request_timeout"),
            )

        logger.info(
            "MultiProviderGateway ready: chain=%s, active_providers=%s",
            list(self._providers.keys()),
            len(self._providers),
        )
        # 2026-12-10 LLM 缓存接线：显式 cacheable=True 的低温度辅助调用才会命中
        # （摘要/事实抽取/反思等），角色主回复不缓存，避免复读。
        self._response_cache: Any | None = None

    def _get_response_cache(self):
        if self._response_cache is None:
            from cache.llm_cache import get_llm_cache

            self._response_cache = get_llm_cache()
        return self._response_cache

    @property
    def current_provider_key(self) -> str:
        """当前活跃的 provider key"""
        keys = list(self._providers.keys())
        if not keys:
            return ""
        idx = min(self._current_index, len(keys) - 1)
        return keys[idx]

    @property
    def current_provider(self) -> Any:
        """当前活跃的 provider 实例"""
        key = self.current_provider_key
        return self._providers.get(key)

    @property
    def provider_keys(self) -> list[str]:
        return list(self._providers.keys())

    @property
    def all_providers(self) -> dict[str, Any]:
        return self._providers

    # ─── P1-2 熔断 ─────────────────────────────────

    def _breaker_open(self, key: str) -> bool:
        """该 provider 是否处于开闸期。到期自动半开（清除状态、允许重探）。"""
        until = self._breaker_open_until.get(key, 0.0)
        if until <= 0:
            return False
        if time.time() >= until:
            self._breaker_open_until.pop(key, None)
            self._breaker_failures.pop(key, None)
            return False
        return True

    def _breaker_cooldown_for(self, key: str) -> float:
        """本次开闸的冷却时长：``min(max(默认冷却, Retry-After + 缓冲) + 抖动, 上界)``。

        2026-11-21 429 尊重 Retry-After 批：
        - 上游 429 时会通过 ``Retry-After`` 头告知最早可重试时刻（生产对账实锤
          旧退避不读它）。provider 已把提示暂存在实例上，这里消费（读取即清除），
          冷却取 ``max(默认 120s, 提示 + 缓冲)``——既不早于解限撞墙，也不无谓
          降温过久；
        - 叠加 ``[0, _BREAKER_JITTER_MAX]`` 的随机抖动：多 worker 同时撞 429 时
          各自的熔断到期时刻被错开，避免冷却一到大批请求同时惊醒再挤爆上游；
        - 2026-11-22 H1：总冷却（含抖动）钳到 ``BREAKER_COOLDOWN_MAX_SECONDS``
          （600s）——hint 在 parse 层已钳 300s，此处对整体再钳一层，保证半开
          重探必然可达，一次 429 不至于打成准永久熔断。
        """
        base = float(self._BREAKER_COOLDOWN)
        provider = self._providers.get(key)
        consume = getattr(provider, "consume_retry_after_hint", None)
        if callable(consume):
            hint = consume()
            if hint and hint > 0:
                base = max(base, float(hint) + self._RETRY_AFTER_BUFFER)
        cooldown = base + random.uniform(0.0, self._BREAKER_JITTER_MAX)
        return min(cooldown, BREAKER_COOLDOWN_MAX_SECONDS)

    def _mark_provider_result(self, key: str, ok: bool, *, immediate: bool = False) -> None:
        """记账 provider 成败。

        ``immediate``（2026-10-20 质量悬崖批）：primary_only 链（主动决策线
        「宁可不发也不让降级模型代写」）里，一次失败就该立刻开闸——那条链
        没有降级位可退，等第二次失败再熔断只会多烧一次决策 LLM。主聊链仍按
        ``_BREAKER_THRESHOLD`` 计数，吸收瞬时抖动。
        """
        if ok:
            self._breaker_failures.pop(key, None)
            self._breaker_open_until.pop(key, None)
            return
        n = self._breaker_failures.get(key, 0) + 1
        self._breaker_failures[key] = n
        if n >= 1 and (immediate or n >= self._BREAKER_THRESHOLD):
            cooldown = self._breaker_cooldown_for(key)
            self._breaker_open_until[key] = time.time() + cooldown
            logger.warning(
                "[MultiGateway] provider %s 连续失败 %d 次，熔断 %.1fs（含 Retry-After/抖动）",
                key, n, cooldown,
            )

    def _mark_billing_suspended(self, key: str, error: object) -> None:
        """欠费/额度错误：直接长熔断（重试不会恢复）。"""
        self._breaker_failures[key] = max(
            self._breaker_failures.get(key, 0), self._BREAKER_THRESHOLD
        )
        self._breaker_open_until[key] = time.time() + self._BILLING_COOLDOWN
        logger.error(
            "[MultiGateway] provider %s 欠费/额度不足，暂停 %ss：%s",
            key, int(self._BILLING_COOLDOWN), str(error)[:200],
        )

    def _chain_keys(self, start_key: str = "") -> list[str]:
        """本轮可选 provider 顺序：start_key 优先，过滤开闸项。

        全开闸时退回完整链（宁可重探也不让请求无 LLM 可用）。
        """
        keys = list(self._providers.keys())
        if start_key and start_key in keys:
            keys = [start_key] + [k for k in keys if k != start_key]
        available = [k for k in keys if not self._breaker_open(k)]
        return available or keys

    def primary_provider_status(self) -> tuple[str, bool]:
        """链首位（首选）供应商的 ``(key, 是否可用)``；可用 = 未处于熔断开闸期。

        2026-10-15 质量回调批：主动消息链的模型闸信号源。生产实证 agnes
        超时误杀 → 熔断 300s → 期间全量流量降级免费档智谱，主动消息出
        客服腔——熔断期主动消息宁可跳过也不让降级模型代写。全开闸时
        ``_chain_keys`` 退回完整链（首位仍是首选 key），开闸判定保持正确
        表达「首选不可用」。只读 dict（键读写原子），不加锁。
        """
        keys = list(self._providers.keys())
        if not keys:
            return ("", False)
        first = keys[0]
        return (first, not self._breaker_open(first))

    # ─── 公共接口 ────────────────────────────────

    async def chat(
        self,
        query: str = "",
        system_prompt: str = "",
        history: list | None = None,
        messages: list | None = None,
        temperature: float = 0.85,
        max_tokens: int = 2048,
        tools: list | None = None,
        model: str | None = None,
        attachments: list | None = None,
        allow_fallback: bool = True,
        timeout: float | None = None,
        cacheable: bool = False,
    ) -> str:
        """按 fallback 链尝试各个 provider

        allow_fallback（2026-10-16 三连同义批 A）：False = 只打链首（首选），
        失败即抛 ``ProviderError`` 由调用方决定放弃——主动决策线用此禁止
        「同调用内降级」（事前熔断闸 `_primary_model_ok` 覆盖不到
        「tick 时未熔断、调用当场超时、链内静默降级智谱」的路径；用户裁决
        「宁可不发也不让降级模型代写」）。熔断记账照常（不影响后续闸）。

        timeout（同批 D）：按调用覆盖读超时（主动决策线放宽到 25s 让强模型
        写完）；仅 truthy 时透传（None 在 httpx per-request 语义=禁用超时）。

        cacheable（2026-12-10）：仅低温度辅助调用显式开启（摘要/事实抽取/
        反思）。角色主回复不缓存；否则同一句话会被反复发给用户。
        """
        last_error = ""

        # 多模态附件先并入 messages 再进入 fallback 链（见 _merge_attachments 注释）
        messages, query = _merge_attachments(
            query, system_prompt, history, messages, attachments
        )

        cache = self._get_response_cache() if cacheable else None
        cache_messages: list[dict] | None = None
        if cache is not None and cache.enabled and not tools and not attachments:
            if messages is not None:
                cache_messages = list(messages)
            else:
                cache_messages = []
                if system_prompt:
                    cache_messages.append({"role": "system", "content": system_prompt})
                if history:
                    cache_messages.extend(history)
            if query:
                cache_messages.append({"role": "user", "content": query})
            if not cache_messages:
                cache_messages = None
        if cache_messages is not None:
            hit = cache.get(
                cache_messages, model or "auto", temperature, max_tokens
            )
            cached_payload = (hit or {}).get("response") if isinstance(hit, dict) else None
            cached_reply = (
                cached_payload.get("content")
                if isinstance(cached_payload, dict)
                else cached_payload
            )
            if isinstance(cached_reply, str) and cached_reply and not _is_error_reply(cached_reply):
                logger.debug("[MultiGateway] llm cache hit")
                return cached_reply

        # 并发修复（2026-09-17）：旧实现在循环里写 self._current_index，
        # 而 chat_stream/chat_with_tools 通过 current_provider 读它。
        # 多请求并发时 A 请求探测 provider 失败会把索引推到末尾，
        # B 请求的流式/工具调用就会打到**错误的 provider**（甚至空 provider）。
        # 现在只记录本次调用"实际成功"的 provider，且仅在成功后才发布，
        # 使失败探测不再污染全局当前指针。
        keys = self._chain_keys()
        if not allow_fallback:
            # 只打链首：keys 顺序即 fallback_chain 顺序，首位恒为首选。
            keys = keys[:1]
        for key in keys:
            provider = self._providers[key]
            try:
                provider_kwargs: dict[str, Any] = {}
                if timeout is not None and "timeout" in inspect.signature(
                    provider.chat
                ).parameters:
                    provider_kwargs["timeout"] = timeout
                result = await provider.chat(
                    query=query, system_prompt=system_prompt,
                    history=history, messages=messages,
                    temperature=temperature, max_tokens=max_tokens,
                    tools=tools, model=model, **provider_kwargs,
                )
                if result and not _is_error_reply(result):
                    _record_fallback(key, "success")
                    self._mark_provider_result(key, True)
                    self._publish_current(key)
                    if cache_messages is not None:
                        cache.set(
                            cache_messages,
                            {"content": result},
                            model or "auto",
                            temperature,
                            max_tokens,
                        )
                    if key != keys[0]:
                        # 2026-10-20 质量悬崖批：降级**必须可见**。
                        # 生产实证 10-20：agnes 一次抖动就熔断 300s，报障对话
                        # （2873/2875）全部由 glm-4.5-flash 写出客服腔，而日志里
                        # 只有「进入熔断」没有「这一轮谁在说话」——排障时无法把
                        # 质量塌方与具体回复对上。此行为结构化证据（不含原文）。
                        logger.warning(
                            "[MultiGateway] quality_degraded: 本轮由降级供应商 %s 生成"
                            "（链首 %s 不可用），回复质量可能低于角色基线",
                            key, keys[0],
                        )
                    return result
                last_error = result
                _record_fallback(key, "fallback")
                if _is_billing_error(result):
                    self._mark_billing_suspended(key, result)
                else:
                    self._mark_provider_result(key, False, immediate=not allow_fallback)
                logger.warning("[MultiGateway] %s returned: %s", key, result)
            except Exception as e:  # noqa: BLE001
                last_error = str(e)
                _record_fallback(key, "error")
                if _is_billing_error(e):
                    self._mark_billing_suspended(key, e)
                else:
                    self._mark_provider_result(key, False, immediate=not allow_fallback)
                logger.warning("[MultiGateway] %s failed: %s", key, e)

        if not allow_fallback:
            head = keys[0] if keys else "chain-head"
            raise ProviderError(
                f"[MultiGateway] primary_only: provider {head} failed: {last_error}"
            )
        logger.error("[MultiGateway] All providers failed, last_error=%s", last_error)
        return f"（所有 LLM 提供商均不可用，请检查配置。最后错误: {last_error}）"

    def _publish_current(self, key: str) -> None:
        """把"当前活跃 provider"指针发布到 key（线程安全）。

        仅在调用成功后调用；失败探测不再改动全局指针（见 chat() 注释）。
        """
        keys = list(self._providers.keys())
        if key in keys:
            self._current_index = keys.index(key)

    def chat_sync(
        self,
        query: str = "",
        system_prompt: str = "",
        history: list | None = None,
        messages: list | None = None,
        temperature: float = 0.85,
        max_tokens: int = 2048,
        tools: list | None = None,
        model: str | None = None,
        allow_fallback: bool = True,
        timeout: float | None = None,
        cacheable: bool = False,
    ) -> str:
        """同步入口 — 供 APScheduler 线程/脚本侧调用方使用。

        2026-09-17 补齐：ASE 主动消息生成（MessageGenerator）等重要日期祝福等
        消费方以 hasattr(llm, "chat_sync") 探测同步能力，本类此前缺失该方法，
        导致 LLM 生成静默失败、全部回落模板（生产日志实证全为模板消息）。

        2026-09-19 性能修复：改为提交到**常驻事件循环**（见 `_get_sync_loop`），
        不再每个调用 `asyncio.run` 新建/销毁循环 —— 那是 httpx 连接池失效、
        每次请求重做 TLS 握手、以及 aclose() 异常刷屏的根因。
        """

        def _run() -> str:
            return asyncio.run_coroutine_threadsafe(
                self.chat(
                    query=query, system_prompt=system_prompt, history=history,
                    messages=messages, temperature=temperature,
                    max_tokens=max_tokens, tools=tools, model=model,
                    allow_fallback=allow_fallback, timeout=timeout,
                    cacheable=cacheable,
                ),
                _get_sync_loop(),
            ).result()

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            # 常规路径：调用线程无运行中的循环（wx 消息线程 / APScheduler / 脚本）
            return _run()

        # 嵌套场景（调用线程本已有循环）：转交给一次性线程池执行。
        # 注意（P1-4 澄清，旧注释误称"避免阻塞调用方的循环"）：.result() 仍然
        # **阻塞调用线程**，被保护的只是循环上其他协程不被独占——循环若在本
        # 线程上跑，阻塞线程同样冻结该循环上的全部任务。异步调用方必须直接
        # await chat()，不得走 chat_sync。
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(_run).result()

    async def chat_stream(
        self,
        query: str = "",
        system_prompt: str = "",
        history: list | None = None,
        messages: list | None = None,
        temperature: float = 0.85,
        max_tokens: int = 2048,
        tools: list | None = None,
        attachments: list | None = None,
    ) -> AsyncIterator[str]:
        """流式聊天 — P1-1（2026-09-21 审查修复）：与 chat() 同规走 fallback 链。

        旧实现只绑 current_provider，且 provider 把错误文案 yield 成"内容"：
        失败既不降级、错误文本又被计入 full_reply 写进 chat_history 污染下轮。
        语义：
        - 首 token 前失败/空回复 → 记失败、切下一 provider；
        - 已下发内容后中断 → 直接上抛（重放会半句+整句重复），由调用方兜底；
        - 全部失败 → raise（错误文案不再伪装成回复内容）。
        """
        messages, query = _merge_attachments(
            query, system_prompt, history, messages, attachments
        )

        keys = self._chain_keys(self.current_provider_key)
        if not keys:
            yield "（没有可用的 LLM 提供商）"
            return

        last_exc: Exception | None = None
        for key in keys:
            provider = self._providers[key]
            emitted = False
            try:
                async for token in provider.chat_stream(
                    query=query, system_prompt=system_prompt,
                    history=history, messages=messages,
                    temperature=temperature, max_tokens=max_tokens,
                    tools=tools,
                ):
                    emitted = True
                    yield token
            except Exception as e:  # noqa: BLE001
                if emitted:
                    raise
                last_exc = e
                self._mark_provider_result(key, False)
                _record_fallback(key, "error")
                logger.warning("[MultiGateway] %s 流式失败，降级下一个: %s", key, e)
                continue
            if emitted:
                self._mark_provider_result(key, True)
                _record_fallback(key, "success")
                self._publish_current(key)
                return
            self._mark_provider_result(key, False)
            _record_fallback(key, "fallback")
            logger.warning("[MultiGateway] %s 流式空回复，降级下一个", key)

        if last_exc:
            raise RuntimeError(f"所有 LLM 提供商流式均不可用: {last_exc}") from last_exc
        # 全体零 token 且无异常：不 yield 错误文案——上层空回复分支会取角色化兜底句

    async def chat_with_tools(
        self,
        query: str = "",
        system_prompt: str = "",
        history: list | None = None,
        messages: list | None = None,
        temperature: float = 0.85,
        max_tokens: int = 2048,
        tools: list | None = None,
        attachments: list | None = None,
    ) -> dict[str, Any]:
        """带工具的聊天 — W2（2026-09-27）：与 chat()/chat_stream() 同规走 fallback 链。

        旧实现只打 current_provider，且 provider 把异常吞成错误文案字典：
        编排层把错误文案当「模型判无需工具」，把用户正在补齐提醒信息的
        pending 意图取消。语义（三态契约）：
        - provider 失败（``ProviderError``）→ 记熔断、降级链上下一家
          （链按账号策略构建，用户网关只含用户自己的 provider，不借平台凭证）；
        - 模型正常应答 → 返回字典（``tool_calls`` 空与不空由调用方区分 NoTool/ToolCalls）；
        - 全链失败 → raise ``ProviderError``，编排层保留 pending，不产生假成功。
        """
        messages, query = _merge_attachments(
            query, system_prompt, history, messages, attachments
        )

        last_error = ""
        for key in self._chain_keys(self.current_provider_key):
            provider = self._providers[key]
            try:
                result = await provider.chat_with_tools(
                    query=query, system_prompt=system_prompt,
                    history=history, messages=messages,
                    temperature=temperature, max_tokens=max_tokens,
                    tools=tools,
                )
            except Exception as e:  # noqa: BLE001
                last_error = str(e)
                self._mark_provider_result(key, False)
                _record_fallback(key, "error")
                logger.warning("[MultiGateway] %s 工具调用失败，降级下一个: %s", key, e)
                continue
            if isinstance(result, dict) and result.get("tool_calls"):
                self._mark_provider_result(key, True)
                _record_fallback(key, "success")
                self._publish_current(key)
                return result
            # 无工具调用的应答：哨兵错误文案（200 状态但内容是错误提示）按失败
            # 降级下一家；真闲聊应答原样返回给调用方区分 NoTool。
            if isinstance(result, dict) and _is_error_reply(str(result.get("content") or "")):
                last_error = f"{key} 返回错误文案: {str(result.get('content'))[:120]}"
                self._mark_provider_result(key, False)
                _record_fallback(key, "fallback")
                logger.warning("[MultiGateway] %s %s", key, last_error)
                continue
            if isinstance(result, dict):
                self._mark_provider_result(key, True)
                _record_fallback(key, "success")
                self._publish_current(key)
                return result
            last_error = f"{key} 返回非字典工具结果: {type(result).__name__}"
            self._mark_provider_result(key, False)
            logger.warning("[MultiGateway] %s %s", key, last_error)

        raise ProviderError(f"所有 LLM 提供商工具调用均不可用: {last_error}")

    def switch_provider(self, provider_key: str) -> bool:
        """手动切换到指定提供商"""
        if provider_key in self._providers:
            keys = list(self._providers.keys())
            self._current_index = keys.index(provider_key)
            logger.info("[MultiGateway] Switched to provider: %s", provider_key)
            return True
        logger.warning("[MultiGateway] Provider not found: %s", provider_key)
        return False

    def switch_model(self, model_name: str) -> bool:
        """切换当前 provider 的模型"""
        provider = self.current_provider
        if provider and hasattr(provider, "switch_model"):
            return provider.switch_model(model_name)
        return False

    def health_check(self) -> dict[str, Any]:
        """所有 provider 的健康状态"""
        providers_status = {}
        for key, provider in self._providers.items():
            try:
                if hasattr(provider, "health_check"):
                    providers_status[key] = provider.health_check()
                else:
                    providers_status[key] = {"configured": True}
            except Exception as e:  # noqa: BLE001
                providers_status[key] = {"configured": True, "error": str(e)}

        return {
            "current_provider": self.current_provider_key,
            "fallback_chain": list(self._providers.keys()),
            "providers": providers_status,
        }

    async def close(self) -> None:
        for provider in self._providers.values():
            if hasattr(provider, "close"):
                with suppress(Exception):
                    await provider.close()
