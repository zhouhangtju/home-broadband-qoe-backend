"""FastAPI 应用入口。

用法(在 source 目录下):
    uvicorn main_app:app --host 0.0.0.0 --port 10000
访问 http://<host>:10000/ 即前端页面, /api/* 为后端接口。
"""

from pathlib import Path

from app.feature.common.router import router as common_router
from app.feature.network_quality_predict.router import (
    predict_router as network_quality_predict_router,
)
from app.feature.network_quality_statistics.router import (
    router as network_quality_statistics_router,
)
from app.feature.satisfaction.router import router as satisfaction_router
from app.feature.satisfaction_screen.router import router as satisfaction_screen_router
from app.feature.satisfaction_top1k.router import router as satisfaction_top1k_router
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

app = FastAPI(title="满意度后端服务")

# ---------- 后端接口 ----------
# 公共接口: 城市/区县选项
app.include_router(common_router)
# 满意度: 地市满意度计数 / 用户表格
app.include_router(satisfaction_router)
# 满意度大屏: 趋势/占比/明细/分布/变化/频繁Top10/环比(直查 screen_stats 库)
app.include_router(satisfaction_screen_router)
# top1k: 连续两天质差名单(分页 + CSV 导出)
app.include_router(satisfaction_top1k_router)
# 网络质量预测: 预测用户名单 / 后两天的网络质量预测
app.include_router(network_quality_predict_router)
# 网络质量统计: 用户表格(同满意度口径) / 质差用户网络质量详情
app.include_router(network_quality_statistics_router)

# ---------- 前端静态资源(source/static 为前端构建产物, 相对运行目录 source/) ----------
STATIC_DIR = Path("static")


@app.get("/", include_in_schema=False)
async def index():
    """前端首页"""
    return FileResponse(STATIC_DIR / "index.html")


# index.html 以绝对路径引用 /js /css /img /fonts /static
for _sub in ("js", "css", "img", "fonts", "static"):
    _dir = STATIC_DIR / _sub
    if _dir.is_dir():
        app.mount(f"/{_sub}", StaticFiles(directory=_dir), name=_sub)


@app.get("/{full_path:path}", include_in_schema=False)
async def spa_fallback(full_path: str):
    """其余 GET: 命中静态文件直接返回(如 favicon.ico), 否则回退 index.html(SPA 路由)"""
    fp = (STATIC_DIR / full_path).resolve()
    if fp.is_file() and str(fp).startswith(str(STATIC_DIR)):
        return FileResponse(fp)
    return FileResponse(STATIC_DIR / "index.html")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
