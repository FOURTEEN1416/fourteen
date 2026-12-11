from __future__ import annotations

import base64
import io
import json
import logging
from typing import Any

logger = logging.getLogger("shisi.character.png_codec")
CHARA_KEYWORD = "chara"
try:
    from PIL import Image
    from PIL.PngImagePlugin import PngInfo
    HAS_PIL = True
except ImportError:
    HAS_PIL = False
class PNGCodecError(Exception):
    pass
def is_png(data: bytes) -> bool:
    return data[:8] == b"\x89PNG\r\n\x1a\n"
def extract_card_from_png(data: bytes) -> dict[str, Any]:
    if not HAS_PIL:
        raise PNGCodecError("Pillow 未安装，无法解析 PNG（pip install Pillow）")
    if not is_png(data):
        raise PNGCodecError("不是有效的 PNG 文件")
    try:
        img = Image.open(io.BytesIO(data))
    except Exception as e:  # noqa: BLE001
        raise PNGCodecError(f"PNG 解析失败: {e}") from e
    text_chunks: dict[str, str] = {}
    if hasattr(img, "text") and img.text:
        text_chunks = {str(k): str(v) for k, v in dict(img.text).items()}
    else:
        if hasattr(img, "info") and img.info:
            text_chunks = {str(k): str(v) for k, v in img.info.items() if isinstance(v, str)}
    if CHARA_KEYWORD not in text_chunks:
        raise PNGCodecError(
            f"PNG 中未找到 tEXt chunk '{CHARA_KEYWORD}'（非 SillyTavern 角色卡）"
        )
    b64_value = text_chunks[CHARA_KEYWORD]
    try:
        json_bytes = base64.b64decode(b64_value)
    except Exception as e:  # noqa: BLE001
        raise PNGCodecError(f"base64 解码失败: {e}") from e
    try:
        return json.loads(json_bytes.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise PNGCodecError(f"JSON 解析失败: {e}") from e
def embed_card_to_png(
    card_data: dict[str, Any],
    image_bytes: bytes | None = None,
    width: int = 400,
    height: int = 600,
    color: tuple[int, int, int] = (30, 30, 45),
) -> bytes:
    if not HAS_PIL:
        raise PNGCodecError("Pillow 未安装，无法生成 PNG（pip install Pillow）")
    if image_bytes is not None:
        if not is_png(image_bytes):
            raise PNGCodecError("提供的底图不是有效的 PNG")
        try:
            img: Image.Image = Image.open(io.BytesIO(image_bytes))
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGB")
        except Exception as e:  # noqa: BLE001
            raise PNGCodecError(f"底图解析失败: {e}") from e
    else:
        img = Image.new("RGB", (width, height), color)
    json_str = json.dumps(card_data, ensure_ascii=False)
    b64_value = base64.b64encode(json_str.encode("utf-8")).decode("ascii")
    pnginfo = PngInfo()
    pnginfo.add_text(CHARA_KEYWORD, b64_value, zip=False)
    out = io.BytesIO()
    img.save(out, format="PNG", pnginfo=pnginfo)
    result = out.getvalue()
    logger.debug(
        "PNG 角色卡已嵌入: %s bytes, name=%s",
        len(result),
        card_data.get("data", {}).get("name", card_data.get("name", "?")),
    )
    return result
def has_chara_chunk(data: bytes) -> bool:
    try:
        extract_card_from_png(data)
        return True
    except PNGCodecError:
        return False
