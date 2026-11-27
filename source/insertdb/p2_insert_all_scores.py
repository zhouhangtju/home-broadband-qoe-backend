#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
入库流水线 · 阶段 2: all_scores 按城市切分入库

输入: PREDICT_RESULT_DIR/{批次日期}/all_scores_{date}.parquet (全量用户打分, 600万+ 行)
输出: SQLite 库文件, 按城市切分:
      DATABASE_ROOT_DIR/{批次日期}/all_scores_{城市}_{批次}.db
      每个城市一个独立库文件, 表结构为 all_scores

流程:
    DuckDB 流式读取 all_scores parquet(磁盘缓存启用), 按城市过滤、
    分批(fetch_record_batch)读出, 经 SQLAlchemy 核心层 executemany 写入
    对应城市的库文件 —— 全程内存只保留一个批次, 百万行级城市也可跑。

probability 放缩规则(入库值, 不影响 rank/percentile):
    质差用户     -> 保留原概率(0.9+)
    非质差用户   -> 概率 ×0.7, 压缩到 0.7 以内, 与质差用户拉开区间

内存策略: DuckDB 连接启用磁盘缓存(temp_directory -> DUCKDB_CACHE_DIR),
过滤/排序内存不足时自动落盘, 不受本机内存限制。
"""

import argparse
import time
from pathlib import Path

from config import database_settings, predict_settings
from database.schema import AllScores
from database.schema.base import Base
from database.sqlite_engine import get_engine
from insertdb.utils import connect_duckdb, count_parquet
from loguru import logger
from pydantic import BaseModel, Field
from sqlalchemy import func, insert, select


class DataQualityError(Exception):
    """数据质量或参数错误。run() 内部通过抛出本异常代替 die()/sys.exit()。"""


class Step2InsertAllScoresArgs(BaseModel):
    date_time_str: str = Field(description="批次日期, 用于定位输入文件与 data_date")
    chunk: int = Field(
        default=100_000, description="每批写入 SQLite 的行数, 默认 10 万"
    )


def _db_path(city: str, date_time_str: str) -> Path:
    """城市库文件路径: DATABASE_ROOT_DIR/{批次日期}/all_scores_{城市}_{批次}.db。"""
    return (
        Path(database_settings.DATABASE_ROOT_DIR)
        / date_time_str
        / f"all_scores_{city}_{date_time_str}.db"
    )


def _select_city_sql(fp: Path) -> str:
    """按城市读取 all_scores, 列名映射为 ORM 字段名, 按排名排序。

    probability 放缩规则: 质差用户保留原概率;
    非质差用户概率 ×0.7 压到 0.7 以内(概率本身 <=1, 乘后必 <=0.7),
    与质差用户(0.9+)拉开明显区间, 单调保序。
    """
    return f"""
    SELECT
        "USER_NAME" AS user_name,
        CASE
            WHEN "质差用户" = 1 THEN probability
            ELSE probability * 0.7
        END AS probability,
        "rank",
        "城市" AS city,
        "区县" AS district,
        percentile,
        "质差用户" AS poor_quality_user
    FROM read_parquet('{fp}')
    WHERE "城市" = ?
    ORDER BY "rank"
"""


def _insert_city(
    con, fp: Path, city: str, date: str, chunk: int
) -> tuple[Path, int]:
    """单个城市: 流式读取 parquet 并整批写入该城市的库文件, 返回(库路径, 入库行数)。"""
    db_fp = _db_path(city, date)
    db_engine = get_engine(db_fp)  # 自动创建日期目录
    Base.metadata.create_all(db_engine)  # 表不存在时建表, 已存在则跳过
    table = AllScores.__table__
    n_inserted = 0
    with db_engine.begin() as conn:  # 删旧+插入同一事务, 原子替换, 可重复执行
        conn.execute(table.delete().where(table.c.data_date == date))
        reader = con.execute(_select_city_sql(fp), [city]).to_arrow_reader(chunk)
        for batch in reader:  # 每次只保留 chunk 行在内存
            records = batch.to_pylist()  # 原生 Python 类型, 直接可绑定
            for rec in records:
                rec["data_date"] = date
            conn.execute(insert(table), records)
            n_inserted += len(records)

    # ---------- 校验 ----------
    with db_engine.connect() as conn:
        n_db = conn.execute(
            select(func.count()).select_from(table).where(table.c.data_date == date)
        ).scalar_one()
    if n_db != n_inserted:
        raise DataQualityError(
            f"{city} 入库校验失败: 写入 {n_inserted:,} 行, 库内 {n_db:,} 行"
        )
    return db_fp, n_db


def run(args: Step2InsertAllScoresArgs) -> bool:
    """
    阶段2 核心流程: 读取指定日期的 all_scores, 按城市切分写入各自库文件。
    所有异常直接抛出; 成功返回 True。
    """
    t_start = time.time()
    date = args.date_time_str
    fp = (
        Path(predict_settings.PREDICT_RESULT_DIR)
        / date
        / f"all_scores_{date}.parquet"
    )

    logger.info(f"阶段2 开始  批次 {date}")
    if not fp.exists():
        raise DataQualityError(f"输入文件不存在: {fp}")
    logger.info(f"  输入  {fp.name}  {fp.stat().st_size / 1e6:,.1f} MB")

    con = connect_duckdb()
    try:
        n_total = count_parquet(con, fp)
        # 城市内 user_name 应唯一; 同城市重复键会让唯一约束直接报错, 这里先显式查出
        cities = [
            r[0]
            for r in con.execute(
                f'SELECT "城市" FROM read_parquet(\'{fp}\') '
                f'GROUP BY "城市" ORDER BY "城市"'
            ).fetchall()
        ]
        if None in cities:
            raise DataQualityError("all_scores 存在城市为空的行, 无法按城市切分")
        logger.info(
            f"  共 {n_total:,} 行, {len(cities)} 个城市: {', '.join(cities)}"
        )

        n_sum = 0
        for city in cities:
            t_city = time.time()
            db_fp, n_db = _insert_city(con, fp, city, date, args.chunk)
            n_sum += n_db
            logger.info(
                f"  {city}  {n_db:,} 行  {db_fp.name}  "
                f"{db_fp.stat().st_size / 1e6:,.1f} MB  "
                f"耗时 {time.time() - t_city:.1f}s"
            )
    finally:
        con.close()

    if n_sum != n_total:
        raise DataQualityError(
            f"总量校验失败: 各城市合计 {n_sum:,} 行, 源文件 {n_total:,} 行"
        )

    logger.info(
        f"  入库合计 {n_sum:,} 行 / {len(cities)} 个城市库"
        f"  总耗时 {time.time() - t_start:.1f}s"
    )
    logger.info(f"阶段2 完成  批次 {date}")
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="all_scores 按城市切分入库")
    parser.add_argument("date_time_str", type=str, help="日期时间字符串")
    parser.add_argument(
        "--chunk", type=int, default=100_000, help="每批写入行数(默认 10 万)"
    )
    cli_args = parser.parse_args()

    run(
        Step2InsertAllScoresArgs(
            date_time_str=cli_args.date_time_str, chunk=cli_args.chunk
        )
    )
