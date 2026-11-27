#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""诊断 top1k 名单里「工单交叉命中用户数」为何持续下降。

对每个统计周期输出一行, 把命中数拆成链路上的每一环:
    Top 名单人数(joined_wide) -> 7 天窗口内网络质量工单去重用户数
    -> 两者交集(= 理论命中数) -> real_top_1k 实际命中数 -> top1k 表总数/命中数

用途: 判断名单变小到底是「模型 Top 名单缩水」「工单窗口数据变少」
      还是「交集/补充逻辑本身」造成的。

数据源(全部只读):
    PREDICT_RESULT_DIR/{date}/joined_wide_{date}.parquet
    DATABASE_ROOT_DIR/{date}/real_top_1k_{date}.parquet
    DATA_DIR/D_OM_BA_WR_ORDER_INFO_MONTH_H_*.csv
    DATABASE_ROOT_DIR/top1k.db

注意: 会实际读取所选日期对应的一批工单 CSV, 默认只采样 5 个周期;
      需要全量检查时用 --dates 明确指定。

用法:
    python diagnose_top1k_hits.py
    python diagnose_top1k_hits.py --samples 8
    python diagnose_top1k_hits.py --dates 20261022,20261027,20261101,20261103
    python diagnose_top1k_hits.py --dates 20261103 --skip-orders

工单文件逐日审计(查文件缺口/列缺失/CREATETIME 解析率/关键词命中率):
    python diagnose_top1k_hits.py --audit-orders --audit-date 20261103
    python diagnose_top1k_hits.py --audit-orders                 # 默认审计最新周期

账号重合度/格式检查(工单量稳但命中降时用):
    python diagnose_top1k_hits.py --check-match 20261031
    python diagnose_top1k_hits.py --check-match 20261103
"""

import argparse
import re
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import pandas as pd  # noqa: E402
from config.database_settings import DATABASE_ROOT_DIR  # noqa: E402
from config.predict_settings import PREDICT_RESULT_DIR  # noqa: E402
from insertdb.p3_make_top_1k import (  # noqa: E402
    NETWORK_QUALITY_KEYWORDS,
    _find_work_order_files,
)
from insertdb.utils import connect_duckdb  # noqa: E402
from loguru import logger  # noqa: E402


def _top1k_tables(db_fp: Path) -> list[str]:
    with sqlite3.connect(db_fp) as conn:
        return sorted(
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            if r[0].isdigit()
        )


def _sample(items: list[str], n: int) -> list[str]:
    """等距采样, 保留首尾。"""
    if len(items) <= n:
        return items
    step = (len(items) - 1) / (n - 1)
    picked = [items[round(i * step)] for i in range(n)]
    return sorted(set(picked))


def _parquet_count(fp: Path, column: str = "user_name") -> int | None:
    if not fp.exists():
        return None
    return len(pd.read_parquet(fp, columns=[column]))


def _top1k_row(db_fp: Path, date: str) -> tuple[int | None, int | None]:
    with sqlite3.connect(db_fp) as conn:
        try:
            total = conn.execute(f'SELECT count(*) FROM "{date}"').fetchone()[0]
        except sqlite3.OperationalError:
            return None, None
        try:
            hit = conn.execute(
                f'SELECT count(*) FROM "{date}" WHERE is_work_order_hit = 1'
            ).fetchone()[0]
        except sqlite3.OperationalError:
            hit = None
    return int(total), None if hit is None else int(hit)


def _order_window_users(con, date: str) -> tuple[int, int, int, set[str]]:
    """返回(文件数, 窗口内工单数, 去重用户数, 去重用户集合)。"""
    files, win_start, win_end = _find_work_order_files(date)
    if not files:
        return 0, 0, 0, set()

    q = "'"
    flist = "[" + ", ".join(q + f + q for f in files) + "]"
    kws = " OR ".join(
        "TITLE LIKE '%" + kw + "%'" for kw in NETWORK_QUALITY_KEYWORDS
    )
    con.execute(
        "CREATE OR REPLACE TEMP VIEW nq AS "
        "SELECT trim(CUSTOMERACCOUNT) AS user_name, TITLE,"
        " TRY_CAST(CREATETIME AS TIMESTAMP) AS ct"
        f" FROM read_csv({flist}, all_varchar=true, ignore_errors=true)"
    )
    n_all = con.execute("SELECT count(*) FROM nq").fetchone()[0]
    where = (
        f"ct BETWEEN TIMESTAMP '{win_start}' AND TIMESTAMP '{win_end}'"
        f" AND ({kws})"
    )
    n_rows, n_users = con.execute(
        f"SELECT count(*), count(DISTINCT user_name) FROM nq WHERE {where}"
    ).fetchone()
    users = {
        r[0]
        for r in con.execute(
            f"SELECT DISTINCT user_name FROM nq WHERE {where}"
        ).fetchall()
        if r[0]
    }
    logger.info(
        f"    {date} 窗口 [{win_start}, {win_end}) 文件 {len(files)} 个, "
        f"原始 {n_all:,} 行 -> 过滤后 {int(n_rows):,} 行 / {int(n_users):,} 人"
    )
    return len(files), int(n_rows), int(n_users), users


def run(dates_raw: str, samples: int, skip_orders: bool) -> None:
    root = Path(DATABASE_ROOT_DIR)
    db_fp = root / "top1k.db"
    tables = _top1k_tables(db_fp)
    if dates_raw:
        dates = [d.strip() for d in dates_raw.split(",") if d.strip()]
    else:
        dates = _sample(tables, samples)
    logger.info(f"诊断周期({len(dates)}): {dates}")

    con = None if skip_orders else connect_duckdb()
    try:
        header = (
            "日期      Top名单  real名单  top1k总数 top1k命中 | "
            "工单文件 窗口工单 去重用户 理论交集"
        )
        logger.info(header)
        for d in dates:
            jw = Path(PREDICT_RESULT_DIR) / d / f"joined_wide_{d}.parquet"
            rp = root / d / f"real_top_1k_{d}.parquet"
            n_top = _parquet_count(jw)
            n_real = _parquet_count(rp)
            n_tbl, n_hit = _top1k_row(db_fp, d)

            if skip_orders or con is None:
                n_files = n_orders = n_users = n_inter = None
                top_users: set[str] = set()
            else:
                top_users = (
                    set(pd.read_parquet(jw, columns=["user_name"])["user_name"])
                    if jw.exists()
                    else set()
                )
                n_files, n_orders, n_users, order_users = _order_window_users(con, d)
                n_inter = len(top_users & order_users)

            def fmt(v: int | None) -> str:
                return "-" if v is None else str(v)

            logger.info(
                f"{d}  {fmt(n_top):>7}  {fmt(n_real):>8}  {fmt(n_tbl):>9} "
                f"{fmt(n_hit):>9} | {fmt(n_files):>8} {fmt(n_orders):>8} "
                f"{fmt(n_users):>8} {fmt(n_inter):>8}   "
                f"(Top名单文件 {'有' if jw.exists() else '无'}, "
                f"real名单文件 {'有' if rp.exists() else '无'})"
            )
    finally:
        if con is not None:
            con.close()

    logger.info(
        "判读: Top名单下降=上游特征/模型问题; 去重用户下降=工单窗口数据问题; "
        "两者稳而理论交集降=名单与工单人群错配; 命中与理论交集接近=交叉逻辑正常"
    )


def check_match(date: str) -> None:
    """检查工单账号与 Top 名单账号的重合度及格式是否一致。

    工单量稳定但命中数下降时, 用这个区分「人群错配」「账号格式不匹配」。
    """
    files, ws, we = _find_work_order_files(date)
    if not files:
        raise FileNotFoundError(f"{date} 窗口内没有工单文件")
    jw = Path(PREDICT_RESULT_DIR) / date / f"joined_wide_{date}.parquet"
    if not jw.exists():
        raise FileNotFoundError(f"Top 名单不存在: {jw}")
    top = {
        str(u)
        for u in pd.read_parquet(jw, columns=["user_name"])["user_name"]
        if u is not None
    }

    q = "'"
    flist = "[" + ", ".join(q + f + q for f in files) + "]"
    kws = " OR ".join(
        "TITLE LIKE '%" + kw + "%'" for kw in NETWORK_QUALITY_KEYWORDS
    )
    ct = "TRY_CAST(CREATETIME AS TIMESTAMP)"
    where = (
        f"{ct} BETWEEN TIMESTAMP '{ws}' AND TIMESTAMP '{we}' AND ({kws})"
    )
    con = connect_duckdb()
    try:
        orders = {
            r[0]
            for r in con.execute(
                "SELECT DISTINCT trim(CUSTOMERACCOUNT)"
                f" FROM read_csv({flist}, all_varchar=true, ignore_errors=true)"
                f" WHERE {where}"
            ).fetchall()
            if r[0]
        }
    finally:
        con.close()

    def norm(s: str) -> str:
        return re.sub(r"[^0-9a-z]", "", s.lower())

    def digits(s: str) -> str:
        """取账号尾部 11 位数字, 用于验证「字母前缀」是否被上游去掉/新增。"""
        return re.sub(r"\D", "", s)[-11:]

    exact = top & orders
    approx = {norm(u) for u in top} & {norm(u) for u in orders}
    by_digits = {digits(u) for u in top} & {digits(u) for u in orders}
    n_top_alpha = sum(1 for u in top if u[:1].isalpha())
    n_ord_alpha = sum(1 for u in orders if u[:1].isalpha())
    logger.info(f"批次 {date} 窗口 [{ws}, {we}) 文件 {len(files)} 个")
    logger.info(
        f"  Top名单 {len(top):,} 人 | 窗口工单去重用户 {len(orders):,} 人 | "
        f"精确交集 {len(exact):,} 人 ({len(exact) / len(top):.2%})"
    )
    logger.info(
        f"  账号规范化(转小写/去符号)后交集 {len(approx):,} 人 "
        f"| 提升 {len(approx) - len(exact):,} 人"
    )
    logger.info(
        f"  按纯数字尾号(后11位)交集 {len(by_digits):,} 人 "
        f"| 提升 {len(by_digits) - len(exact):,} 人"
    )
    logger.info(
        f"  带字母前缀账号: Top名单 {n_top_alpha:,}/{len(top):,} | "
        f"工单 {n_ord_alpha:,}/{len(orders):,}"
    )
    logger.info(f"  Top名单样本: {sorted(top)[:5]}")
    logger.info(f"  工单账号样本: {sorted(orders)[:5]}")
    logger.info(
        f"  账号长度 Top名单 {sorted({len(u) for u in top})[:12]} | "
        f"工单 {sorted({len(u) for u in orders})[:12]}"
    )
    logger.info(
        "判读: 纯数字尾号交集大幅提升=上游 CUSTOMERACCOUNT 的字母前缀被去掉/新增; "
        "带字母前缀的工单账号数逐日下降=上游账号格式迁移; "
        "仍都低=工单用户与模型名单人群错配或去重用户本身下降"
    )


def audit_orders(date: str) -> None:
    """按日审计某批次 7 天窗口内的工单 CSV, 定位数据缺口。

    每天应有 24 个小时文件; 同时检查必需列、CREATETIME 解析率、
    窗口内行数、网络质量关键词命中行数与去重用户数。
    """
    files, ws, we = _find_work_order_files(date)
    today = datetime.now().strftime("%Y%m%d")
    closed = "已闭合" if we.strftime("%Y%m%d") <= today else "未闭合"
    logger.info(
        f"批次 {date} 窗口 [{ws}, {we}) | 今天 {today} | 窗口{closed} "
        f"| 命中文件 {len(files)} 个(完整应为 168)"
    )

    by_day: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for f in files:
        m = re.search(r"(\d{8})(\d{2})\.csv$", f)
        if m:
            by_day[m.group(1)].append((m.group(2), f))

    q = "'"
    kws = " OR ".join(
        "TITLE LIKE '%" + kw + "%'" for kw in NETWORK_QUALITY_KEYWORDS
    )
    ct = "TRY_CAST(CREATETIME AS TIMESTAMP)"
    inwin = f"{ct} BETWEEN TIMESTAMP '{ws}' AND TIMESTAMP '{we}'"

    con = connect_duckdb()
    try:
        logger.info(
            "日期       文件数 缺失小时                          原始行   "
            "时间可解析 窗口内  关键词  去重用户"
        )
        for day in sorted(by_day):
            items = sorted(by_day[day])
            hours = {h for h, _ in items}
            miss_h = [f"{h:02d}" for h in range(24) if f"{h:02d}" not in hours]
            flist = "[" + ", ".join(q + f + q for _, f in items) + "]"
            con.execute(
                "CREATE OR REPLACE TEMP VIEW w AS SELECT *"
                f" FROM read_csv({flist}, all_varchar=true, ignore_errors=true)"
            )
            cols = [
                r[0] for r in con.execute("DESCRIBE SELECT * FROM w").fetchall()
            ]
            need = ("CREATETIME", "TITLE", "CUSTOMERACCOUNT")
            missing = [c for c in need if c not in cols]
            if missing:
                logger.warning(f"  {day} 缺少列 {missing}, 现有列 {cols}")
                continue
            n_all, n_ct, n_win, n_kw, n_users = con.execute(
                f"SELECT count(*), count({ct}),"
                f" COALESCE(SUM(CASE WHEN {inwin} THEN 1 ELSE 0 END), 0),"
                f" COALESCE(SUM(CASE WHEN {inwin} AND ({kws}) THEN 1 ELSE 0 END), 0),"
                " count(DISTINCT CASE WHEN "
                f"{inwin} AND ({kws})"
                " THEN trim(CUSTOMERACCOUNT) END)"
                " FROM w"
            ).fetchone()
            logger.info(
                f"{day}  {len(items):>3}/24  {','.join(miss_h) or '-':<32} "
                f"{int(n_all):>8,} {int(n_ct):>9,} {int(n_win):>7,} "
                f"{int(n_kw):>7,} {int(n_users):>9,}"
            )
    finally:
        con.close()

    logger.info(
        "判读: 文件数<24=该日小时切片缺失/被清理; 时间可解析<<原始行=CREATETIME 脏数据; "
        "窗口内<<时间可解析=文件为月表累计快照; 关键词骤降=TITLE 内容/列变化; "
        "去重用户骤降=上游工单量真实下降"
    )


def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="诊断 top1k 工单交叉命中数下降原因")
    p.add_argument(
        "--dates", default="", help="逗号分隔的日期, 不传则从 top1k.db 等距采样"
    )
    p.add_argument(
        "--samples", type=int, default=5, help="等距采样周期数(默认 5)"
    )
    p.add_argument(
        "--skip-orders", action="store_true", help="不读工单 CSV, 只比名单/库表行数"
    )
    p.add_argument(
        "--audit-orders", action="store_true", help="按日审计工单 CSV 文件与内容"
    )
    p.add_argument(
        "--audit-date", default="", help="审计哪个批次日的窗口(默认最新周期)"
    )
    p.add_argument(
        "--check-match", default="", help="检查指定批次工单账号与 Top 名单的重合度/格式"
    )
    return p.parse_args(argv)


if __name__ == "__main__":
    args = _parse_args(sys.argv[1:])
    try:
        if args.check_match:
            check_match(args.check_match)
        elif args.audit_orders:
            d = args.audit_date
            if not d:
                tabs = _top1k_tables(Path(DATABASE_ROOT_DIR) / "top1k.db")
                if not tabs:
                    raise ValueError("top1k.db 中没有可用周期, 请用 --audit-date 指定")
                d = tabs[-1]
            audit_orders(d)
        else:
            run(args.dates, args.samples, args.skip_orders)
    except (FileNotFoundError, ValueError, OSError) as e:
        logger.error(f"诊断失败: {e}")
        sys.exit(1)
