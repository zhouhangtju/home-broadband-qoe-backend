from typing import List

from pydantic import BaseModel, Field

from app.base.response import SuccessResponse


class CitySatisfactionRequest(BaseModel):
    """城市满意度请求: 返回指定城市各区县的质差/非质差用户计数"""

    datetime_str: str = Field(description="查询日期, 如 20260727")
    city: str = Field(description="城市名称")


class CitySatisfactionUnit(BaseModel):
    """满意度计数: 满意 = poor_quality_user 0, 不满意 = 1"""

    city: str | None = Field(None, description="地市名(地市级返回)")
    district: str | None = Field(None, description="区县名(区县级返回)")
    badCount: int = Field(description="不满意(质差)用户数")
    goodCount: int = Field(description="满意(非质差)用户数")
    totalCount: int = Field(description="总用户数")


class CitySatisfactionResponse(SuccessResponse):
    data: list[CitySatisfactionUnit] = Field(default_factory=list)


class SatisfactionTableRequest(BaseModel):
    """满意度表格请求: userId 查询时必须同时指定 datetime_str 与 city"""

    datetime_str: str = Field(description="查询日期, 如 20260727")
    city: str | None = Field(None, description="城市名称, 空则全省")
    userId: str | None = Field(None, description="用户ID, 指定后需同时指定 city")
    pageIndex: int = Field(1, description="当前页码", ge=1)
    pageRowSize: int = Field(10, description="每页条数", ge=1, le=100)
    beginScore: float = Field(1, description="低满概率起始(1~100)")
    endScore: float = Field(100, description="低满概率结束(1~100)")


class SatisfactionTableItem(BaseModel):
    username: str = Field(description="用户ID")
    city: str = Field(description="城市")
    district: str | None = Field(None, description="区县")
    score: int = Field(description="低满概率 1~100 (probability×100)")


class SatisfactionTableData(BaseModel):
    # 字段名 list 会遮蔽内建类型且易被 IDE 自动改写破坏, 用 items + alias
    items: List[SatisfactionTableItem] = Field(default_factory=list, alias="list")
    pageIndex: int = Field(1, description="当前页码")
    total: int = Field(0, description="总条数")


class SatisfactionTableResponse(SuccessResponse):
    data: SatisfactionTableData
