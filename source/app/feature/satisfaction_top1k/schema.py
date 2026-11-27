from typing import List, Optional

from pydantic import BaseModel, Field

from app.base.response import SuccessResponse


class Top1KBadUserRequest(BaseModel):
    """top1k 名单请求: 表名 = 统计日期(static_2day_top1k 产出)"""

    datetime_str: str = Field(description="统计日期, 如 20260728")
    pageIndex: int = Field(1, description="当前页码", ge=1)
    pageRowSize: int = Field(10, description="每页条数", ge=1, le=100)
    city: Optional[str] = Field(None, description="城市名称")
    district: Optional[str] = Field(None, description="区县名称")


class Top1KBadUserItem(BaseModel):
    username: str = Field(description="用户ID")
    city: str = Field(description="城市")
    district: str | None = Field(None, description="区县")
    score: int = Field(description="低满概率 1~100 (probability×100)")
    predictCnt: int | None = Field(
        None, description="过去一个月被系统预测不满意的次数(含当天); 旧数据无此列时为 null"
    )


class Top1KBadUserData(BaseModel):
    # 字段名 list 会遮蔽内建类型且易被 IDE 自动改写破坏, 用 items + alias
    items: List[Top1KBadUserItem] = Field(default_factory=list, alias="list")
    pageIndex: int = Field(1, description="当前页码")
    total: int = Field(0, description="总条数")


class Top1KBadUserResponse(SuccessResponse):
    data: Top1KBadUserData


class Top1KExportRequest(BaseModel):
    """top1k 名单导出请求: 与列表同源同过滤, 导出全部匹配行为 CSV"""

    datetime_str: str = Field(description="统计日期, 如 20260728")
    city: Optional[str] = Field(None, description="城市名称")
    district: Optional[str] = Field(None, description="区县名称")
