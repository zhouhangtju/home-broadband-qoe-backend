#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
入库流水线 · 阶段 1: p3/p4 join + 入库

输入: PREDICT_RESULT_DIR/{批次日期}/ 下的 p3_wide_{date}.parquet 与 p4_wide_{date}.parquet
输出: 1. PREDICT_RESULT_DIR/{批次日期}/joined_wide_{date}.parquet
      —— p3(打分+设备网络指标) 与 p4(故障归因)
         按用户 1:1 内连接后的宽表, 列名已映射为 ORM 字段名
         (见 database/schema/top_users_wide.py)
      2. SQLite 库文件, 按入库规则分目录:
         DATABASE_ROOT_DIR/{批次日期}/joined_wide_{批次}.db
         每个批次一个独立库文件, 表结构为 top_users_wide

流程:
    DuckDB 读取 p3/p4, SQL 内完成 内连接 / 冗余列丢弃 / 数值列转型 / 列名映射,
    COPY TO 直接流式写出 parquet, 再读回 parquet 写入对应批次的 SQLite 库文件。

内存策略: DuckDB 连接启用磁盘缓存(temp_directory -> DUCKDB_CACHE_DIR),
join/排序内存不足时自动落盘, 不受本机内存限制。
"""

import argparse
import time
from pathlib import Path

import duckdb
from config import database_settings, predict_settings
from database.schema import TopUsersWide
from database.schema.base import Base
from database.sqlite_engine import get_engine, session_scope
from insertdb.utils import connect_duckdb, count_parquet
from loguru import logger
from pydantic import BaseModel, Field


class DataQualityError(Exception):
    """数据质量或参数错误。run() 内部通过抛出本异常代替 die()/sys.exit()。"""


class Step1JoinTablesArgs(BaseModel):
    date_time_str: str = Field(description="批次日期, 用于定位输入/输出文件")
    out: str = Field(
        default="",
        description="输出 parquet, 默认 PREDICT_RESULT_DIR/joined_wide_{date}.parquet",
    )
    db_file: str = Field(
        default="",
        description="入库库文件, 默认 DATABASE_ROOT_DIR/{批次日期}/joined_wide_{date}.db",
    )


# p3 数值列: 源列为字符串, SQL 内 TRY_CAST 转 DOUBLE
P3_FLOAT_RENAME = {
    "SUBDEVICELENGTH": "subdevice_length",
    "SUBDEVICEMAXTXRATE": "subdevice_max_tx_rate",
    "SUBDEVICEMAXRXRATE": "subdevice_max_rx_rate",
    "LANNEGBITRATE": "lan_neg_bitrate",
    "RUNINGTIME": "running_time",
    "CPURATE": "cpu_rate",
    "RAMRATE": "ram_rate",
    "PONTXPOWER": "pon_tx_power",
    "PONRXPOWER": "pon_rx_power",
    "INTERFERENCEPERCENT_35": "interference_percent_35",
    "WEAKWIFI_RATE": "weakwifi_rate",
    "OLT_UP_PEAK_BW_UTIL": "olt_up_peak_bw_util",
    "OLT_PON_PEAK_BW_UTIL": "olt_pon_peak_bw_util",
    "TCP_GT300_RATE": "tcp_gt300_rate",
    "LOSTPCK_RATE": "lostpck_rate",
    "VD_WIFISIGNALSTRENGTH": "vd_wifi_signal_strength",
}

# p3 计数列: 源列为字符串, SQL 内 TRY_CAST 转 BIGINT
P3_INT_RENAME = {
    "INTERFERENCEPERCENT_CNT": "interference_percent_cnt",
    "USOFF_UR_CNT": "usoff_ur_cnt",
    "DISCONN_CNT": "disconn_cnt",
    "DISCONN_MORE_CNT": "disconn_more_cnt",
}

# p3 字符串列改名
P3_STR_RENAME = {
    "USER_NAME": "user_name",
    "城市": "city",
    "区县": "district",
    "MANUFACTURER": "manufacturer",
    "MODEL": "model",
    "SUBDEVICEWLANRADIOTYPE": "wlan_radio_type",
    "SSIDENABLE": "ssid_enable",
}

# p3 保持原名的列(类型无需转换)
P3_PASSTHROUGH = [
    "probability",
    "rank",
    "percentile",
    "prof_column008",
    "prof_column007",
    "prof_column082",
    "prof_column120",
    "prof_column016",
    "prof_column086",
    "top5_factors",
]

# p4 保留列改名(丢弃列与丢弃原因见 database/schema/top_users_wide.py 模块注释)
P4_RENAME = {
    "主要故障类型": "main_fault_type",
    "置信等级": "confidence_level",
    "置信依据": "confidence_basis",
    "有效证据数": "valid_evidence_count",
    "归因证据链": "evidence_chain",
    "弱光标记": "weak_light_flag",
    "路由器低速率标记": "router_low_rate_flag",
    "组网低协商标记": "mesh_low_protocol_flag",
    "路由器弱覆盖标记": "router_weak_coverage_flag",
}


def _q(col: str) -> str:
    """列名加双引号, 兼容中文列名与 rank 等保留字。"""
    return f'"{col}"'


def _build_join_sql(p3_fp: Path, p4_fp: Path) -> str:
    """构造 join + 转型 + 改名的查询 SQL。"""
    selects = []
    for src, dst in P3_FLOAT_RENAME.items():
        selects.append(f"TRY_CAST(p3.{_q(src)} AS DOUBLE) AS {_q(dst)}")
    for src, dst in P3_INT_RENAME.items():
        selects.append(f"TRY_CAST(p3.{_q(src)} AS BIGINT) AS {_q(dst)}")
    for src, dst in P3_STR_RENAME.items():
        selects.append(f"p3.{_q(src)} AS {_q(dst)}")
    for col in P3_PASSTHROUGH:
        selects.append(f"p3.{_q(col)}")
    for src, dst in P4_RENAME.items():
        selects.append(f"p4.{_q(src)} AS {_q(dst)}")
    return (
        "SELECT\n    " + ",\n    ".join(selects) + "\n"
        f"FROM read_parquet('{p3_fp}') p3\n"
        f'INNER JOIN read_parquet("{p4_fp}") p4 ON p3."USER_NAME" = p4."宽带账号"\n'
        'ORDER BY p3."rank"'
    )


def _db_path(date_time_str: str) -> Path:
    """入库库文件路径: DATABASE_ROOT_DIR/{批次日期}/joined_wide_{批次}.db。"""
    return (
        Path(database_settings.DATABASE_ROOT_DIR)
        / date_time_str
        / f"joined_wide_{date_time_str}.db"
    )


def run(args: Step1JoinTablesArgs) -> bool:
    """
    阶段1 核心流程: 读取指定日期的 p3/p4, join 后写出 parquet 并入库。
    所有异常直接抛出; 成功返回 True。
    """
    t_start = time.time()
    date = args.date_time_str
    result_dir = Path(predict_settings.PREDICT_RESULT_DIR) / date
    p3_fp = result_dir / f"p3_wide_{date}.parquet"
    p4_fp = result_dir / f"p4_wide_{date}.parquet"
    out_fp = (
        Path(args.out)
        if args.out
        else result_dir / f"joined_wide_{date}.parquet"
    )
    db_fp = Path(args.db_file) if args.db_file else _db_path(date)

    logger.info(f"阶段1 开始  批次 {date}  目录 {result_dir}")
    for fp in (p3_fp, p4_fp):
        if not fp.exists():
            raise DataQualityError(f"输入文件不存在: {fp}")
        logger.info(f"  输入  {fp.name}  {fp.stat().st_size / 1e6:,.1f} MB")

    # ---------- join + 写出 ----------
    con = connect_duckdb()
    try:
        n_p3 = count_parquet(con, p3_fp)
        n_p4 = count_parquet(con, p4_fp)
        out_fp.parent.mkdir(parents=True, exist_ok=True)
        copy_sql = (
            f"COPY (\n{_build_join_sql(p3_fp, p4_fp)}\n) "
            f"TO '{out_fp}' (FORMAT PARQUET, COMPRESSION ZSTD)"
        )
        con.execute(copy_sql)
        n_out = count_parquet(con, out_fp)
        if not (n_out == n_p3 == n_p4):
            raise DataQualityError(
                f"p3/p4 不是 1:1 对齐: p3={n_p3} 行, p4={n_p4} 行, join 后={n_out} 行"
            )
        # 读回 join 结果准备入库(列名/类型即 ORM 字段, 原生 Python 类型)
        records = (
            con.execute(f"SELECT * FROM read_parquet('{out_fp}')")
            .to_arrow_table()
            .to_pylist()
        )
    finally:
        con.close()
    logger.info(
        f"  join 完成 {n_out:,} 行 (p3 {n_p3:,} / p4 {n_p4:,}, 1:1 对齐)"
    )

    # ---------- 入库 ----------
    rows = [TopUsersWide(data_date=date, **rec) for rec in records]
    db_engine = get_engine(db_fp)  # 自动创建日期目录
    Base.metadata.create_all(db_engine)  # 表不存在时建表, 已存在则跳过
    with session_scope(str(db_fp)) as session:
        # 同批次先删后插, 保证脚本可重复执行; 与插入同一事务, 原子替换
        deleted = (
            session.query(TopUsersWide).filter(TopUsersWide.data_date == date).delete()
        )
        if deleted:
            logger.info(f"  删除批次 {date} 旧数据 {deleted:,} 行")
        session.add_all(rows)
    with session_scope(str(db_fp)) as session:
        n_db = (
            session.query(TopUsersWide).filter(TopUsersWide.data_date == date).count()
        )
    if n_db != len(rows):
        raise DataQualityError(
            f"入库校验失败: 写入 {len(rows):,} 行, 库内 {n_db:,} 行"
        )

    logger.info(
        f"  入库  {db_fp}  批次 {date}  {n_db:,} 行"
    )
    logger.info(
        f"\n阶段1 完成  {out_fp}  "
        f"{out_fp.stat().st_size / 1e6:,.1f} MB  总耗时 {time.time() - t_start:.1f}s"
    )
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="p3/p4 join + 入库")
    parser.add_argument("date_time_str", type=str, help="日期时间字符串")
    parser.add_argument("--out", type=str, default="", help="输出 parquet 路径(可选)")
    parser.add_argument("--db-file", type=str, default="", help="入库库文件路径(可选)")
    cli_args = parser.parse_args()

    run(
        Step1JoinTablesArgs(
            date_time_str=cli_args.date_time_str,
            out=cli_args.out,
            db_file=cli_args.db_file,
        )
    )
