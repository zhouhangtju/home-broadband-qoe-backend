from pydantic import BaseModel, Field

from app.base.response import SuccessResponse


class GetCityRequest(BaseModel):
    datetime_str: str = Field(description="需要查询的日期, 如 20260727")


class GetCityUnit(BaseModel):
    """城市下拉选项, name 与 value 同为城市名, 供前端级联组件使用"""
    name: str = Field(description="城市名称")
    value: str = Field(description="城市取值(城市名称)")


class GetCityResponse(SuccessResponse):
    data: list[GetCityUnit] = Field(default_factory=list, description="城市列表")


class GetAllDistrictRequest(BaseModel):
    datetime_str: str = Field(description="需要查询的日期, 如 20260727")
    city: str = Field(description="城市")


class GetAllDistrictResponse(SuccessResponse):
    data: list[str] = Field(default_factory=list, description="区县列表")
    total: int = Field(default=0, description="区县总数")


class GetAvailableDatesResponse(SuccessResponse):
    data: list[str] = Field(default_factory=list, description="有数据的日期列表(YYYYMMDD, 升序)")
    total: int = Field(default=0, description="日期数")
