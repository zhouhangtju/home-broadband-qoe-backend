#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
统计脚本(指定日期版): 以指定日期为统计日, 与"它之前最近的一个可用日期"配对取交集 -> top1k 库。

与 static_2day_top1k.py 的区别:
    - static_2day_top1k.py: 自动取"最近一天 + 紧邻前一天", 前一天缺失则退化为单日全量。
    - static_by_date.py:    用户显式指定统计日, 配对日期自动往前找"最近的一个可用日期"
                            (不要求紧邻, 但必须严格早于统计日)。找不到配对则报错退出。

数据来源: DATABASE_ROOT_DIR/{日期}/real_top_1k_{日期}.parquet
输出: DATABASE_ROOT_DIR/top1k.db, 以统计日期为表名, 如表 "20260728"

保底补充 (与入库阶段 insertdb/p3_make_top_1k.py 同规则, 改动时两处同步):
    交集人数 < 150   -> 从当天名单中"未进交集"的人里随机补 200~300 人
    交集人数 >= 150  -> 随机补 300~400 人
    补充池不足则全取。种子取统计日期, 重跑结果一致。

行内容取统计日期当天名单的全部列: 打分 + 性能指标 + 质差原因/归因。
可重复执行: 同日期表先删后建。

用法:
    python static_by_date.py --stat-date 20260728
    python static_by_date.py --stat-date 20260728 --pair-date 20260726   # 显式指定配对日
"""

import argparse
import random
import re
import sqlite3
import sys
import time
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


def _pick_pair_date(dates: list[str], stat_date: str) -> str:
    """在 dates 中找严格早于 stat_date 的最大日期, 作为配对日。找不到抛 ValueError。"""
    earlier = [d for d in dates if d < stat_date]
    if not earlier:
        raise ValueError(
            f"找不到配对日期: {stat_date} 之前没有任何 real_top_1k 数据, 无法做两天交集"
        )
    return max(earlier)


def run(stat_date: str, pair_date: str | None = None) -> bool:
    """
    核心流程: 校验统计日 -> 找配对日 -> 取交集 -> 写入 top1k 库(统计日期为表名)。
    所有异常直接抛出; 成功返回 True。
    """
    t_start = time.time()
    if not (stat_date.isdigit() and len(stat_date) == 8):
        raise ValueError(f"--stat-date 必须是 8 位数字(YYYYMMDD), 实际: {stat_date!r}")

    root = Path(DATABASE_ROOT_DIR)
    found = _find_real_top_1k_dates(root)
    if not found:
        raise FileNotFoundError(f"{root} 下没有任何 real_top_1k_*.parquet")

    if stat_date not in found:
        raise FileNotFoundError(
            f"统计日 {stat_date} 没有 real_top_1k 数据, 可用日期: {sorted(found)}"
        )

    if pair_date is not None:
        if not (pair_date.isdigit() and len(pair_date) == 8):
            raise ValueError(f"--pair-date 必须是 8 位数字(YYYYMMDD), 实际: {pair_date!r}")
        if pair_date >= stat_date:
            raise ValueError(f"--pair-date {pair_date} 必须严格早于 --stat-date {stat_date}")
        if pair_date not in found:
            raise FileNotFoundError(
                f"配对日 {pair_date} 没有 real_top_1k 数据, 可用日期: {sorted(found)}"
            )
        actual_pair = pair_date
    else:
        actual_pair = _pick_pair_date(list(found), stat_date)

    stat_dates = [actual_pair, stat_date]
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
    with sqlite3.connect(db_fp) as conn:
        result.to_sql(stat_date, conn, if_exists="replace", index=False)
        n = conn.execute(f'SELECT count(*) FROM "{stat_date}"').fetchone()[0]
    logger.info(
        f"  入库 {db_fp} 表 {stat_date}  {n:,} 行  总耗时 {time.time() - t_start:.1f}s"
    )
    return True


def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="以指定日期为统计日, 与之前最近的可用日期配对取交集, 写入 top1k.db"
    )
    p.add_argument(
        "--stat-date",
        required=True,
        help="统计日期, 8 位 YYYYMMDD, 作为 top1k.db 表名; 必须有对应的 real_top_1k 数据",
    )
    p.add_argument(
        "--pair-date",
        default=None,
        help="可选: 显式指定配对日期(8 位 YYYYMMDD, 必须严格早于 stat-date)。"
        "不传则自动往前找最近的一个可用日期。",
    )
    return p.parse_args(argv)


if __name__ == "__main__":
    args = _parse_args(sys.argv[1:])
    run(stat_date=args.stat_date, pair_date=args.pair_date)
