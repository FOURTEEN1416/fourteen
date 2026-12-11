from __future__ import annotations

import logging
import os

logger = logging.getLogger("observability.sentry")
SENTRY_DSN = os.environ.get("SENTRY_DSN", "").strip()
SENTRY_ENVIRONMENT = os.environ.get("SENTRY_ENVIRONMENT", "production")
SENTRY_TRACES_SAMPLE_RATE = float(os.environ.get("SENTRY_TRACES_SAMPLE_RATE", "0.1"))
_SENSITIVE_KEYS = {"password", "token", "api_key", "secret", "authorization", "cookie"}
def _scrub_sensitive_data(event, hint):
    try:
        if "request" in event and "headers" in event["request"]:
            headers = event["request"]["headers"]
            for key in list(headers.keys()):
                if any(s in key.lower() for s in _SENSITIVE_KEYS):
                    headers[key] = "[REDACTED]"
        if "extra" in event:
            for key in list(event["extra"].keys()):
                if any(s in key.lower() for s in _SENSITIVE_KEYS):
                    event["extra"][key] = "[REDACTED]"
    except Exception:
        pass
    return event
def init_sentry() -> bool:
    if not SENTRY_DSN:
        logger.info("Sentry 未配置（SENTRY_DSN 为空），跳过")
        return False
    try:
        import sentry_sdk
        from sentry_sdk.integrations.fastapi import FastApiIntegration
        from sentry_sdk.integrations.logging import LoggingIntegration
        from sentry_sdk.integrations.starlette import StarletteIntegration
        sentry_sdk.init(
            dsn=SENTRY_DSN,
            environment=SENTRY_ENVIRONMENT,
            traces_sample_rate=SENTRY_TRACES_SAMPLE_RATE,
            send_default_pii=False,
            before_send=_scrub_sensitive_data,
            integrations=[
                StarletteIntegration(),
                FastApiIntegration(),
                LoggingIntegration(level=logging.WARNING, event_level=logging.ERROR),
            ],
        )
        logger.info(
            "Sentry 已启用 (env=%s, traces_sample_rate=%.2f)",
            SENTRY_ENVIRONMENT,
            SENTRY_TRACES_SAMPLE_RATE,
        )
        return True
    except Exception:
        logger.warning("Sentry 初始化失败（sentry-sdk 未安装？），跳过")
        return False
