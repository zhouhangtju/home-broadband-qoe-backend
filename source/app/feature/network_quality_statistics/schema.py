from pydantic import BaseModel, Field

from app.base.response import SuccessResponse


class NetworkStatisticsTableRequest(BaseModel):
    """网络质量统计表格请求(与满意度表格同口径): userId 查询需同时指定 city"""

    datetime_str: str = Field(description="查询日期, 如 20260727")
    city: str | None = Field(None, description="城市名称, 空则全省")
    userId: str | None = Field(None, description="用户ID, 指定后需同时指定 city")
    pageIndex: int = Field(1, description="当前页码", ge=1)
    pageRowSize: int = Field(10, description="每页条数", ge=1, le=100)
    beginScore: float = Field(1, description="低满概率起始(1~100)")
    endScore: float = Field(100, description="低满概率结束(1~100)")


class NetworkStatisticsTableItem(BaseModel):
    userId: str = Field(description="用户ID")
    city: str = Field(description="城市")
    district: str | None = Field(None, description="区县")
    score: int = Field(description="低满概率 1~100 (probability×100)")


class NetworkStatisticsTableData(BaseModel):
    # 字段名 list 会遮蔽内建类型(且被 IDE 自动改写为小写 list 后崩溃),
    # 用 items + alias 输出同样的 "list" key
    items: list[NetworkStatisticsTableItem] = Field(
        default_factory=list, alias="list"
    )
    pageIndex: int = Field(1, description="当前页码")
    total: int = Field(0, description="总条数")


class NetworkStatisticsTableResponse(SuccessResponse):
    data: NetworkStatisticsTableData


class NetworkStatisticsDetailRequest(BaseModel):
    """网络质量详情请求: 质差用户返回性能指标与归因, 非质差用户返回空"""

    datetime_str: str = Field(description="查询日期, 如 20260727")
    userId: str = Field(description="用户ID")


class MetricItem(BaseModel):
    """单个性能指标(当前日值)"""

    name: str = Field(description="指标中文名")
    value: float | None = Field(None, description="当前值, 缺失为 null")


class AttributionData(BaseModel):
    """故障归因(joined_wide, p4 归因结果)"""

    mainFaultType: str = Field(description="主要故障类型")
    confidenceLevel: str = Field(description="置信等级(高/中)")
    confidenceBasis: str = Field(description="置信依据摘要")
    validEvidenceCount: int = Field(description="有效证据数")
    evidenceChain: str = Field(description="归因证据链详情")
    weakLightFlag: int = Field(description="弱光标记 0/1")
    routerLowRateFlag: int = Field(description="路由器低速率标记 0/1")
    meshLowProtocolFlag: int = Field(description="组网低协商标记 0/1")
    routerWeakCoverageFlag: int = Field(description="路由器弱覆盖标记 0/1")


class UserDetailData(BaseModel):
    username: str = Field(description="用户ID")
    city: str = Field(description="城市")
    district: str | None = Field(None, description="区县")
    score: int = Field(description="低满概率 1~100")
    metrics: list[MetricItem] = Field(default_factory=list, description="网络性能指标")
    attribution: AttributionData = Field(description="故障归因")


class UserDetailResponse(SuccessResponse):
    data: list[UserDetailData] = Field(
        default_factory=list, description="非质差用户为 null"
    )
