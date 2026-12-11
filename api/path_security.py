import re


def sanitize_id(value: str, max_length: int = 128) -> str:
    if not value:
        return ""
    cleaned = re.sub(r'[^\w\-]', '', value)[:max_length]
    return cleaned
