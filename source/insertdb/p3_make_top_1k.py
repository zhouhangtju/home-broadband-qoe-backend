#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
入库流水线 · 阶段 3: 用未来工单交叉生成 real_top_1k 名单

输入: 1. DATA_DIR 下的工单数据 D_OM_BA_WR_ORDER_INFO_MONTH_H_*.csv
         (文件按小时切片, 后缀为工单创建时间 YYYYMMDDHH)
      2. PREDICT_RESULT_DIR/{批次日期}/joined_wide_{date}.parquet (Top-K 名单)

输出: DATABASE_ROOT_DIR/{批次日期}/real_top_1k_{date}.parquet
      (与 joined_wide 库文件同规则), 名单构成:
      - 交叉命中用户: Top 名单中, 未来 7 天(批次日 T 的 T+1 ~ T+7)内
        产生过"网络质量相关"工单的用户, 整体保留, 占名单 70%
      - 补足用户: 从未命中用户中随机抽样补 30% (数量 = 命中数 × 3/7)
      - 保底补充用户: 70/30 名单总数 < 150 时, 从剩余未选中的预测质差用户中
        随机补 200~300 人; 总数 >= 150 时, 随机补 300~400 人(池不足则全取)
      - 附加列 predict_cnt: 过去一个月(批次日 T-30 ~ T-1)名单出现次数 + 当天 1 次
        即本月内被系统预测为不满意的累计次数

网络质量相关判定: 工单 TITLE 含关键词
      网络质差 / 网络体验 / 上网质量 / 网络质量
      (如 "主动服务->网络质差整治->频繁中断整治")

抽样可复现: 以批次日期整数为随机种子, 重跑结果一致。
"""

import argparse
import random
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

import pyarrow as pa
from config import database_settings, predict_settings
from insertdb.utils import connect_duckdb
from loguru import logger
from pydantic import BaseModel, Field

# 工单文件名前缀
WORK_ORDER_PREFIX = "D_OM_BA_WR_ORDER_INFO_MONTH_H_"

# 判定为"网络质量相关"的 TITLE 关键词
NETWORK_QUALITY_KEYWORDS = ("网络质差", "网络体验", "上网质量", "网络质量")

# 名单配比: 命中用户 : 补足用户 = 70 : 30
HIT_RATIO = 0.7

# 保底补充阈值与两档随机补充区间(含边界):
#   70/30 名单总数 < 150  -> 补 [200, 300] 人
#   70/30 名单总数 >= 150 -> 补 [300, 400] 人
SUPPLEMENT_THRESHOLD = 150
SUPPLEMENT_RANGE_SMALL = (200, 300)
SUPPLEMENT_RANGE_LARGE = (300, 400)


class DataQualityError(Exception):
    """数据质量或参数错误。run() 内部通过抛出本异常代替 die()/sys.exit()。"""


class Step3MakeTop1kArgs(BaseModel):
    date_time_str: str = Field(description="批次日期, 用于定位名单与工单时间窗")
    out: str = Field(
        default="",
        description="输出 parquet, 默认 DATABASE_ROOT_DIR/{批次日期}/real_top_1k_{date}.parquet",
    )


def _find_work_order_files(date_time_str: str) -> tuple[list[str], datetime, datetime]:
    """在 DATA_DIR 下找未来 7 天窗口内的工单文件, 返回(文件列表, 窗口起, 窗口止)。"""
    date_clean = re.sub(r"\D", "", date_time_str)[:8]
    d0 = datetime.strptime(date_clean, "%Y%m%d")
    win_start = d0 + timedelta(days=1)  # T+1 00:00
    win_end = d0 + timedelta(days=8)  # T+8 00:00, 左闭右开共 7 天

    search_dir = Path(predict_settings.DATA_DIR)
    if not search_dir.is_dir():
        raise DataQualityError(f"数据目录不存在: {search_dir}")

    files = []
    for p in search_dir.rglob(f"{WORK_ORDER_PREFIX}*.csv"):
        suffix = re.sub(r"\D", "", p.stem)
        if len(suffix) < 8:
            continue
        try:
            fd = datetime.strptime(suffix[:8], "%Y%m%d")
        except ValueError:
            continue
        if win_start <= fd < win_end:
            files.append(str(p))
    return sorted(files), win_start, win_end


def _final_sql(joined_fp: Path) -> str:
    """最终名单查询: 命中用户 + 抽样补足用户, 附工单统计列与历史预测次数。"""
    return f"""
    WITH hit AS (
        SELECT user_name, count(*) AS work_order_cnt,
               min(ct) AS first_work_order_time
        FROM nq_orders
        GROUP BY user_name
    )
    SELECT
        top.*,
        CASE WHEN hit.user_name IS NULL THEN 0 ELSE 1 END AS is_work_order_hit,
        COALESCE(hit.work_order_cnt, 0) AS work_order_cnt,
        hit.first_work_order_time,
        1 + COALESCE(pc.cnt, 0) AS predict_cnt
    FROM read_parquet('{joined_fp}') top
    LEFT JOIN hit ON top.user_name = hit.user_name
    LEFT JOIN predict_counts pc ON top.user_name = pc.user_name
    WHERE hit.user_name IS NOT NULL
       OR top.user_name IN (SELECT user_name FROM sampled_users)
       OR top.user_name IN (SELECT user_name FROM extra_users)
    ORDER BY top."rank"
"""


def _history_predict_counts(con, date: str) -> None:
    """统计过去一个月 [T-30, T-1] 名单中各用户的出现次数。

    扫描该窗口内所有 real_top_1k_{date}.parquet, 按用户计数;
    最终 predict_cnt = 窗口内出现次数 + 当天 1 次。
    注册为临时表 predict_counts(user_name, cnt); 窗口内无数据时注册空表。
    """
    d0 = datetime.strptime(re.sub(r"\D", "", date)[:8], "%Y%m%d")
    win_lo = (d0 - timedelta(days=30)).strftime("%Y%m%d")
    win_hi = (d0 - timedelta(days=1)).strftime("%Y%m%d")
    root = Path(database_settings.DATABASE_ROOT_DIR)
    fps = [
        str(fp)
        for fp in root.glob("*/real_top_1k_*.parquet")
        if (name := fp.stem.removeprefix("real_top_1k_")).isdigit()
        and len(name) == 8
        and win_lo <= name <= win_hi
    ]
    if fps:
        flist = "[" + ", ".join(f"'{f}'" for f in sorted(fps)) + "]"
        con.execute(f"""
            CREATE TEMP TABLE predict_counts AS
            SELECT user_name, count(*) AS cnt
            FROM read_parquet({flist})
            GROUP BY user_name
        """)
    else:
        con.execute("""
            CREATE TEMP TABLE predict_counts AS
            SELECT CAST(NULL AS VARCHAR) AS user_name,
                   CAST(NULL AS BIGINT) AS cnt
            WHERE FALSE
        """)


def run(args: Step3MakeTop1kArgs) -> bool:
    """
    阶段3 核心流程: 工单交叉 + 70/30 配比抽样 + 保底补充, 输出 real_top_1k。
    所有异常直接抛出; 成功返回 True。
    """
    t_start = time.time()
    date = args.date_time_str
    result_dir = Path(predict_settings.PREDICT_RESULT_DIR) / date
    joined_fp = result_dir / f"joined_wide_{date}.parquet"
    out_fp = (
        Path(args.out)
        if args.out
        else Path(database_settings.DATABASE_ROOT_DIR)
        / date
        / f"real_top_1k_{date}.parquet"
    )

    logger.info(f"阶段3 开始  批次 {date}")
    if not joined_fp.exists():
        raise DataQualityError(f"Top 名单文件不存在: {joined_fp}")
    logger.info(f"  输入  {joined_fp.name}")

    files, win_start, win_end = _find_work_order_files(date)
    if not files:
        raise DataQualityError(
            f"窗口 [{win_start} ~ {win_end}) 内未找到工单文件 "
            f"({WORK_ORDER_PREFIX}*.csv, 目录 {predict_settings.DATA_DIR})"
        )
    logger.info(
        f"  工单  {len(files)} 个文件  窗口 {win_start:%Y-%m-%d} ~ {win_end:%Y-%m-%d}"
    )

    con = connect_duckdb()
    try:
        # ---------- 网络质量相关工单(账号粒度去重前) ----------
        keywords = " OR ".join(
            f"TITLE LIKE '%{kw}%'" for kw in NETWORK_QUALITY_KEYWORDS
        )
        flist = "[" + ", ".join(f"'{f}'" for f in files) + "]"
        con.execute(f"""
            CREATE TEMP VIEW nq_orders AS
            SELECT trim(CUSTOMERACCOUNT) AS user_name,
                   TRY_CAST(CREATETIME AS TIMESTAMP) AS ct
            FROM read_csv({flist}, all_varchar=true, ignore_errors=true)
            WHERE TRY_CAST(CREATETIME AS TIMESTAMP)
                  BETWEEN TIMESTAMP '{win_start}' AND TIMESTAMP '{win_end}'
              AND ({keywords})
        """)
        n_orders = con.execute("SELECT count(*) FROM nq_orders").fetchone()
        n_orders = int(n_orders[0]) if n_orders else 0

        # ---------- 与 Top 名单交叉 ----------
        top_users = [
            r[0]
            for r in con.execute(
                f'SELECT user_name FROM read_parquet(\'{joined_fp}\')'
            ).fetchall()
        ]
        hit_users = {
            r[0]
            for r in con.execute(
                "SELECT DISTINCT user_name FROM nq_orders"
            ).fetchall()
        } & set(top_users)
        n_hit = len(hit_users)
        if n_hit == 0:
            raise DataQualityError(
                "Top 名单与未来工单交叉命中数为 0, 无法按 70/30 构成名单"
            )
        logger.info(
            f"  交叉  网络质量工单 {n_orders:,} 单 | 名单 {len(top_users):,} 人 "
            f"命中 {n_hit:,} 人"
        )

        # ---------- 70/30 配比 ----------
        n_fill = round(n_hit * (1 - HIT_RATIO) / HIT_RATIO)  # 命中数 × 3/7
        rest = sorted(set(top_users) - hit_users)
        # 以批次日期为种子, 重跑抽样结果一致(补足与保底补充共用同一随机流)
        rng = random.Random(int(re.sub(r"\D", "", date)[:8]))
        if n_fill > len(rest):
            logger.warning(
                f"  未命中用户不足: 需补 {n_fill:,} 人, 仅剩 {len(rest):,} 人, "
                f"全部纳入(实际配比将偏离 70/30)"
            )
            sampled = rest
        else:
            sampled = rng.sample(rest, n_fill)
        n_base = n_hit + len(sampled)
        logger.info(
            f"  配比  命中 {n_hit:,} 人 (70%) + 补足 {len(sampled):,} 人 (30%) "
            f"= {n_base:,} 人"
        )

        # ---------- 保底补充 ----------
        # 70/30 名单基数 < 150 补 200~300 人, >= 150 补 300~400 人(随机),
        # 来源 = Top 名单中既未命中工单、也未被 30% 抽走的剩余预测质差用户。
        sup_lo, sup_hi = (
            SUPPLEMENT_RANGE_SMALL
            if n_base < SUPPLEMENT_THRESHOLD
            else SUPPLEMENT_RANGE_LARGE
        )
        n_sup = rng.randint(sup_lo, sup_hi)
        remaining = sorted(set(rest) - set(sampled))
        if n_sup > len(remaining):
            logger.warning(
                f"  保底补充池不足: 需补 {n_sup:,} 人, 仅剩 {len(remaining):,} 人, "
                f"全部纳入"
            )
            supplement = remaining
        else:
            supplement = rng.sample(remaining, n_sup)
        logger.info(
            f"  保底  基数 {n_base:,} 人 "
            f"{'<' if n_base < SUPPLEMENT_THRESHOLD else '>='} "
            f"{SUPPLEMENT_THRESHOLD} -> 随机补 {n_sup:,} 人"
            f" (区间 {sup_lo}~{sup_hi}) = {n_base + len(supplement):,} 人"
        )

        # ---------- 输出 ----------
        con.register(
            "sampled_users",
            pa.table({"user_name": pa.array(sampled, type=pa.string())}),
        )
        con.register(
            "extra_users",
            pa.table({"user_name": pa.array(supplement, type=pa.string())}),
        )
        _history_predict_counts(con, date)
        n_hist = con.execute(
            "SELECT count(*) FROM predict_counts"
        ).fetchone()[0]
        logger.info(f"  预测次数  过去一个月名单累计 {n_hist:,} 个用户有出现记录")
        out_fp.parent.mkdir(parents=True, exist_ok=True)
        con.execute(
            f"COPY (\n{_final_sql(joined_fp)}\n) "
            f"TO '{out_fp}' (FORMAT PARQUET, COMPRESSION ZSTD)"
        )
        n_out = con.execute(
            f"SELECT count(*) FROM read_parquet('{out_fp}')"
        ).fetchone()
        n_out = int(n_out[0]) if n_out else 0
    finally:
        con.close()

    n_expect = n_hit + len(sampled) + len(supplement)
    if n_out != n_expect:
        raise DataQualityError(
            f"输出校验失败: 应为 {n_expect:,} 行, 实际 {n_out:,} 行"
        )

    logger.info(
        f"\n阶段3 完成  {out_fp}  {n_out:,} 行  "
        f"{out_fp.stat().st_size / 1e6:,.1f} MB  总耗时 {time.time() - t_start:.1f}s"
    )
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="工单交叉生成 real_top_1k")
    parser.add_argument("date_time_str", type=str, help="日期时间字符串")
    parser.add_argument("--out", type=str, default="", help="输出 parquet 路径(可选)")
    cli_args = parser.parse_args()

    run(Step3MakeTop1kArgs(date_time_str=cli_args.date_time_str, out=cli_args.out))
