#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
统计脚本: 连续两天在质差名单(real_top_1k)中的用户 → top1k 库。

数据来源: DATABASE_ROOT_DIR/{日期}/real_top_1k_{日期}.parquet
输出: DATABASE_ROOT_DIR/top1k.db, 以统计日期(最近一天)为表名, 如表 "20260728"

取数规则:
    最近两天有相邻数据(如 20260727+20260728) -> 取两天名单的交集用户
    没有相邻数据                          -> 退化为最近 1 天的全部用户

保底补充 (与入库阶段 insertdb/p3_make_top_1k.py 同规则, 改动时两处同步):
    交集人数 < 150   -> 从当天名单中"未进交集"的人里随机补 200~300 人
    交集人数 >= 150  -> 随机补 300~400 人
    补充池不足则全取。种子取统计日期, 重跑结果一致。
    原因: 保底人员是入库阶段按批次随机抽的, 两天几乎不重合, 单纯取交集会把
    他们全部滤掉, 页面上的人数远小于当天真实名单量级。

行内容取统计日期当天名单的全部列: 打分 + 性能指标 + 质差原因/归因。
可重复执行: 同日期表先删后建。
"""

import random
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
from config.database_settings import DATABASE_ROOT_DIR  # noqa: E402
from loguru import logger

# 名单保底补充规则, 与 insertdb/p3_make_top_1k.py 保持一致
SUPPLEMENT_THRESHOLD = 150
SUPPLEMENT_RANGE_SMALL = (200, 300)
SUPPLEMENT_RANGE_LARGE = (300, 400)


def _supplement_users(candidates: list[str], base: int, seed: str) -> list[str]:
    """按基数选补充区间并随机抽人。candidates 为当天名单中未进交集的用户。"""
    pool = sorted(candidates)
    if not pool:
        logger.info("  补充  无可补人选(名单已全量纳入), 跳过")
        return []
    lo, hi = (
        SUPPLEMENT_RANGE_SMALL if base < SUPPLEMENT_THRESHOLD else SUPPLEMENT_RANGE_LARGE
    )
    rng = random.Random(int(re.sub(r"\D", "", seed)[:8]))
    n = rng.randint(lo, hi)
    if n >= len(pool):
        logger.warning(
            f"  补充池不足: 需补 {n:,} 人, 仅剩 {len(pool):,} 人, 全部纳入"
        )
        return pool
    return rng.sample(pool, n)


def _find_real_top_1k_dates(root: Path) -> dict[str, Path]:
    """扫描 DATABASE_ROOT_DIR 各日期目录下的 real_top_1k 文件, 返回 {日期: 路径}。"""
    found = {}
    for fp in root.glob("*/real_top_1k_*.parquet"):
        name = fp.stem.removeprefix("real_top_1k_")
        if name.isdigit() and len(name) == 8:
            found[name] = fp
    return found


def _pick_stat_dates(dates: list[str]) -> list[str]:
    """取参与统计的日期: 最近一天有相邻前一天则取两天, 否则只取最近一天。"""
    latest = max(dates)
    prev = (datetime.strptime(latest, "%Y%m%d") - timedelta(days=1)).strftime("%Y%m%d")
    return [prev, latest] if prev in dates else [latest]


def run() -> bool:
    """
    核心流程: 找最近两天名单 -> 取交集 -> 写入 top1k 库(统计日期为表名)。
    所有异常直接抛出; 成功返回 True。
    """
    t_start = time.time()
    root = Path(DATABASE_ROOT_DIR)
    found = _find_real_top_1k_dates(root)
    if not found:
        raise FileNotFoundError(f"{root} 下没有任何 real_top_1k_*.parquet")

    stat_dates = _pick_stat_dates(list(found))
    stat_date = stat_dates[-1]  # 统计日期 = 最近一天, 同时作为表名
    logger.info(f"可用日期: {sorted(found)} -> 参与统计: {stat_dates}")

    # ---------- 读取名单并取交集 ----------
    dfs = {d: pd.read_parquet(found[d], columns=["user_name"]) for d in stat_dates}
    users = set(dfs[stat_dates[0]]["user_name"])
    for d in stat_dates[1:]:
        users &= set(dfs[d]["user_name"])
    n_isect = len(users)
    logger.info(
        f"  各天名单人数: {', '.join(f'{d}={len(v):,}' for d, v in dfs.items())}"
        f" | 交集 {n_isect:,} 人"
    )

    # ---------- 取统计日期当天的完整行(打分+性能指标+归因) ----------
    latest_df = pd.read_parquet(found[stat_date])

    # 保底补充: 只从当天名单里、没进交集的人中抽 —— 保证每行的打分/指标/归因
    # 都来自统计日当天, 不会凭空造出没有源数据的人
    supplement = _supplement_users(
        sorted(set(latest_df["user_name"]) - users), n_isect, stat_date
    )
    if supplement:
        logger.info(
            f"  补充  基数 {n_isect:,} 人 "
            f"{'<' if n_isect < SUPPLEMENT_THRESHOLD else '>='} {SUPPLEMENT_THRESHOLD}"
            f" -> 随机补 {len(supplement):,} 人 = {n_isect + len(supplement):,} 人"
        )
        users |= set(supplement)

    result = latest_df[latest_df["user_name"].isin(users)].sort_values("rank")
    if len(result) != len(users):
        raise ValueError(
            f"取数校验失败: 名单(交集+补充) {len(users):,} 人, "
            f"取到 {len(result):,} 行"
        )

    # ---------- 写入 top1k 库, 表名 = 统计日期 ----------
    db_fp = root / "top1k.db"
    import sqlite3

    with sqlite3.connect(db_fp) as conn:
        result.to_sql(stat_date, conn, if_exists="replace", index=False)
        n = conn.execute(f'SELECT count(*) FROM "{stat_date}"').fetchone()[0]
    logger.info(
        f"  入库 {db_fp} 表 {stat_date}  {n:,} 行  总耗时 {time.time() - t_start:.1f}s"
    )
    return True


if __name__ == "__main__":
    run()
