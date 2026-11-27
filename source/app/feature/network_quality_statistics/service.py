"""网络质量统计服务: 用户表格(同满意度口径) + 质差用户网络质量详情。

数据来源:
    DATABASE_ROOT_DIR/{日期}/all_scores_{城市}_{日期}.db   全量用户打分(表格用)
    DATABASE_ROOT_DIR/{日期}/joined_wide_{日期}.db        质差名单(详情用, 单库含全部城市)
口径: 低满概率 score = probability × 100 (1~100);
     详情仅质差名单内用户返回(单元素列表), 非质差(不在名单)返回空列表。
"""

from database.schema import TopUsersWide
from database.sqlite_engine import session_scope
from predict.timeseries.predict import FEATURE_ALIAS
from sqlalchemy import select

from app.base.dates import resolve_date_dir
from app.feature.network_quality_predict.service import (
    FEATURE_NAME_CN,
    metric_display_name,
    metric_display_value,
)
from app.feature.satisfaction.service import get_table  # 表格逻辑同满意度口径


def get_statistics_table(
    datetime_str: str,
    city: str | None,
    user_id: str | None,
    page_index: int,
    page_row_size: int,
    begin_score: float,
    end_score: float,
) -> dict:
    """表格同满意度口径, 行内用户字段按本页面对外契约输出为 userId。"""
    data = get_table(
        datetime_str=datetime_str,
        city=city,
        user_id=user_id,
        page_index=page_index,
        page_row_size=page_row_size,
        begin_score=begin_score,
        end_score=end_score,
    )
    for item in data["list"]:
        item["userId"] = item.pop("username")
    return data


def get_user_detail(datetime_str: str, user_id: str) -> list[dict]:
    """质差用户: 返回性能指标 + 归因的单元素列表; 非质差用户返回空列表。"""
    date_dir = resolve_date_dir(datetime_str)
    date = date_dir.name

    # joined_wide 单库含全部城市的质差名单, 无需指定城市
    jw_fp = date_dir / f"joined_wide_{date}.db"
    if not jw_fp.exists():
        raise FileNotFoundError(f"{date} 没有质差名单库: {jw_fp}")
    with session_scope(str(jw_fp)) as session:
        t = session.execute(
            select(TopUsersWide)
            .where(TopUsersWide.data_date == date, TopUsersWide.user_name == user_id)
            .limit(1)
        ).scalar_one_or_none()
    if t is None:
        return []  # 非质差用户不在名单中, 返回空

    # joined_wide 只保留了名单表里的性能列(无 PORT_SPEED/WIFI_DISTRUB 等恒定列)
    # 指标名带单位、数值保留 2 位小数, 与网络质量预测详情页口径一致
    metrics = [
        {
            "name": metric_display_name(f),
            "value": metric_display_value(getattr(t, col, None)),
        }
        for f, col in FEATURE_ALIAS.items()
        if hasattr(t, col)
    ]
    metrics += [
        {
            "name": metric_display_name(f),
            "value": metric_display_value(getattr(t, f, None)),
        }
        for f in FEATURE_NAME_CN
        if f.startswith("prof_") and hasattr(t, f)
    ]
    attribution = {
        "mainFaultType": t.main_fault_type,
        "confidenceLevel": t.confidence_level,
        "confidenceBasis": t.confidence_basis,
        "validEvidenceCount": t.valid_evidence_count,
        "evidenceChain": t.evidence_chain,
        "weakLightFlag": t.weak_light_flag,
        "routerLowRateFlag": t.router_low_rate_flag,
        "meshLowProtocolFlag": t.mesh_low_protocol_flag,
        "routerWeakCoverageFlag": t.router_weak_coverage_flag,
    }
    return [
        {
            "username": t.user_name,
            "city": t.city,
            "district": t.district,
            "score": int(round(t.probability * 100)),
            "metrics": metrics,
            "attribution": attribution,
        }
    ]
