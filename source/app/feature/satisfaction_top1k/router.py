from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from .schema import Top1KBadUserRequest, Top1KBadUserResponse, Top1KExportRequest
from .service import export_top_1k_csv, get_top_1k

router = APIRouter()


@router.post("/api/top_1k_bad_user", response_model=Top1KBadUserResponse)
async def get_top_1k_bad_user(request: Top1KBadUserRequest):
    """top1k 名单分页: 来自 top1k 库(统计日期为表名), 按城市/区县过滤"""
    try:
        data = get_top_1k(
            datetime_str=request.datetime_str,
            city=request.city,
            district=request.district,
            page_index=request.pageIndex,
            page_row_size=request.pageRowSize,
        )
        return Top1KBadUserResponse(data=data)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取top1k名单失败: {e}")


@router.post("/api/top_1k_bad_user/export")
async def export_top_1k_bad_user(request: Top1KExportRequest):
    """导出 top1k 名单为 CSV(全部匹配行, 中文表头)"""
    try:
        csv_text = export_top_1k_csv(
            datetime_str=request.datetime_str,
            city=request.city,
            district=request.district,
        )
        date = request.datetime_str[:8]
        return StreamingResponse(
            iter([csv_text]),
            media_type="text/csv",
            headers={
                "Content-Disposition": f'attachment; filename="top_1k_{date}.csv"'
            },
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"导出top1k名单失败: {e}")
