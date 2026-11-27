"""top1k 名单服务: 连续两天质差名单统计表(static_2day_top1k 产出)。

数据来源: DATABASE_ROOT_DIR/top1k.db, 以统计日期为表名(如 "20260728")。
口径: 低满概率 score = probability × 100 (1~100)。
"""

import io
import sqlite3
from pathlib import Path

import pandas as pd

from config.database_settings import DATABASE_ROOT_DIR

# 导出 CSV 的列: parquet 列名 -> 中文表头
EXPORT_COLUMNS = {
    "user_name": "用户ID",
    "city": "城市",
    "district": "区县",
    "probability": "低满概率",
    "confidence_level": "置信等级",
    "predict_cnt": "近30天预测次数",
}


def _load_table(datetime_str: str) -> pd.DataFrame:
    """读取 top1k 库中统计日期对应的表, 不存在则抛 FileNotFoundError。"""
    db_fp = Path(DATABASE_ROOT_DIR) / "top1k.db"
    if not db_fp.exists():
        raise FileNotFoundError(f"top1k 库不存在: {db_fp} (先运行 static_2day_top1k)")
    date = datetime_str[:8]
    with sqlite3.connect(db_fp) as conn:
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if date not in tables:
            raise FileNotFoundError(
                f"top1k 库中没有统计日期 {date} 的表, 现有表: {sorted(tables)}"
            )
        return pd.read_sql(f'SELECT * FROM "{date}"', conn)


def _filter(df: pd.DataFrame, city: str | None, district: str | None) -> pd.DataFrame:
    if city:
        df = df[df["city"] == city]
    if district:
        df = df[df["district"] == district]
    return df.sort_values("rank")


def get_top_1k(
    datetime_str: str,
    city: str | None,
    district: str | None,
    page_index: int,
    page_row_size: int,
) -> dict:
    """top1k 名单分页: 城市/区县过滤, 按名单排名升序。"""
    df = _filter(_load_table(datetime_str), city, district)
    total = len(df)
    page = df.iloc[(page_index - 1) * page_row_size : page_index * page_row_size]
    items = []
    for r in page.itertuples():
        # 旧 top1k 表无 predict_cnt 列, 兼容输出 null
        cnt = getattr(r, "predict_cnt", None)
        items.append(
            {
                "username": r.user_name,
                "city": r.city,
                "district": r.district,
                "score": int(round(r.probability * 100)),
                "predictCnt": None if cnt is None or pd.isna(cnt) else int(cnt),
            }
        )
    return {"list": items, "pageIndex": page_index, "total": total}


def export_top_1k_csv(datetime_str: str, city: str | None, district: str | None) -> str:
    """导出全部匹配行为 CSV 文本(中文表头, utf-8-sig 便于 Excel 打开)。"""
    df = _filter(_load_table(datetime_str), city, district)
    # 旧表可能没有 predict_cnt 列, 只导出实际存在的列
    cols = [c for c in EXPORT_COLUMNS if c in df.columns]
    out = df[cols].rename(columns=EXPORT_COLUMNS)
    buf = io.StringIO()
    out.to_csv(buf, index=False, encoding="utf-8-sig")
    return buf.getvalue()
