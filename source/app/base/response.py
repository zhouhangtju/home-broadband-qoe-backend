from typing import Any

from pydantic import BaseModel


class SuccessResponse(BaseModel):
    code: int = 200
    msg: str = "ok"
    data: Any = None


class FailureResponse(BaseModel):
    code: int = 500
    msg: str
    data: dict = {}
