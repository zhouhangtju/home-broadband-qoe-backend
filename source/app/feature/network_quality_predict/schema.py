from typing import List

from pydantic import BaseModel, Field

from app.base.response import SuccessResponse


class PredictedUserRequest(BaseModel):
    """预测用户名单请求"""

    datetime: str = Field(description="查询日期, 如 20260727")
    city: str | None = Field(None, description="城市名称")
    district: str | None = Field(None, description="区县名称")
    userId: str | None = Field(None, description="用户ID, 精确匹配")
    pageIndex: int = Field(1, description="当前页码", ge=1)
    pageRowSize: int = Field(10, description="每页条数", ge=1, le=100)


class PredictedUserInfoItem(BaseModel):
    username: str = Field(description="用户ID")
    city: str = Field(description="城市")
    district: str | None = Field(None, description="区县")
    score: int = Field(description="低满概率 1~100 (probability×100)")


class PredictedUserInfoData(BaseModel):
    # 字段名 list 会遮蔽内建类型且易被 IDE 自动改写破坏, 用 items + alias
    items: List[PredictedUserInfoItem] = Field(default_factory=list, alias="list")
    pageIndex: int = Field(1, description="当前页码")
    total: int = Field(0, description="总条数")


class PredictedUserResponse(SuccessResponse):
    data: PredictedUserInfoData


class PredictedUserNetworkQualityRequest(BaseModel):
    """预测用户网络质量请求: 返回当前日指标与后两天预测值"""

    datetime: str = Field(description="查询日期, 如 20260727")
    userId: str = Field(description="用户ID")


class FeatureQualityItem(BaseModel):
    """单个特征: 当前值 + 后两天预测值"""

    name: str = Field(description="特征名(与模型特征清单一致)")
    current: float | None = Field(None, description="当前日值")
    predD1: float | None = Field(None, description="T+1 日预测值")
    predD2: float | None = Field(None, description="T+2 日预测值")


class UserNetworkQualityData(BaseModel):
    username: str = Field(description="用户ID")
    city: str = Field(description="城市")
    district: str | None = Field(None, description="区县")
    manufacturer: str | None = Field(None, description="厂商编码")
    model: str | None = Field(None, description="设备型号")
    wlanRadioType: str | None = Field(None, description="WIFI 制式")
    ssidEnable: str | None = Field(None, description="SSID 开启状态")
    features: list[FeatureQualityItem] = Field(default_factory=list)


class UserNetworkQualityResponse(SuccessResponse):
    data: UserNetworkQualityData
