#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
统计脚本: 满意度大屏(screen_stats 库)预统计, 供 satisfaction_screen 接口直查。

前置: static_2day_top1k.py 已跑(产出 top1k.db, 两天统计一次, 交集, 以统计日期为表名)。
输出: DATABASE_ROOT_DIR/screen_stats.db, 固定八张表, 按统计日期幂等刷新:

    trend          (stat_date, user_cnt)                 每个统计周期(top1k 表)的超低满人数
    period         (stat_date, user_cnt)                 每个统计周期的人数(取自 top1k 各日期表, 供环比)
    change_stat    (stat_date, prev_date, added, removed, net, ...) top1k 最新两个统计周期名单 diff
    distribution   (stat_date, city, user_cnt)           top1k 最新周期名单按地市分布
    detail         (stat_date, user_name, city, district, probability, rank) top1k 最新周期全名单明细
    ratio          (stat_date, bad_cnt, total_cnt)       不满意(质差用户) / 满意(总量-之)
    frequent_top10 (stat_date, user_name, city, district, appear_cnt, avg_probability) 窗口内 top1k 各周期出现次数 Top10
    first_appear   (user_name, first_date)               用户首次进入 top1k 名单的日期(每次全量重建)

口径: 大屏名单(趋势/用户变化/频繁清单/分布/明细)全部取 top1k 名单
     (相邻两天质差交集 + 保底补充), 与「最不满意用户 TOP1000」页同一数据源;
     统计日期 = top1k.db 最新周期表名。
     唯一例外: 占比 ratio 为全量用户口径(all_scores 表), 与名单无关。
"""

import sqlite3
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd  # noqa: E402
from config.database_settings import DATABASE_ROOT_DIR  # noqa: E402
from loguru import logger  # noqa: E402

FREQUENT_WINDOW_DAYS = 7  # 频繁超低满统计窗口

DDL = """
CREATE TABLE IF NOT EXISTS trend (
    stat_date TEXT PRIMARY KEY, user_cnt INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS period (
    stat_date TEXT PRIMARY KEY, user_cnt INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS change_stat (
    stat_date TEXT PRIMARY KEY, prev_date TEXT NOT NULL,
    added INTEGER, removed INTEGER, net INTEGER,
    prev_total INTEGER, curr_total INTEGER);
CREATE TABLE IF NOT EXISTS distribution (
    stat_date TEXT, city TEXT, user_cnt INTEGER,
    PRIMARY KEY (stat_date, city));
CREATE TABLE IF NOT EXISTS detail (
    stat_date TEXT, user_name TEXT, city TEXT, district TEXT,
    probability REAL, "rank" INTEGER,
    PRIMARY KEY (stat_date, user_name));
CREATE TABLE IF NOT EXISTS ratio (
    stat_date TEXT PRIMARY KEY, bad_cnt INTEGER, total_cnt INTEGER);
CREATE TABLE IF NOT EXISTS frequent_top10 (
    stat_date TEXT, user_name TEXT, city TEXT, district TEXT,
    appear_cnt INTEGER, avg_probability REAL,
    PRIMARY KEY (stat_date, user_name));
CREATE TABLE IF NOT EXISTS first_appear (
    user_name TEXT PRIMARY KEY, first_date TEXT NOT NULL);
"""


def _top1k_tables(top1k_db: Path) -> list[str]:
    with sqlite3.connect(top1k_db) as conn:
        return sorted(
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            if r[0].isdigit()
        )


def _total_users(root: Path, date: str) -> tuple[int, int]:
    """当天全量用户数与质差用户数(poor_quality_user=1), 各城市库合计。"""
    total = bad = 0
    for fp in (root / date).glob(f"all_scores_*_{date}.db"):
        with sqlite3.connect(fp) as conn:
            row = conn.execute(
                "SELECT count(*),"
                " COALESCE(SUM(CASE WHEN poor_quality_user = 1 THEN 1 ELSE 0 END), 0)"
                " FROM all_scores"
            ).fetchone()
            total += int(row[0]) if row else 0
            bad += int(row[1]) if row else 0
    return total, bad


def _refresh(conn: sqlite3.Connection, table: str, stat_date: str, rows: list[tuple]):
    """按统计日期删旧插新(幂等)。"""
    conn.execute(f'DELETE FROM "{table}" WHERE stat_date = ?', (stat_date,))
    if rows:
        conn.executemany(
            f'INSERT INTO "{table}" VALUES ({",".join("?" * len(rows[0]))})', rows
        )


def run() -> bool:
    """
    核心流程: 全部名单口径取自 top1k 库(与 TOP1000 页面同源), 刷新 screen_stats 八张表。
    所有异常直接抛出; 成功返回 True。
    """
    t_start = time.time()
    root = Path(DATABASE_ROOT_DIR)
    top1k_db = root / "top1k.db"
    if not top1k_db.exists():
        raise FileNotFoundError(
            f"{top1k_db} 不存在, 先运行 static_2day_top1k.py"
        )

    # ---------- top1k 周期表: 大屏全部名单口径的唯一数据源 ----------
    tables = _top1k_tables(top1k_db)
    if not tables:
        raise FileNotFoundError(
            f"{top1k_db} 中没有任何统计周期表, 先运行 static_2day_top1k.py"
        )
    top1k_stat = tables[-1]  # 最新统计周期
    stat_date = top1k_stat  # 统计日期 = 最新 top1k 周期, 与 TOP1000 页面一致
    logger.info(f"统计日期 {stat_date} | top1k 周期表 {tables}")

    top1k_dfs: dict[str, pd.DataFrame] = {}
    for table in tables:
        with sqlite3.connect(top1k_db) as t:
            top1k_dfs[table] = pd.read_sql(
                f'SELECT user_name, city, district, probability, "rank" FROM "{table}"',
                t,
            )
    latest_df = top1k_dfs[stat_date]

    db_fp = root / "screen_stats.db"
    with sqlite3.connect(db_fp) as conn:
        conn.executescript(DDL)

        # ---------- 1a. 趋势: 每个 top1k 统计周期的人数 ----------
        trend_rows = [
            (table, int(len(top1k_dfs[table]))) for table in tables
        ]
        conn.execute("DELETE FROM trend")  # 全量重建, 避免 top1k 表被删后残留旧周期
        conn.executemany("INSERT INTO trend VALUES (?, ?)", trend_rows)
        logger.info(
            f"  trend {len(trend_rows)} 个周期: "
            + ", ".join(f"{d}={n}" for d, n in trend_rows)
        )

        # ---------- 1b. 周期: 同趋势口径(供环比接口) ----------
        period_rows = list(trend_rows)
        conn.execute("DELETE FROM period")
        conn.executemany("INSERT INTO period VALUES (?, ?)", period_rows)
        logger.info(
            f"  period {len(period_rows)} 个统计周期: "
            + ", ".join(f"{d}={n}" for d, n in period_rows)
        )

        # ---------- 2. 用户变化: top1k 最新两个统计周期 diff ----------
        if len(tables) >= 2:
            prev_table = tables[-2]
            prev_users = set(top1k_dfs[prev_table]["user_name"])
            curr_users = set(top1k_dfs[top1k_stat]["user_name"])
            added, removed = len(curr_users - prev_users), len(prev_users - curr_users)
            _refresh(
                conn,
                "change_stat",
                top1k_stat,
                [
                    (
                        top1k_stat,
                        prev_table,
                        added,
                        removed,
                        len(curr_users) - len(prev_users),
                        len(prev_users),
                        len(curr_users),
                    )
                ],
            )
            logger.info(
                f"  change  {prev_table} -> {top1k_stat}: "
                f"新增 {added} / 减少 {removed} / 净增 {len(curr_users) - len(prev_users)}"
            )
        else:
            logger.warning("  change  仅 1 个 top1k 周期, 跳过")

        # ---------- 3. 分布: 最新 top1k 周期名单按地市 ----------
        n_no_city = int(latest_df["city"].isna().sum())
        if n_no_city:
            logger.warning(f"  distribution {n_no_city:,} 人 city 为空, 不计入地市分布")
        dist_rows = [
            (stat_date, city, int(n))
            for city, n in latest_df.groupby("city")["user_name"].count().items()
        ]
        _refresh(conn, "distribution", stat_date, dist_rows)
        logger.info(
            f"  distribution {len(dist_rows)} 个地市 合计 {sum(r[2] for r in dist_rows):,} 人"
        )

        # ---------- 3b. 明细: 最新 top1k 周期全名单(与 TOP1000 页面同一份名单) ----------
        detail_rows = [
            (stat_date, u, c, d, float(p), int(k) if not pd.isna(k) else 0)
            for u, c, d, p, k in latest_df[
                ["user_name", "city", "district", "probability", "rank"]
            ].itertuples(index=False, name=None)
        ]
        _refresh(conn, "detail", stat_date, detail_rows)
        logger.info(f"  detail  {len(detail_rows):,} 人")

        # ---------- 4. 占比: 不满意(质差用户) / 满意(总量-质差) ----------
        total, bad = _total_users(root, stat_date)
        _refresh(conn, "ratio", stat_date, [(stat_date, bad, total)])
        logger.info(f"  ratio 不满意(质差) {bad:,} / 总量 {total:,}")

        # ---------- 5. 频繁超低满 Top10: 窗口内 top1k 各周期出现次数 ----------
        win_start = (
            datetime.strptime(top1k_stat, "%Y%m%d")
            - timedelta(days=FREQUENT_WINDOW_DAYS - 1)
        ).strftime("%Y%m%d")
        win_tables = sorted(t for t in tables if t >= win_start)
        frames = [
            top1k_dfs[t][["user_name", "probability"]] for t in win_tables
        ]
        freq = (
            pd.concat(frames)
            .groupby("user_name")
            .agg(
                appear_cnt=("user_name", "size"),
                avg_probability=("probability", "mean"),
            )
            .sort_values(["appear_cnt", "avg_probability"], ascending=[False, False])
            .head(10)
            .reset_index()
        )
        info = top1k_dfs[top1k_stat].set_index("user_name")[["city", "district"]]
        freq_rows = [
            (
                top1k_stat,
                r.user_name,
                info.loc[r.user_name, "city"] if r.user_name in info.index else None,
                info.loc[r.user_name, "district"]
                if r.user_name in info.index
                else None,
                int(r.appear_cnt),
                float(r.avg_probability),
            )
            for r in freq.itertuples()
        ]
        _refresh(conn, "frequent_top10", top1k_stat, freq_rows)
        logger.info(
            f"  frequent  窗口 {win_tables}: Top10 出现次数 "
            f"{freq_rows[0][4] if freq_rows else '-'} 次"
        )

        # ---------- 6. 首次出现日期: 按 top1k 周期升序全量重建 ----------
        conn.execute("DELETE FROM first_appear")
        for d in tables:
            users = top1k_dfs[d]["user_name"]
            conn.executemany(
                "INSERT OR IGNORE INTO first_appear VALUES (?, ?)",
                [(u, d) for u in users],
            )
        n_first = conn.execute("SELECT count(*) FROM first_appear").fetchone()[0]
        logger.info(f"  first_appear 重建 {n_first:,} 人")

    logger.info(
        f"完成 {db_fp}  统计日期 {stat_date}  总耗时 {time.time() - t_start:.1f}s"
    )
    return True


if __name__ == "__main__":
    run()
