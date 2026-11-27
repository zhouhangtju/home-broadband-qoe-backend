from pydantic import BaseModel, Field

from app.base.response import SuccessResponse


class TrendData(BaseModel):
    date: str = Field(description="统计日期 YYYY-MM-DD")
    count: int = Field(description="超低满用户数")


class TrendResponse(SuccessResponse):
    data: list[TrendData] = Field(default_factory=list)


class SatisfactionData(BaseModel):
    satisfaction: str = Field(description="不满意用户占比 / 满意用户占比")
    percentage: float = Field(description="百分比(%), 2 位小数")


class SatisfactionResponse(SuccessResponse):
    data: list[SatisfactionData] = Field(default_factory=list)


class UnsatisfiedUserData(BaseModel):
    user_id: str = Field(description="用户账号")
    district: str | None = Field(None, description="区县")
    score: float = Field(description="低满概率 1~100")
    first_appear_date: str = Field(description="首次进入名单日期 YYYY-MM-DD")


class UnsatisfiedUserResponse(SuccessResponse):
    data: list[UnsatisfiedUserData] = Field(default_factory=list)


class DistrictData(BaseModel):
    district: str = Field(description="地市名称")
    count: int = Field(description="该地市超低满用户数")


class DistrictResponse(SuccessResponse):
    data: list[DistrictData] = Field(default_factory=list)


class UserChangeData(BaseModel):
    change_type: str = Field(description="新增用户 / 减少用户 / 净增用户")
    count: int = Field(description="用户数")
    percentage: float = Field(description="占上一周期用户总数百分比(%)")


class UserChangeResponse(SuccessResponse):
    data: list[UserChangeData] = Field(default_factory=list)


class FrequentUserData(BaseModel):
    user_id: str = Field(description="用户账号")
    unsatisfied_count: int = Field(description="最近 7 天进入名单次数")
    city: str | None = Field(None, description="地市")
    district: str | None = Field(None, description="区县")
    avg_score: float = Field(description="平均低满概率 1~100")


class FrequentUserTopData(BaseModel):
    top_users: list[FrequentUserData] = Field(
        default_factory=list, description="Top10 用户列表"
    )


class FrequentUserResponse(SuccessResponse):
    data: FrequentUserTopData


class ComparisonData(BaseModel):
    static_type: str = Field(description="上周期超低满用户数 / 当前周期超低满用户数")
    count: int = Field(description="用户数")


class ComparisonResponse(SuccessResponse):
    data: list[ComparisonData] = Field(default_factory=list)
