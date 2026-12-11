from __future__ import annotations

import base64
import binascii

_SIGNATURES: list[tuple[bytes, str]] = [
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"RIFF", "image/webp"),
    (b"BM", "image/bmp"),
]
DEFAULT_MIME = "image/jpeg"
def sniff_mime(raw: bytes) -> str:
    if raw.startswith(b"RIFF") and b"WEBP" not in raw[:16]:
        return DEFAULT_MIME
    for sig, mime in _SIGNATURES:
        if raw.startswith(sig):
            return mime
    return DEFAULT_MIME
def to_data_url(image_data: str) -> str | None:
    if not image_data or not isinstance(image_data, str):
        return None
    s = image_data.strip()
    if s.startswith("data:"):
        return s
    if s.startswith(("http://", "https://")):
        return s
    try:
        raw = base64.b64decode(s, validate=False)
    except (binascii.Error, ValueError):
        return None
    if not raw:
        return None
    mime = sniff_mime(raw)
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"
def build_image_part(image_data: str) -> dict | None:
    url = to_data_url(image_data)
    if not url:
        return None
    return {"type": "image_url", "image_url": {"url": url}}
def build_attachments(image_datas: list[str]) -> list[dict]:
    parts = []
    for d in image_datas:
        part = build_image_part(d)
        if part:
            parts.append(part)
    return parts
