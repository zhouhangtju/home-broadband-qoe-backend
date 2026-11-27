"""满意度服务: 质差/非质差计数与全量用户分页表格。

数据来源:
    DATABASE_ROOT_DIR/{日期}/all_scores_{城市}_{日期}.db   全量用户打分
口径: 满意 = poor_quality_user 0, 不满意 = poor_quality_user 1;
     低满概率 score = probability × 100 (1~100)。
"""

from pathlib import Path

from database.schema import AllScores
from database.sqlite_engine import session_scope
from sqlalchemy import func, select

from app.base.dates import resolve_date_dir


def _city_db(date_dir: Path, city: str) -> Path | None:
    """城市库文件路径, 不存在返回 None。"""
    fp = date_dir / f"all_scores_{city}_{date_dir.name}.db"
    return fp if fp.exists() else None


def _city_dbs(date_dir: Path) -> list[tuple[str, Path]]:
    """日期目录下全部 (城市, 库文件)。"""
    prefix, suffix = "all_scores_", f"_{date_dir.name}.db"
    return sorted(
        (p.name[len(prefix) : -len(suffix)], p)
        for p in date_dir.glob(f"{prefix}*{suffix}")
    )


def get_city_satisfaction(datetime_str: str, city: str) -> list[dict]:
    """地市满意度计数: 返回指定城市各区县的质差/非质差用户计数。"""
    date_dir = resolve_date_dir(datetime_str)

    fp = _city_db(date_dir, city)
    if fp is None:
        return []
    with session_scope(str(fp)) as session:
        rows = session.execute(
            select(
                AllScores.district,
                AllScores.poor_quality_user,
                func.count(),
            )
            .where(AllScores.city == city, AllScores.district.is_not(None))
            .group_by(AllScores.district, AllScores.poor_quality_user)
            .order_by(AllScores.district)
        ).all()
    counts: dict[str, dict[str, int]] = {}
    for district, poor, n in rows:
        counts.setdefault(district, {"bad": 0, "good": 0})[
            "bad" if poor == 1 else "good"
        ] = int(n)
    return [
        {
            "city": city,
            "district": district,
            "badCount": v["bad"],
            "goodCount": v["good"],
            "totalCount": v["bad"] + v["good"],
        }
        for district, v in counts.items()
    ]


def get_table(
    datetime_str: str,
    city: str | None,
    user_id: str | None,
    page_index: int,
    page_row_size: int,
    begin_score: float,
    end_score: float,
) -> dict:
    """全量用户分页表格: 低满概率降序; userId 查询需指定 city, 返回单条。"""
    date_dir = resolve_date_dir(datetime_str)
    date = date_dir.name
    # 低满概率 1~100 -> 原始概率区间
    prob_lo, prob_hi = begin_score / 100.0, end_score / 100.0

    def to_item(row: AllScores) -> dict:
        return {
            "username": row.user_name,
            "city": row.city,
            "district": row.district,
            "score": int(round(row.probability * 100)),
        }

    # ---------- 指定用户: 单条精确查询 ----------
    if user_id:
        if not city:
            raise ValueError("按用户查询时必须指定城市")
        fp = _city_db(date_dir, city)
        if fp is None:
            return {"list": [], "pageIndex": page_index, "total": 0}
        with session_scope(str(fp)) as session:
            row = session.execute(
                select(AllScores)
                .where(AllScores.city == city, AllScores.user_name == user_id)
                .limit(1)
            ).scalar_one_or_none()
        if row is None:
            return {"list": [], "pageIndex": page_index, "total": 0}
        return {"list": [to_item(row)], "pageIndex": page_index, "total": 1}

    def page_query(fp: Path, this_city: str):
        """单库分页查询: 返回 (该库符合条件的总条数, 偏移窗口内行)"""
        offset = (page_index - 1) * page_row_size
        cond = (
            AllScores.data_date == date,
            AllScores.city == this_city,
            AllScores.probability >= prob_lo,
            AllScores.probability <= prob_hi,
        )
        with session_scope(str(fp)) as session:
            total = session.execute(
                select(func.count()).select_from(AllScores).where(*cond)
            ).scalar_one()
            rows = (
                session.execute(
                    select(AllScores)
                    .where(*cond)
                    .order_by(AllScores.rank)
                    .limit(offset + page_row_size)
                )
                .scalars()
                .all()
            )
        return int(total), rows[offset:]

    # ---------- 单城市分页 ----------
    if city:
        fp = _city_db(date_dir, city)
        if fp is None:
            return {"list": [], "pageIndex": page_index, "total": 0}
        total, rows = page_query(fp, city)
        items = [to_item(r) for r in rows]
    else:
        # ---------- 全省: 各库按 rank 取窗口后归并 ----------
        total, merged = 0, []
        for name, fp in _city_dbs(date_dir):
            t, rows = page_query(fp, name)
            total += t
            merged.extend(rows)
        merged.sort(key=lambda r: r.rank)  # rank 升序 = 低满概率降序
        items = [
            to_item(r)
            for r in merged[
                (page_index - 1) * page_row_size : page_index * page_row_size
            ]
        ]

    return {"list": items, "pageIndex": page_index, "total": total}
