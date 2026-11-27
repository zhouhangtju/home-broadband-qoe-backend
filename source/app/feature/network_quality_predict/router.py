from fastapi import APIRouter, HTTPException

from .schema import (
    PredictedUserNetworkQualityRequest,
    PredictedUserRequest,
    PredictedUserResponse,
    UserNetworkQualityResponse,
)
from .service import get_predicted_users, get_user_network_quality

predict_router = APIRouter(prefix="/api/networkQualityPredict")


@predict_router.post("/getPredicedUserInfo", response_model=PredictedUserResponse)
def get_predicted_user(request: PredictedUserRequest):
    """预测用户名单: 城市/区县/用户过滤, 按名单排名分页"""
    try:
        data = get_predicted_users(
            datetime_str=request.datetime,
            city=request.city,
            district=request.district,
            user_id=request.userId,
            page_index=request.pageIndex,
            page_row_size=request.pageRowSize,
        )
        return PredictedUserResponse(data=data)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取预测用户失败: {e}")


@predict_router.post(
    "/getPredicedUserNetworkQuality", response_model=UserNetworkQualityResponse
)
def get_predicted_user_network_quality(request: PredictedUserNetworkQualityRequest):
    """预测用户网络质量: 当前日指标 + 后两天(T+1/T+2)预测值"""
    try:
        data = get_user_network_quality(request.datetime, request.userId)
        return UserNetworkQualityResponse(data=data)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取预测网络质量失败: {e}")
