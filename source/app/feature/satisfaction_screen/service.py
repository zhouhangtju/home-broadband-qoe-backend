"""满意度大屏服务: 全部直查 screen_stats 库(由 static_screen_stats.py 每日预统计)。

口径: 超低满用户 = top1k 名单用户(相邻两天 real_top_1k 交集 + 保底补充),
与「最不满意用户 TOP1000」页同一数据源; 统计日期 = top1k.db 最新周期表名。
例外: 占比 ratio 为全量用户口径(all_scores), 与名单无关。
"""

import sqlite3
from datetime import datetime
from pathlib import Path

from config.database_settings import DATABASE_ROOT_DIR


def _stats_db() -> Path:
    fp = Path(DATABASE_ROOT_DIR) / "screen_stats.db"
    if not fp.exists():
        raise FileNotFoundError(
            f"{fp} 不存在, 先运行 static/static_screen_stats.py"
        )
    return fp


def _latest_stat_date(conn: sqlite3.Connection) -> str | None:
    row = conn.execute("SELECT max(stat_date) FROM trend").fetchone()
    return row[0] if row else None


def _fmt_date(d: str) -> str:
    """20260728 -> 2026-07-28 (无分隔符/已分隔均兼容)"""
    digits = "".join(c for c in d if c.isdigit())[:8]
    return datetime.strptime(digits, "%Y%m%d").strftime("%Y-%m-%d")


def get_trend() -> list[dict]:
    """超低满用户趋势: 每个统计周期(top1k 表)的人数"""
    with sqlite3.connect(_stats_db()) as conn:
        rows = conn.execute(
            "SELECT stat_date, user_cnt FROM trend ORDER BY stat_date"
        ).fetchall()
    return [{"date": _fmt_date(d), "count": int(n)} for d, n in rows]


def get_satisfaction_analysis() -> list[dict]:
    """用户占比: 不满意(质差用户) / 满意(总量-质差), 4 位小数避免四舍五入为 0"""
    with sqlite3.connect(_stats_db()) as conn:
        row = conn.execute(
            "SELECT bad_cnt, total_cnt FROM ratio"
            " WHERE stat_date = (SELECT max(stat_date) FROM ratio)"
        ).fetchone()
    if not row:
        return []
    bad, total = int(row[0]), int(row[1])
    pct = round(bad / total * 100, 4) if total else 0.0
    return [
        {"satisfaction": "不满意用户占比", "percentage": pct},
        {"satisfaction": "满意用户占比", "percentage": round(100 - pct, 4)},
    ]


def get_unsatisfied_users(district: str | None) -> list[dict]:
    """超低满用户明细: 最新 top1k 周期全名单(与 TOP1000 同源), district 按区县过滤"""
    db = _stats_db()
    with sqlite3.connect(db) as conn:
        stat_date = _latest_stat_date(conn)
        if stat_date is None:
            return []
        sql = (
            "SELECT d.user_name, d.district, d.probability,"
            " COALESCE(f.first_date, ?)"
            " FROM detail d LEFT JOIN first_appear f ON d.user_name = f.user_name"
            " WHERE d.stat_date = ?"
        )
        params: list = [stat_date, stat_date]
        if district:
            sql += " AND d.district = ?"
            params.append(district)
        sql += ' ORDER BY d."rank"'
        try:
            rows = conn.execute(sql, params).fetchall()
        except sqlite3.OperationalError as e:
            raise FileNotFoundError(
                f"{db} 缺少 detail 表, 请重跑 static/static_screen_stats.py 升级口径"
            ) from e
    return [
        {
            "user_id": u,
            "district": d,
            "score": round(float(p) * 100, 2),
            "first_appear_date": _fmt_date(fd),
        }
        for u, d, p, fd in rows
    ]


def get_district_distribution() -> list[dict]:
    """超低满用户分布: 最新 top1k 周期名单按地市"""
    with sqlite3.connect(_stats_db()) as conn:
        rows = conn.execute(
            "SELECT city, user_cnt FROM distribution"
            " WHERE stat_date = (SELECT max(stat_date) FROM distribution)"
            " ORDER BY user_cnt DESC"
        ).fetchall()
    return [{"district": c, "count": int(n)} for c, n in rows]


def get_user_static_change() -> list[dict]:
    """用户变化: top1k 最新两个周期名单 diff, 占比分母为上一周期总数"""
    with sqlite3.connect(_stats_db()) as conn:
        row = conn.execute(
            "SELECT added, removed, net, prev_total FROM change_stat"
            " WHERE stat_date = (SELECT max(stat_date) FROM change_stat)"
        ).fetchone()
    if not row:
        return []
    added, removed, net, prev_total = (int(v) for v in row)

    def pct(n: int) -> float:
        return round(n / prev_total * 100, 2) if prev_total else 0.0

    return [
        {"change_type": "新增用户", "count": added, "percentage": pct(added)},
        {"change_type": "减少用户", "count": removed, "percentage": pct(removed)},
        {"change_type": "净增用户", "count": net, "percentage": pct(net)},
    ]


def get_frequent_unsatisfied_users(district: str | None) -> dict:
    """频繁超低满 Top10: 最近 7 天名单出现次数, district 按区县过滤"""
    with sqlite3.connect(_stats_db()) as conn:
        rows = conn.execute(
            "SELECT user_name, city, district, appear_cnt, avg_probability"
            " FROM frequent_top10"
            " WHERE stat_date = (SELECT max(stat_date) FROM frequent_top10)"
            " ORDER BY appear_cnt DESC, avg_probability DESC"
        ).fetchall()
    users = [
        {
            "user_id": u,
            "unsatisfied_count": int(cnt),
            "city": c,
            "district": d,
            "avg_score": round(float(p) * 100, 2),
        }
        for u, c, d, cnt, p in rows
        if not district or d == district
    ]
    return {"top_users": users}


def get_comparison() -> list[dict]:
    """环比: top1k 最新两个统计周期(两天一周期)的人数"""
    with sqlite3.connect(_stats_db()) as conn:
        rows = conn.execute(
            "SELECT stat_date, user_cnt FROM period ORDER BY stat_date DESC LIMIT 2"
        ).fetchall()
    if not rows:
        return []
    cur = rows[0]
    result = []
    if len(rows) == 2:
        result.append(
            {"static_type": "上周期超低满用户数", "count": int(rows[1][1])}
        )
    result.append({"static_type": "当前周期超低满用户数", "count": int(cur[1])})
    return result
