from fastapi import APIRouter, HTTPException

from .schema import (
    GetAllDistrictRequest,
    GetAllDistrictResponse,
    GetAvailableDatesResponse,
    GetCityRequest,
    GetCityResponse,
)
from .service import (
    get_available_dates,
    get_cities,
    get_districts,
    get_top1k_available_dates,
)

router = APIRouter(prefix="/api/common")


@router.post("/getCity", response_model=GetCityResponse)
async def get_city(request: GetCityRequest):
    """按日期返回有数据的城市列表"""
    try:
        cities = get_cities(request.datetime_str)
        return GetCityResponse(data=[{"name": c, "value": c} for c in cities])
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取城市列表失败: {e}")


@router.post("/getAllDistrict", response_model=GetAllDistrictResponse)
async def get_all_district(request: GetAllDistrictRequest):
    """按日期+城市返回区县列表"""
    try:
        districts = get_districts(request.datetime_str, request.city)
        return GetAllDistrictResponse(data=districts, total=len(districts))
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取区县列表失败: {e}")


@router.post("/getAvailableDates", response_model=GetAvailableDatesResponse)
async def get_available_dates_api():
    """返回有数据的日期列表(前端日期选择器可选项)"""
    try:
        dates = get_available_dates()
        return GetAvailableDatesResponse(data=dates, total=len(dates))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取可用日期失败: {e}")


@router.post("/getTop1kAvailableDates", response_model=GetAvailableDatesResponse)
async def get_top1k_available_dates_api():
    """返回 top1k 页面可用日期(top1k 库的统计周期表名, 如 20260728)"""
    try:
        dates = get_top1k_available_dates()
        return GetAvailableDatesResponse(data=dates, total=len(dates))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取top1k可用日期失败: {e}")
