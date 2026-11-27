#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
一次性迁移脚本: 为历史数据回填 predict_cnt(过去一个月被预测不满意次数)。

背景:
    p3_make_top_1k.py 从某批次起输出 predict_cnt 列
    (= [T-30, T-1] 窗口内 real_top_1k 出现次数 + 当天 1 次)。
    本脚本把该列补进历史数据, 使页面/导出在旧日期也有值。

回填对象与规则:
    1. DATABASE_ROOT_DIR/{日期}/real_top_1k_{日期}.parquet
       按日期升序逐个处理: 出现次数 = [d-30, d-1] 窗口内各名单含该用户的天数,
       predict_cnt = 次数 + 1。窗口计数只看名单是否包含用户, 与列是否存在无关,
       因此与 p3 的在线口径一致。
    2. DATABASE_ROOT_DIR/top1k.db 各统计周期表
       按 user_name 从统计日期的 parquet 映射 predict_cnt
       (top1k 表是统计日期名单的子集); parquet 缺失时保持 NULL。

幂等性:
    parquet 已有 predict_cnt 列 -> 跳过重写(仍参与后续窗口计数);
    top1k 表已有 predict_cnt 列 -> 跳过。
    可重复执行, 无副作用。

用法:
    python migrate_backfill_predict_cnt.py [--dry-run]
"""

import argparse
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
from config.database_settings import DATABASE_ROOT_DIR  # noqa: E402
from loguru import logger

# 统计窗口长度(天), 与 p3_make_top_1k.PREDICT_CNT_WINDOW_DAYS 保持一致
WINDOW_DAYS = 7


def _list_parquets(root: Path) -> dict[str, Path]:
    """{日期: real_top_1k parquet 路径}, 按日期升序。"""
    found = {}
    for fp in root.glob("*/real_top_1k_*.parquet"):
        name = fp.stem.removeprefix("real_top_1k_")
        if name.isdigit() and len(name) == 8:
            found[name] = fp
    return dict(sorted(found.items()))


def _window_counts(files: dict[str, Path], date: str) -> dict[str, int]:
    """[d-30, d-1] 窗口内各用户的名单出现天数。"""
    d0 = datetime.strptime(date, "%Y%m%d")
    lo = (d0 - timedelta(days=WINDOW_DAYS)).strftime("%Y%m%d")
    hi = (d0 - timedelta(days=1)).strftime("%Y%m%d")
    counts: dict[str, int] = {}
    for d, fp in files.items():
        if not (lo <= d <= hi):
            continue
        for u in pd.read_parquet(fp, columns=["user_name"])["user_name"]:
            counts[u] = counts.get(u, 0) + 1
    return counts


def _backfill_parquet(fp: Path, date: str, files: dict[str, Path], dry: bool) -> bool:
    """单个 parquet 回填; 已有 predict_cnt 列则跳过, 返回是否实际写入。"""
    df = pd.read_parquet(fp)
    if "predict_cnt" in df.columns:
        return False
    counts = _window_counts(files, date)
    df["predict_cnt"] = df["user_name"].map(counts).fillna(0).astype(int) + 1
    if dry:
        logger.info(f"  [dry-run] {fp.name}: 将写入 {len(df):,} 行 predict_cnt")
        return True
    tmp = fp.with_suffix(".parquet.tmp")
    df.to_parquet(tmp, index=False)
    tmp.replace(fp)
    logger.info(
        f"  {fp.name}: {len(df):,} 行  "
        f"predict_cnt 分布 {df['predict_cnt'].min()}~{df['predict_cnt'].max()}"
    )
    return True


def _backfill_top1k_db(root: Path, files: dict[str, Path], dry: bool) -> None:
    """top1k.db 各周期表补 predict_cnt 列, 值从统计日期 parquet 按 user_name 映射。"""
    db_fp = root / "top1k.db"
    if not db_fp.exists():
        logger.warning(f"  top1k.db 不存在, 跳过: {db_fp}")
        return
    with sqlite3.connect(db_fp) as conn:
        tables = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            )
        ]
        for table in tables:
            cols = {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')}
            if "predict_cnt" in cols:
                logger.info(f"  表 {table}: 已有 predict_cnt, 跳过")
                continue
            fp = files.get(table)
            if fp is None:
                logger.warning(f"  表 {table}: 找不到 {table} 的 real_teop_1k parquet, 跳过")
                continue
            import pyarrow.parquet as pq

            if "predict_cnt" not in pq.read_schema(fp).names:
                # dry-run 时步骤 1 未实际写入, 或上游名单本身无该列
                logger.warning(
                    f"  表 {table}: {fp.name} 尚无 predict_cnt 列"
                    f"{'(dry-run 未写入, 正式执行时可用)' if dry_run else ''}, 跳过"
                )
                continue
            mapping = pd.read_parquet(fp, columns=["user_name", "predict_cnt"])
            mapping = mapping.drop_duplicates("user_name").set_index("user_name")
            rows = pd.read_sql(f'SELECT user_name FROM "{table}"', conn)
            values = rows["user_name"].map(mapping["predict_cnt"])
            if dry:
                logger.info(f"  [dry-run] 表 {table}: 将补 {len(rows):,} 行 predict_cnt")
                continue
            conn.execute(f'ALTER TABLE "{table}" ADD COLUMN predict_cnt REAL')
            stmt = f'UPDATE "{table}" SET predict_cnt = ? WHERE user_name = ?'
            conn.executemany(
                stmt,
                [
                    (None if pd.isna(v) else int(v), u)
                    for u, v in zip(rows["user_name"], values)
                ],
            )
            logger.info(f"  表 {table}: 已回填 {len(rows):,} 行")


def run(dry_run: bool = False) -> bool:
    t0 = time.time()
    root = Path(DATABASE_ROOT_DIR)
    files = _list_parquets(root)
    if not files:
        raise FileNotFoundError(f"{root} 下没有任何 real_top_1k_*.parquet")
    logger.info(f"共 {len(files)} 个日期名单, dry_run={dry_run}")

    logger.info("--- 步骤 1/2: 回填 real_top_1k parquet ---")
    n_done = sum(
        _backfill_parquet(fp, date, files, dry_run) for date, fp in files.items()
    )
    logger.info(f"  实际写入 {n_done} 个文件 (其余已有 predict_cnt 跳过)")

    logger.info("--- 步骤 2/2: 回填 top1k.db 周期表 ---")
    _backfill_top1k_db(root, files, dry_run)

    logger.info(f"迁移完成  总耗时 {time.time() - t0:.1f}s")
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="回填历史 predict_cnt (幂等, 可重复执行)")
    parser.add_argument(
        "--dry-run", action="store_true", help="只打印将做的变更, 不写任何文件"
    )
    run(parser.parse_args().dry_run)
