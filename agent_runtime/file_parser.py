"""聊天附件文件解析（txt / md / csv / json / docx / pdf）。

设计口径（对齐 App 契约）：
- 只解析可被人读的文本类文档；可执行 / 二进制一律拒绝；
- 解析失败返回自然说明标记，**不假装读过**；消息仍可落库；
- 解析正文截断到 ``MAX_CHARS``，结构化摘要留给 LLM 自己整理；
- docx 用标准库 ``zipfile`` 解 `word/document.xml`，不引第三方解析库；
- pdf 走 ``pypdf``；未安装 / 解析失败时返回自然错误标记。
"""

from __future__ import annotations

import html
import io
import re
import zipfile
from typing import Any

MAX_CHARS = 12000

# 允许的扩展名（按 mime 或扩展名双重判定，拒绝可执行 / 二进制）。
ALLOWED_EXTS: frozenset[str] = frozenset(
    {"txt", "md", "markdown", "csv", "json", "pdf", "docx", "doc"}
)
TEXT_EXTS: frozenset[str] = frozenset({"txt", "md", "markdown", "csv", "json"})

# mime 前缀 / 完整类型白名单（与扩展名判定任一命中即放行）。
_ALLOWED_MIME_PREFIX: frozenset[str] = frozenset(
    {"text/", "application/json", "application/pdf", "application/msword",
     "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
)

# 解析失败自然说明（按扩展名给出贴近口吻的提示）。
_NOTE_BY_EXT: dict[str, str] = {
    "pdf": "这个 PDF 我暂时没打开",
    "docx": "这个文档我暂时读不出来",
    "doc": "这个旧版 Word 我暂时读不出来",
    "csv": "这份表格我暂时读不出来",
    "md": "这份文档我暂时读不出来",
    "txt": "这个文本我暂时读不出来",
    "json": "这份数据我暂时读不出来",
}


def _ext_of(filename: str) -> str:
    name = str(filename or "").strip().lower()
    if "." not in name:
        return ""
    return name.rsplit(".", 1)[-1]


def allowed_file(filename: str, mime: str = "") -> bool:
    """按扩展名 / mime 判定是否放行；可执行 / 二进制返回 False。"""
    ext = _ext_of(filename)
    if ext and ext not in ALLOWED_EXTS:
        return False
    mime = str(mime or "").strip().lower()
    if mime and not any(
        mime.startswith(prefix) for prefix in _ALLOWED_MIME_PREFIX
    ):
        return False
    return bool(ext or mime)


def _decode_text(data: bytes) -> str:
    for enc in ("utf-8", "gbk", "gb18030", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _strip_xml(xml: str) -> str:
    xml = re.sub(r"</w:p>", "\n", xml)
    xml = re.sub(r"<[^>]+>", "", xml)
    return html.unescape(xml)


def _parse_docx(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = zf.namelist()
        if "word/document.xml" not in names:
            raise ValueError("missing_document_xml")
        xml_bytes = zf.read("word/document.xml")
    return _strip_xml(xml_bytes.decode("utf-8", errors="replace"))


def _parse_pdf(data: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # noqa: BLE001 —— 库缺失走自然降级
        raise ValueError("pypdf_missing") from exc
    reader = PdfReader(io.BytesIO(data))
    parts: list[str] = []
    for page in reader.pages:
        try:
            parts.append(page.extract_text() or "")
        except Exception:  # noqa: BLE001 —— 单页失败不拖垮整份
            continue
    return "\n".join(parts)


def natural_note(ext: str) -> str:
    """解析失败时给角色用的自然说明。"""
    return _NOTE_BY_EXT.get(ext, "这个文件我读不出来")


def parse_file(filename: str, data: bytes, mime: str = "") -> tuple[str, str]:
    """解析附件正文。

    Returns:
        ``(text, error)``：成功时 ``error == ""``；失败时 ``text == ""``，
        ``error`` 为机器可读标记（``unsupported_type`` / ``parse_failed:<名>``）。
    """
    ext = _ext_of(filename)
    if not allowed_file(filename, mime):
        return "", f"unsupported_type:{ext or 'unknown'}"
    if not data:
        return "", "empty_file"
    try:
        if ext in TEXT_EXTS:
            text = _decode_text(data)
        elif ext == "docx":
            text = _parse_docx(data)
        elif ext == "pdf":
            text = _parse_pdf(data)
        else:
            return "", f"unsupported_type:{ext}"
    except ValueError as exc:
        return "", f"parse_failed:{exc}"
    except Exception as exc:  # noqa: BLE001 —— 兜底：任何解析异常都不假装读过
        return "", f"parse_failed:{type(exc).__name__}"
    text = (text or "").strip()
    if not text:
        return "", "empty_file"
    return text[:MAX_CHARS], ""


def file_context_block(filename: str, data: bytes, mime: str = "") -> dict[str, Any]:
    """组装注入本轮用户上下文的文本块（供聊天入站直接使用）。

    Returns:
        ``{"text": str, "parse_error": str, "filename": str}``；
        解析失败时 ``text`` 为带自然说明的占位，角色可自然说“没打开 / 读不出来”。
    """
    safe_name = str(filename or "未命名文件").strip() or "未命名文件"
    text, error = parse_file(filename, data, mime)
    if error:
        note = natural_note(_ext_of(filename))
        return {"text": f"[文件：{safe_name}]\n（{note}）", "parse_error": error, "filename": safe_name}
    return {"text": f"[文件：{safe_name}]\n{text}", "parse_error": "", "filename": safe_name}
