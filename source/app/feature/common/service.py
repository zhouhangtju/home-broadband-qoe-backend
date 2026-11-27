"""公共查询服务: 按日期提供城市/区县选项与可用日期列表。

数据来源: DATABASE_ROOT_DIR/{日期}/all_scores_{城市}_{日期}.db
城市取自库文件名, 区县取自对应城市库 all_scores 表的 distinct district。
日期目录不存在时抛 FileNotFoundError(见 app/base/dates.py)。
"""

from pathlib import Path

from config.database_settings import DATABASE_ROOT_DIR
from database.schema import AllScores
from database.sqlite_engine import session_scope
from sqlalchemy import select

from app.base.dates import resolve_date_dir

_date_dir = resolve_date_dir


def get_available_dates() -> list[str]:
    """有数据的日期列表: DATABASE_ROOT_DIR 下非空日期目录, 升序。"""
    root = Path(DATABASE_ROOT_DIR)
    if not root.is_dir():
        return []
    return sorted(
        p.name
        for p in root.iterdir()
        if p.is_dir() and p.name.isdigit() and len(p.name) == 8 and any(p.iterdir())
    )


def get_top1k_available_dates() -> list[str]:
    """top1k 页面可用日期: top1k 库中以统计日期命名的表, 升序。"""
    import sqlite3

    db_fp = Path(DATABASE_ROOT_DIR) / "top1k.db"
    if not db_fp.exists():
        return []
    with sqlite3.connect(db_fp) as conn:
        tables = [
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            if r[0].isdigit() and len(r[0]) == 8
        ]
    return sorted(tables)


def get_cities(datetime_str: str) -> list[str]:
    """指定日期下有数据的城市列表(从城市库文件名解析)。"""
    date_dir = _date_dir(datetime_str)
    date = date_dir.name
    prefix, suffix = "all_scores_", f"_{date}.db"
    cities = [
        p.name[len(prefix) : -len(suffix)] for p in date_dir.glob(f"{prefix}*{suffix}")
    ]
    return sorted(cities)


def get_districts(datetime_str: str, city: str) -> list[str]:
    """指定日期/城市下的区县列表(取自城市库 distinct district)。"""
    date_dir = _date_dir(datetime_str)
    date = date_dir.name
    db_fp = date_dir / f"all_scores_{city}_{date}.db"
    if not db_fp.exists():
        return []
    with session_scope(str(db_fp)) as session:
        rows = session.execute(
            select(AllScores.district)
            .where(AllScores.city == city, AllScores.district.is_not(None))
            .distinct()
            .order_by(AllScores.district)
        ).scalars()
        return list(rows)
