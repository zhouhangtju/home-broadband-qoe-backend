from fastapi import APIRouter, HTTPException

from app.base.response import SuccessResponse

from .schema import (
    NetworkStatisticsDetailRequest,
    NetworkStatisticsTableRequest,
    NetworkStatisticsTableResponse,
    UserDetailResponse,
)
from .service import get_statistics_table, get_user_detail

router = APIRouter(prefix="/api/network_quality_statistics")


@router.post("/getBlockList")
async def get_block_list():
    """获取区块统计数据(总体网络质量/同比/环比, 暂为占位数据)"""
    data = [
        {
            "name": "总体网络质量",
            "value": "92.6",
            "compareValue": "1.8",
            "compareIndexName": "较上月",
            "compareChangeType": "up",
        },
        {
            "name": "同比增长",
            "value": "4.2",
            "compareValue": "1.5",
            "compareIndexName": "较去年同期",
            "compareChangeType": "up",
        },
        {
            "name": "环比增长",
            "value": "1.8",
            "compareValue": "0.6",
            "compareIndexName": "较上月",
            "compareChangeType": "down",
        },
    ]
    try:
        return SuccessResponse(data=data)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取区块统计数据失败: {str(e)}")


@router.post("/getListTableData", response_model=NetworkStatisticsTableResponse)
async def get_network_statistics_list_table_data(
    request: NetworkStatisticsTableRequest,
):
    """网络质量统计表格: 逻辑同满意度表格(全量用户分页, 低满概率降序)"""
    try:
        data = get_statistics_table(
            datetime_str=request.datetime_str,
            city=request.city,
            user_id=request.userId,
            page_index=request.pageIndex,
            page_row_size=request.pageRowSize,
            begin_score=request.beginScore,
            end_score=request.endScore,
        )
        return NetworkStatisticsTableResponse(data=data)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取网络统计表格失败: {e}")


@router.post("/getSatisfactionListTableData", response_model=UserDetailResponse)
async def get_net_satisfaction_list_table_data(
    request: NetworkStatisticsDetailRequest,
):
    """用户网络质量详情: 质差用户返回性能指标+归因(单元素列表), 非质差用户 data 为空列表"""
    try:
        data = get_user_detail(request.datetime_str, request.userId)
        return UserDetailResponse(data=data)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取网络质量详情失败: {e}")
