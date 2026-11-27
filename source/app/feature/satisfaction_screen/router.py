from fastapi import APIRouter, HTTPException

from .schema import (
    ComparisonResponse,
    DistrictResponse,
    FrequentUserResponse,
    SatisfactionResponse,
    TrendResponse,
    UnsatisfiedUserResponse,
    UserChangeResponse,
)
from .service import (
    get_comparison,
    get_district_distribution,
    get_frequent_unsatisfied_users,
    get_satisfaction_analysis,
    get_trend,
    get_unsatisfied_users,
    get_user_static_change,
)

router = APIRouter(prefix="/api/user-static")


def _handle(fn, name: str):
    try:
        return fn()
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取{name}失败: {e}")


# 左上: 超低满用户趋势
@router.get("/trend", response_model=TrendResponse)
async def trend():
    """按统计周期返回超低满用户数(top1k 各日期表)"""
    return _handle(lambda: TrendResponse(data=get_trend()), "趋势数据")


# 左中: 满意度占比(不满意/满意)
@router.get("/satisfaction-analysis", response_model=SatisfactionResponse)
async def satisfaction_analysis():
    """不满意(real_top_1k) / 满意(总量-名单) 占比"""
    return _handle(
        lambda: SatisfactionResponse(data=get_satisfaction_analysis()), "满意度占比"
    )


# 左下: 超低满用户明细
@router.get("/unsatisfied-users", response_model=UnsatisfiedUserResponse)
async def unsatisfied_users(district: str | None = None):
    """最新 top1k 周期全名单, district 按区县过滤"""
    return _handle(
        lambda: UnsatisfiedUserResponse(
            data=get_unsatisfied_users(district)
        ),
        "用户明细",
    )


# 中间: 地图分布
@router.get("/district-distribution", response_model=DistrictResponse)
async def district_distribution():
    """最新统计日期按地市的超低满用户数"""
    return _handle(
        lambda: DistrictResponse(data=get_district_distribution()), "地区分布"
    )


# 右上: 用户变化情况
@router.get("/user_static_change", response_model=UserChangeResponse)
async def user_static_change():
    """real_top_1k 最新两天名单 diff(新增/减少/净增)"""
    return _handle(
        lambda: UserChangeResponse(data=get_user_static_change()), "用户变化"
    )


# 右中: 频繁超低满用户 Top10
@router.get("/frequent-unsatisfied-users", response_model=FrequentUserResponse)
async def frequent_unsatisfied_users(district: str | None = None):
    """最近 7 天名单出现次数 Top10, district 按区县过滤"""
    return _handle(
        lambda: FrequentUserResponse(
            data=get_frequent_unsatisfied_users(district)
        ),
        "频繁超低满用户",
    )


# 右下: 用户数量环比对比
@router.get("/comparison", response_model=ComparisonResponse)
async def comparison():
    """top1k 最新两个统计周期的超低满用户数"""
    return _handle(
        lambda: ComparisonResponse(data=get_comparison()), "环比对比"
    )
