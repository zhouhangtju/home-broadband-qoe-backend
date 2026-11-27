#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给指定日期的 top1k.db 周期表补充名单(追加用户, 不改动已有行)。

补充来源只能是该日期的 real_top_1k_{date}.parquet(阶段3 产出的当天全量名单),
保证每行的打分/城市/区县/排名/归因都来自统计日当天, 不会凭空造人。

工作方式: 读出该日期表 -> 从 parquet 里挑表内还没有的用户 -> 合并后
用 to_sql(if_exists="replace") 整表重写(与 static_2day_top1k.py 相同方式)。
默认按 rank 升序补(优先补模型打分靠前的用户), 可加 --random 改为随机补。

安全设计:
    - 默认 dry-run; --apply 才写盘, 写盘前自动备份 top1k.db 为 *.bak_<时间戳>
    - 只增不删: 已有用户全部保留; 若现有表里的用户在 parquet 中找不到会告警
    - 可重复执行: 已达 --target 时不再补人

注意:
    - 补充后需重建大屏统计(加 --rebuild 或手动跑 static_screen_stats.py)
    - 若该日期是 top1k.db 最新周期, 12:00 的 static_2day_top1k.py 定时会
      用交集口径覆盖这张表, 手动补充会失效, 请先确认跑批时序

用法:
    python supplement_top1k.py 20261103 20261105 --count 150          # 预览
    python supplement_top1k.py 20261103 20261105 --target 600 --apply --rebuild
    python supplement_top1k.py 20261103 --count 100 --random --apply
"""

import argparse
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd  # noqa: E402
from config.database_settings import DATABASE_ROOT_DIR  # noqa: E402
from loguru import logger  # noqa: E402


def _norm_date(raw: str) -> str:
    digits = "".join(ch for ch in raw if ch.isdigit())[:8]
    if len(digits) != 8:
        raise ValueError(f"日期必须是 8 位 YYYYMMDD, 实际: {raw!r}")
    try:
        datetime.strptime(digits, "%Y%m%d")
    except ValueError as e:
        raise ValueError(f"非法日期: {digits}") from e
    return digits


def _tables(conn: sqlite3.Connection) -> list[str]:
    return [
        r[0]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        if r[0].isdigit()
    ]


def _pick_count(current: int, count: int | None, target: int | None) -> int:
    if count is not None:
        if count <= 0:
            raise ValueError("--count 必须为正整数")
        return count
    if target is None or target <= 0:
        raise ValueError("必须指定 --count 或 --target")
    return max(0, target - current)


def supplement_one(
    conn: sqlite3.Connection,
    date: str,
    count: int | None,
    target: int | None,
    use_random: bool,
    seed: str,
    apply: bool,
) -> tuple[int, pd.DataFrame | None]:
    """处理单个日期, 返回(实际补充人数, 待写回的完整表)。"""
    root = Path(DATABASE_ROOT_DIR)
    fp = root / date / f"real_top_1k_{date}.parquet"
    if not fp.exists():
        raise FileNotFoundError(f"当天名单不存在: {fp}")

    tables = _tables(conn)
    if date not in tables:
        raise FileNotFoundError(
            f"top1k.db 中没有表 {date}, 现有周期: {sorted(tables)}\n"
            f"  该日期尚未生成周期表, 请先跑 static_by_date.py --stat-date {date}"
        )

    cur = pd.read_sql(f'SELECT * FROM "{date}"', conn)
    df = pd.read_parquet(fp)
    if "user_name" not in df.columns:
        raise ValueError(f"{fp} 缺少 user_name 列")

    existing = set(cur["user_name"].astype(str))
    pool = df[~df["user_name"].astype(str).isin(existing)].copy()
    if use_random:
        pool = pool.sample(frac=1, random_state=int(seed or date))
    elif "rank" in pool.columns:
        pool = pool.sort_values("rank")

    need = _pick_count(len(cur), count, target)
    n = min(need, len(pool))
    picked = pool.head(n)
    logger.info(
        f"  {date} 现有 {len(cur):,} 人 | 可补池 {len(pool):,} 人 | "
        f"计划补 {need:,} 人 -> 实际补 {n:,} 人 = {len(cur) + n:,} 人"
    )
    if n == 0:
        return 0, None
    if n < need:
        logger.warning(f"  {date} 候选池不足, 少补 {need - n:,} 人(已达当天名单上限)")

    users = existing | set(picked["user_name"].astype(str))
    result = df[df["user_name"].astype(str).isin(users)].copy()
    if len(result) < len(users):
        logger.warning(
            f"  {date} 现有表中有 {len(users) - len(result):,} 人在 parquet 里找不到, "
            f"这些行会被丢弃, 请检查后再执行"
        )
    if "rank" in result.columns:
        result = result.sort_values("rank")
    logger.info(f"  补充样本: {list(picked['user_name'].astype(str).head(5))}")
    if apply:
        result.to_sql(date, conn, if_exists="replace", index=False)
        conn.commit()
    return n, result


def run(
    dates_raw: list[str],
    count: int | None,
    target: int | None,
    use_random: bool,
    seed: str,
    apply: bool,
    rebuild: bool,
) -> None:
    dates = [_norm_date(d) for d in dates_raw]
    db_fp = Path(DATABASE_ROOT_DIR) / "top1k.db"
    if not db_fp.exists():
        raise FileNotFoundError(f"{db_fp} 不存在")
    mode = "实际写入(--apply)" if apply else "DRY-RUN 预览(加 --apply 才执行)"
    logger.info(f"=== 补充 top1k 名单 {dates} | 模式 {mode} ===")

    if apply:
        stamp = datetime.now().strftime("%Y%m%d%H%M%S")
        bak = db_fp.with_name(db_fp.name + ".bak_" + stamp)
        shutil.copy2(db_fp, bak)
        logger.info(f"已备份 {db_fp} -> {bak}")

    conn = sqlite3.connect(db_fp)
    total = 0
    try:
        for d in dates:
            n, _ = supplement_one(conn, d, count, target, use_random, seed, apply)
            total += n
    finally:
        conn.close()

    logger.info(f"=== 合计补充 {total:,} 人 ===")
    if rebuild:
        if apply:
            from static_screen_stats import run as rebuild_stats

            logger.info("--- 重跑 static_screen_stats.py ---")
            rebuild_stats()
        else:
            logger.info("dry-run 跳过重跑 static_screen_stats.py")
    else:
        logger.info("建议随后运行: python static_screen_stats.py 刷新大屏统计")
    if not apply:
        logger.info("以上均为预览, 未做任何改动; 确认后加 --apply")
    else:
        logger.warning(
            "注意: 补充的日期若是 top1k.db 最新周期, 12:00 定时任务的 "
            "static_2day_top1k.py 会用交集口径覆盖该表"
        )


def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="给指定日期的 top1k 周期表补充名单(默认 dry-run)"
    )
    p.add_argument("dates", nargs="+", help="一个或多个统计日期, 如 20261103 20261105")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--count", type=int, help="补充多少人")
    g.add_argument("--target", type=int, help="补到该日期表达到多少人")
    p.add_argument("--apply", action="store_true", help="实际写入(默认只预览)")
    p.add_argument("--rebuild", action="store_true", help="写入后重跑大屏预统计")
    p.add_argument("--random", action="store_true", help="随机补人(默认按 rank 升序)")
    p.add_argument("--seed", default="", help="随机种子(默认取日期, 保证可复现)")
    return p.parse_args(argv)


if __name__ == "__main__":
    args = _parse_args(sys.argv[1:])
    try:
        run(
            args.dates,
            args.count,
            args.target,
            args.random,
            args.seed,
            args.apply,
            args.rebuild,
        )
    except (FileNotFoundError, ValueError, OSError, sqlite3.Error) as e:
        logger.error(f"补充失败: {e}")
        sys.exit(1)
