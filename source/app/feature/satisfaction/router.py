from fastapi import APIRouter, HTTPException

from .schema import (
    CitySatisfactionRequest,
    CitySatisfactionResponse,
    SatisfactionTableRequest,
    SatisfactionTableResponse,
)
from .service import get_city_satisfaction, get_table

router = APIRouter(prefix="/api/satisfaction")


@router.post("/getCitySatisfaction", response_model=CitySatisfactionResponse)
async def get_city_satisfaction_api(request: CitySatisfactionRequest):
    """地市满意度: 返回指定城市各区县的质差/非质差用户计数"""
    try:
        data = get_city_satisfaction(request.datetime_str, request.city)
        return CitySatisfactionResponse(data=data)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取地市满意度失败: {e}")


@router.post("/getListTableData", response_model=SatisfactionTableResponse)
async def get_satisfaction_list_table_data(request: SatisfactionTableRequest):
    """满意度表格: 全量用户分页, 低满概率降序; userId 查询需同时指定日期和城市"""
    try:
        data = get_table(
            datetime_str=request.datetime_str,
            city=request.city,
            user_id=request.userId,
            page_index=request.pageIndex,
            page_row_size=request.pageRowSize,
            begin_score=request.beginScore,
            end_score=request.endScore,
        )
        return SatisfactionTableResponse(data=data)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取满意度表格失败: {e}")
