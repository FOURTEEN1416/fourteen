"""MOSS API 接入脚手架（MOSS-VL-1.0 图片 / 视频理解 + 文件上传）。

官方文档：
- 模型：https://platform.moss.cn/docs/models/moss-vl-1.0
- 接口：https://platform.moss.cn/docs/reference/responses
- 上传：https://platform.moss.cn/docs/reference/files-create

环境变量（API Key 只放服务端 .env，禁止进客户端 / 仓库）：
- MOSS_API_KEY          必填，缺失时 configured=False，调用直接抛错
- MOSS_API_BASE         默认 https://api.mosi.cn
- MOSS_WS_URL           默认 wss://api.mosi.cn/v1/realtime
- MOSS_VL_MODEL         默认 moss-vl-1.0
- MOSS_VL_REALTIME_MODEL 默认 moss-vl-realtime-1.0
- MOSS_LIVE_MODEL       默认 moss-live-1.1
- MOSS_TIMEOUT_SECONDS  默认 120
"""

from __future__ import annotations

import mimetypes
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

MediaKind = Literal["image", "video", "audio"]
DEFAULT_API_BASE = "https://api.mosi.cn"
DEFAULT_WS_URL = "wss://api.mosi.cn/v1/realtime"
DEFAULT_VL_MODEL = "moss-vl-1.0"
DEFAULT_VL_REALTIME_MODEL = "moss-vl-realtime-1.0"
DEFAULT_LIVE_MODEL = "moss-live-1.1"
MAX_IMAGES_PER_REQUEST = 5
MAX_OUTPUT_TOKENS_LIMIT = 8192


class MossError(RuntimeError):
    """MOSS API 调用错误（带 HTTP 状态码与平台 error.code）。"""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 0,
        code: str = "",
        error_type: str = "",
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.error_type = error_type


@dataclass(frozen=True)
class MossConfig:
    """MOSS 接入配置（环境变量优先，默认值见模块 docstring）。"""

    api_key: str = ""
    api_base: str = DEFAULT_API_BASE
    ws_url: str = DEFAULT_WS_URL
    vl_model: str = DEFAULT_VL_MODEL
    vl_realtime_model: str = DEFAULT_VL_REALTIME_MODEL
    live_model: str = DEFAULT_LIVE_MODEL
    timeout: float = 120.0

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> MossConfig:
        source = os.environ if env is None else env
        raw_timeout = source.get("MOSS_TIMEOUT_SECONDS") or "120"
        try:
            timeout = float(raw_timeout)
        except ValueError:
            timeout = 120.0
        return cls(
            api_key=(source.get("MOSS_API_KEY") or "").strip(),
            api_base=(source.get("MOSS_API_BASE") or DEFAULT_API_BASE).rstrip("/"),
            ws_url=(source.get("MOSS_WS_URL") or DEFAULT_WS_URL).rstrip("/"),
            vl_model=(source.get("MOSS_VL_MODEL") or DEFAULT_VL_MODEL).strip(),
            vl_realtime_model=(
                source.get("MOSS_VL_REALTIME_MODEL") or DEFAULT_VL_REALTIME_MODEL
            ).strip(),
            live_model=(source.get("MOSS_LIVE_MODEL") or DEFAULT_LIVE_MODEL).strip(),
            timeout=max(1.0, timeout),
        )

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def auth_headers(self) -> dict[str, str]:
        if not self.api_key:
            raise MossError("MOSS_API_KEY 未配置", code="missing_api_key")
        return {"Authorization": f"Bearer {self.api_key}"}

    def ws_model_url(
        self, model: str, *, extra_query: Mapping[str, str] | None = None
    ) -> str:
        """在 ws_url 上附加 model（以及可选 user 等查询参数）。"""
        parts = urlsplit(self.ws_url)
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        query["model"] = model
        for key, value in (extra_query or {}).items():
            if value:
                query[str(key)] = str(value)
        return urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment)
        )


@dataclass(frozen=True)
class MossMediaSource:
    """一次媒体输入：本地字节 / 已上传 file_id / 公网或签名 URL 三选一。"""

    data: bytes | None = None
    filename: str = "upload.bin"
    file_id: str | None = None
    url: str | None = None

    @classmethod
    def from_bytes(cls, data: bytes, filename: str) -> MossMediaSource:
        return cls(data=data, filename=filename)

    @classmethod
    def from_file_id(cls, file_id: str) -> MossMediaSource:
        return cls(file_id=file_id)

    @classmethod
    def from_url(cls, url: str) -> MossMediaSource:
        return cls(url=url)

    def source_count(self) -> int:
        return sum(x is not None for x in (self.data, self.file_id, self.url))


@dataclass
class MossVLResult:
    text: str
    status: str = "completed"
    incomplete_reason: str = ""
    model: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    response_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "status": self.status,
            "incomplete_reason": self.incomplete_reason,
            "model": self.model,
            "usage": self.usage,
            "response_id": self.response_id,
        }


def _mime_for(filename: str, fallback: str) -> str:
    return mimetypes.guess_type(filename)[0] or fallback


def _error_from_response(resp: httpx.Response) -> MossError:
    code = ""
    error_type = ""
    message = ""
    try:
        payload = resp.json()
    except Exception:  # noqa: BLE001
        payload = None
    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict):
            code = str(err.get("code") or "")
            error_type = str(err.get("type") or "")
            message = str(err.get("message") or "")
        elif isinstance(payload.get("detail"), str):
            message = str(payload["detail"])
    if not message:
        message = (resp.text or "").strip()[:300] or f"HTTP {resp.status_code}"
    return MossError(
        f"MOSS API {resp.status_code}: {message}",
        status_code=resp.status_code,
        code=code,
        error_type=error_type,
    )


class MossVLClient:
    """MOSS-VL-1.0 客户端：POST /v1/responses + POST /v1/files。

    用法：
        client = MossVLClient()               # 读环境变量
        result = await client.understand_video(
            "请按时间顺序描述视频里发生了什么。",
            MossMediaSource.from_bytes(video_bytes, "clip.mp4"),
        )
        print(result.text)
    """

    def __init__(
        self,
        config: MossConfig | None = None,
        *,
        http_client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.config = config or MossConfig.from_env()
        self._owns_client = http_client is None
        self._http = http_client or httpx.AsyncClient(
            timeout=self.config.timeout,
            transport=transport,
        )

    async def __aenter__(self) -> MossVLClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._http.aclose()

    async def _request_json(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        headers = dict(kwargs.pop("headers", {}) or {})
        headers.update(self.config.auth_headers())
        url = f"{self.config.api_base}{path}"
        try:
            resp = await self._http.request(method, url, headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            raise MossError(f"MOSS 网络请求失败: {exc}", code="network_error") from exc
        if resp.status_code >= 400:
            raise _error_from_response(resp)
        try:
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            raise MossError("MOSS 返回了非 JSON 响应", status_code=resp.status_code) from exc
        if not isinstance(data, dict):
            raise MossError("MOSS 返回结构异常", status_code=resp.status_code)
        return data

    async def list_models(self) -> list[str]:
        """GET /v1/models：返回当前 Key 可用模型 ID 列表（用于连通性探针）。"""
        data = await self._request_json("GET", "/v1/models")
        items = data.get("data")
        models: list[str] = []
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict) and item.get("id"):
                    models.append(str(item["id"]))
        return models

    async def upload_file(
        self,
        data: bytes,
        *,
        filename: str,
        purpose: MediaKind,
    ) -> str:
        """POST /v1/files（multipart file + purpose）→ file_id。"""
        if not data:
            raise ValueError("上传文件内容为空")
        if purpose not in ("image", "video", "audio"):
            raise ValueError("purpose 只能是 image / video / audio")
        mime = _mime_for(
            filename,
            {"image": "image/jpeg", "video": "video/mp4", "audio": "audio/mpeg"}[purpose],
        )
        payload = await self._request_json(
            "POST",
            "/v1/files",
            data={"purpose": purpose},
            files={"file": (filename, data, mime)},
        )
        file_id = str(payload.get("id") or "").strip()
        if not file_id:
            raise MossError("MOSS 文件上传未返回 id")
        return file_id

    async def _build_media_item(
        self, kind: Literal["image", "video"], source: MossMediaSource
    ) -> dict[str, Any]:
        if source.source_count() != 1:
            raise ValueError("媒体输入必须且只能提供 data / file_id / url 之一")
        item_type = "input_image" if kind == "image" else "input_video"
        url_key = "image_url" if kind == "image" else "video_url"
        if source.data is not None:
            if not source.data:
                raise ValueError("媒体字节为空")
            file_id = await self.upload_file(
                source.data, filename=source.filename, purpose=kind
            )
            return {"type": item_type, "file_id": file_id}
        if source.file_id:
            return {"type": item_type, "file_id": source.file_id}
        return {"type": item_type, url_key: str(source.url or "")}

    async def create_response(
        self,
        *,
        content: Sequence[dict[str, Any]],
        model: str | None = None,
        max_output_tokens: int = 1024,
    ) -> MossVLResult:
        """调用 POST /v1/responses（仅做 MOSS-VL 请求体组装与响应解析）。"""
        if not 1 <= int(max_output_tokens) <= MAX_OUTPUT_TOKENS_LIMIT:
            raise ValueError(f"max_output_tokens 需在 1..{MAX_OUTPUT_TOKENS_LIMIT}")
        item_types = [str(part.get("type") or "") for part in content]
        has_text = any(
            part.get("type") == "input_text" and str(part.get("text") or "").strip()
            for part in content
        )
        image_parts = item_types.count("input_image")
        video_parts = item_types.count("input_video")
        if "input_text" not in item_types or not has_text:
            raise ValueError("每次请求必须包含非空 input_text")
        if image_parts and video_parts:
            raise ValueError("图片与视频不能混传")
        if image_parts > MAX_IMAGES_PER_REQUEST:
            raise ValueError(f"单次最多 {MAX_IMAGES_PER_REQUEST} 张图片")
        if video_parts > 1:
            raise ValueError("单次最多 1 个视频")
        if not image_parts and not video_parts:
            raise ValueError("必须提供 1~5 张图片或 1 个视频")

        body = {
            "model": model or self.config.vl_model,
            "input": [{"role": "user", "content": list(content)}],
            "max_output_tokens": int(max_output_tokens),
        }
        data = await self._request_json("POST", "/v1/responses", json=body)
        texts: list[str] = []
        output = data.get("output")
        if isinstance(output, list):
            for item in output:
                if not isinstance(item, dict):
                    continue
                parts = item.get("content")
                if not isinstance(parts, list):
                    continue
                for part in parts:
                    if (
                        isinstance(part, dict)
                        and part.get("type") == "output_text"
                        and isinstance(part.get("text"), str)
                    ):
                        texts.append(part["text"].strip())
        status = str(data.get("status") or "")
        incomplete_details = data.get("incomplete_details")
        reason = ""
        if isinstance(incomplete_details, dict):
            reason = str(incomplete_details.get("reason") or "")
        usage = data.get("usage")
        return MossVLResult(
            text="\n".join(t for t in texts if t).strip(),
            status=status,
            incomplete_reason=reason,
            model=str(data.get("model") or body["model"]),
            usage=usage if isinstance(usage, dict) else {},
            response_id=str(data.get("id") or ""),
        )

    async def understand_image(
        self,
        prompt: str,
        source: MossMediaSource,
        *,
        max_output_tokens: int = 1024,
    ) -> MossVLResult:
        if not prompt.strip():
            raise ValueError("prompt 不能为空")
        media = await self._build_media_item("image", source)
        content = [{"type": "input_text", "text": prompt}, media]
        return await self.create_response(
            content=content, max_output_tokens=max_output_tokens
        )

    async def understand_images(
        self,
        prompt: str,
        sources: Sequence[MossMediaSource],
        *,
        max_output_tokens: int = 1024,
    ) -> MossVLResult:
        if not prompt.strip():
            raise ValueError("prompt 不能为空")
        if not 1 <= len(sources) <= MAX_IMAGES_PER_REQUEST:
            raise ValueError(f"images 数量需在 1..{MAX_IMAGES_PER_REQUEST}")
        content: list[dict[str, Any]] = [{"type": "input_text", "text": prompt}]
        for source in sources:
            content.append(await self._build_media_item("image", source))
        return await self.create_response(
            content=content, max_output_tokens=max_output_tokens
        )

    async def understand_video(
        self,
        prompt: str,
        source: MossMediaSource,
        *,
        max_output_tokens: int = 1024,
    ) -> MossVLResult:
        if not prompt.strip():
            raise ValueError("prompt 不能为空")
        media = await self._build_media_item("video", source)
        content = [{"type": "input_text", "text": prompt}, media]
        return await self.create_response(
            content=content, max_output_tokens=max_output_tokens
        )


__all__ = [
    "DEFAULT_API_BASE",
    "DEFAULT_LIVE_MODEL",
    "DEFAULT_VL_MODEL",
    "DEFAULT_VL_REALTIME_MODEL",
    "DEFAULT_WS_URL",
    "MossConfig",
    "MossError",
    "MossMediaSource",
    "MossVLClient",
    "MossVLResult",
]
