#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""删除指定批次日期(YYYYMMDD)的全部数据, 供现场清理残缺/错误批次使用。

覆盖范围(与 config 中的数据根目录一致):
    1. DATABASE_ROOT_DIR/{date}/                  名单/打分/时序预测/城市库整个目录
    2. PREDICT_RESULT_DIR/{date}/                 预测中间产物整个目录
    3. PREDICT_TEMP_DIR/*{date}*                  p1/p2 临时宽表
    4. DATA_DIR/**/*{date}*                       默认【不删】, 仅 --include-inputs 时才处理
       (原始预测输入/工单 CSV/ftp 下载日志, 属于上游归档, 一般不清理)
    5. DATABASE_ROOT_DIR/top1k.db                  DROP TABLE "{date}"
    6. DATABASE_ROOT_DIR/screen_stats.db
       - trend/period/change_stat/distribution/detail/ratio/frequent_top10
         WHERE stat_date = {date}
       - change_stat WHERE prev_date = {date}
       - first_appear WHERE first_date = {date}
    7. --logs-root 指定目录下 *{date}* 文件(可选)

安全设计:
    - 默认 dry-run, 只预览不改动; 显式加 --apply 才真正删除
    - --apply 前自动备份 top1k.db / screen_stats.db 为 *.bak_<时间戳>
    - 删掉的是 top1k.db 最新周期时会告警(大屏统计日期会回退)
    - 可重复执行: 已不存在的路径跳过

注意: 删除后大屏 period/distribution/detail 等表的历史行需要清理(本脚本已做),
但 trend/period/first_appear 建议重建, 用 --rebuild 或手动跑 static_screen_stats.py。

用法:
    python cleanup_date_data.py 20261029                     # 预览
    python cleanup_date_data.py 20261029 --apply             # 实际删除
    python cleanup_date_data.py 20261029 --apply --rebuild   # 删除并重建大屏统计
    python cleanup_date_data.py 20261029 --include-inputs     # 连 /data 原始输入一起删(慎用)
    python cleanup_date_data.py 20261029 --logs-root /data/sftp/mysftp/v2/auto_task_run_logs
"""

import argparse
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from config.database_settings import DATABASE_ROOT_DIR  # noqa: E402
from config.predict_settings import (  # noqa: E402
    DATA_DIR,
    PREDICT_RESULT_DIR,
    PREDICT_TEMP_DIR,
)
from loguru import logger  # noqa: E402

# screen_stats.db 中带 stat_date 列的表
STAT_DATE_TABLES = (
    "trend",
    "period",
    "change_stat",
    "distribution",
    "detail",
    "ratio",
    "frequent_top10",
)


def _norm_date(raw: str) -> str:
    """把 YYYYMMDD / YYYY-MM-DD 规整成 8 位日期并校验合法性。"""
    digits = "".join(ch for ch in raw if ch.isdigit())[:8]
    if len(digits) != 8:
        raise ValueError(f"日期必须是 8 位 YYYYMMDD, 实际: {raw!r}")
    try:
        datetime.strptime(digits, "%Y%m%d")
    except ValueError as e:
        raise ValueError(f"非法日期: {digits}") from e
    return digits


def _collect_paths(
    date: str, logs_root: Path | None, include_inputs: bool
) -> list[Path]:
    """收集所有待删路径(存在的与不存在的都记录, 便于预览)。

    DATA_DIR 属于上游原始输入, 默认完全不碰, 只有 --include-inputs 才扫描。
    """
    paths: list[Path] = [
        Path(DATABASE_ROOT_DIR) / date,
        Path(PREDICT_RESULT_DIR) / date,
    ]

    scan_roots = [Path(PREDICT_TEMP_DIR)]
    if include_inputs:
        scan_roots.append(Path(DATA_DIR))
    if logs_root:
        scan_roots.append(logs_root)
    for root in scan_roots:
        if not root.is_dir():
            logger.warning(f"扫描目录不存在, 跳过: {root}")
            continue
        matched = [p for p in root.rglob(f"*{date}*") if date in p.name]
        logger.info(f"扫描 {root}: 命中 {len(matched)} 个路径")
        paths.extend(matched)

    # 去重, 父目录排在前面(先删父目录, 子路径随后自动跳过)
    return sorted(dict.fromkeys(paths), key=lambda p: (len(p.parts), str(p)))


def _remove_paths(paths: list[Path], apply: bool) -> int:
    """删除文件/目录, 返回实际(或预计)删除数量。"""
    n = 0
    for p in paths:
        if not p.exists():
            continue
        kind = "目录" if p.is_dir() else "文件"
        tag = "删除" if apply else "将删除"
        if apply:
            if p.is_dir():
                shutil.rmtree(p)
            else:
                p.unlink()
        logger.info(f"  [{tag}{kind}] {p}")
        n += 1
    return n


def _backup(fp: Path, stamp: str, apply: bool) -> None:
    """修改 sqlite 库前备份一份。"""
    if not fp.exists():
        logger.warning(f"库不存在, 跳过备份: {fp}")
        return
    dst = fp.with_name(fp.name + ".bak_" + stamp)
    if apply:
        shutil.copy2(fp, dst)
    logger.info(f"  [{'备份' if apply else '将备份'}] {fp} -> {dst}")


def _top1k_tables(conn: sqlite3.Connection) -> list[str]:
    return [
        r[0]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        if r[0].isdigit()
    ]


def _clean_top1k(fp: Path, date: str, apply: bool) -> int:
    """DROP top1k.db 中日期对应的表, 返回删除表数。"""
    if not fp.exists():
        logger.warning(f"库不存在, 跳过: {fp}")
        return 0
    conn = sqlite3.connect(fp)
    try:
        tables = _top1k_tables(conn)
        if tables and date == max(tables):
            rest = [t for t in tables if t != date]
            fallback = max(rest) if rest else "无"
            logger.warning(
                f"  {date} 是 top1k.db 最新周期, 删除后大屏统计日期会回退到 {fallback}"
            )
        if date not in tables:
            logger.info(f"  top1k.db 中无表 {date}, 跳过")
            return 0
        rows = conn.execute(f'SELECT count(*) FROM "{date}"').fetchone()[0]
        logger.info(f"  [{'删除' if apply else '将删除'}表] {fp} 表 {date} ({rows:,} 行)")
        if apply:
            conn.execute(f'DROP TABLE IF EXISTS "{date}"')
            conn.commit()
        return 1
    finally:
        conn.close()


def _delete_rows(
    conn: sqlite3.Connection, table: str, column: str, date: str, apply: bool
) -> int:
    """删某表中与日期相关的行, 返回行数(表不存在时返回 0)。"""
    try:
        n = conn.execute(
            f'SELECT count(*) FROM "{table}" WHERE "{column}" = ?', (date,)
        ).fetchone()[0]
    except sqlite3.OperationalError:
        return 0
    if n:
        logger.info(
            f"  [{'删除' if apply else '将删除'}] {table}.{column}={date}: {n:,} 行"
        )
        if apply:
            conn.execute(
                f'DELETE FROM "{table}" WHERE "{column}" = ?', (date,)
            )
    return int(n)


def _clean_screen_stats(fp: Path, date: str, apply: bool) -> int:
    """清理大屏预统计库里该日期的所有行, 返回删除行数。"""
    if not fp.exists():
        logger.warning(f"库不存在, 跳过: {fp}")
        return 0
    conn = sqlite3.connect(fp)
    n = 0
    try:
        for table in STAT_DATE_TABLES:
            n += _delete_rows(conn, table, "stat_date", date, apply)
        # 30 日周期的 prev_date 可能指向 29 日
        extra = 0
        try:
            extra = conn.execute(
                "SELECT count(*) FROM change_stat WHERE stat_date <> ? AND prev_date = ?",
                (date, date),
            ).fetchone()[0]
        except sqlite3.OperationalError:
            pass
        if extra:
            logger.info(
                f"  [{'删除' if apply else '将删除'}] change_stat.prev_date={date}: "
                f"{extra:,} 行"
            )
            if apply:
                conn.execute(
                    "DELETE FROM change_stat WHERE stat_date <> ? AND prev_date = ?",
                    (date, date),
                )
            n += int(extra)
        n += _delete_rows(conn, "first_appear", "first_date", date, apply)
        if apply:
            conn.commit()
        else:
            conn.rollback()
        return n
    finally:
        conn.close()


def run(
    date_raw: str,
    apply: bool,
    rebuild: bool,
    logs_root: Path | None,
    include_inputs: bool,
) -> None:
    date = _norm_date(date_raw)
    root = Path(DATABASE_ROOT_DIR)
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    mode = "实际删除(--apply)" if apply else "DRY-RUN 预览(加 --apply 才执行)"
    logger.info(f"=== 清理日期 {date} | 模式 {mode} ===")
    if not include_inputs:
        logger.info(f"保留上游原始输入: {DATA_DIR} 不扫描(需要删请加 --include-inputs)")

    paths = _collect_paths(date, logs_root, include_inputs)
    logger.info("--- 文件/目录 ---")
    n_paths = _remove_paths(paths, apply)

    top1k_fp = root / "top1k.db"
    stats_fp = root / "screen_stats.db"
    logger.info("--- 备份 ---")
    _backup(top1k_fp, stamp, apply)
    _backup(stats_fp, stamp, apply)

    logger.info("--- top1k.db ---")
    n_tables = _clean_top1k(top1k_fp, date, apply)

    logger.info("--- screen_stats.db ---")
    n_rows = _clean_screen_stats(stats_fp, date, apply)

    logger.info(
        f"=== 汇总: {n_paths} 个路径 / {n_tables} 张周期表 / {n_rows:,} 行 ==="
    )

    if rebuild:
        if apply:
            from static_screen_stats import run as rebuild_stats

            logger.info("--- 重跑 static_screen_stats.py ---")
            rebuild_stats()
        else:
            logger.info("dry-run 跳过重跑 static_screen_stats.py")
    else:
        logger.info("建议随后运行: python static_screen_stats.py 重建 trend/period/first_appear")

    if not apply:
        logger.info("以上均为预览, 未做任何改动; 确认后加 --apply")


def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="删除指定批次日期的全部数据(默认 dry-run, --apply 才真删)"
    )
    p.add_argument("date", help="批次日期, 如 20261029 或 2026-10-29")
    p.add_argument("--apply", action="store_true", help="实际执行删除(默认只预览)")
    p.add_argument(
        "--rebuild", action="store_true", help="删除后重跑 static_screen_stats.py"
    )
    p.add_argument(
        "--logs-root", default="", help="额外扫描并删除该目录下含日期的日志文件"
    )
    p.add_argument(
        "--include-inputs",
        action="store_true",
        help=f"连 {DATA_DIR} 下的原始预测输入/工单 CSV 一起删(默认保留, 慎用)",
    )
    return p.parse_args(argv)


if __name__ == "__main__":
    args = _parse_args(sys.argv[1:])
    try:
        run(
            args.date,
            args.apply,
            args.rebuild,
            Path(args.logs_root) if args.logs_root else None,
            args.include_inputs,
        )
    except (ValueError, OSError, sqlite3.Error) as e:
        logger.error(f"清理失败: {e}")
        sys.exit(1)
