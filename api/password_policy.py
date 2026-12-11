import re
from typing import Annotated

from fastapi import HTTPException
from pydantic import StringConstraints

PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128
PasswordStr = Annotated[
    str,
    StringConstraints(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH),
]
def validate_password_strength(password: str) -> str | None:
    if len(password) < PASSWORD_MIN_LENGTH:
        return f"密码长度至少{PASSWORD_MIN_LENGTH}位"
    if not re.search(r"[A-Za-z]", password):
        return "密码必须包含字母"
    if not re.search(r"\d", password):
        return "密码必须包含数字"
    return None
def ensure_password_strength(password: str) -> None:
    error = validate_password_strength(password)
    if error:
        raise HTTPException(status_code=422, detail=error)
