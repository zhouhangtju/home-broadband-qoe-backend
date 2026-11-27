"""入库管道编排: 依次执行 insertdb 的三个阶段。

用法(在 source 目录下):
    python -m insertdb.run_insertdb 20260820
"""
import argparse
from datetime import datetime
from pathlib import Path

from config import database_settings, predict_settings
from insertdb.p1_join_tables import Step1JoinTablesArgs
from insertdb.p1_join_tables import run as p1_run
from insertdb.p2_insert_all_scores import Step2InsertAllScoresArgs
from insertdb.p2_insert_all_scores import run as p2_run
from insertdb.p3_make_top_1k import Step3MakeTop1kArgs
from insertdb.p3_make_top_1k import run as p3_run
from loguru import logger
from predict.timeseries.predict import TimeseriesPredictArgs
from predict.timeseries.predict import run as ts_run


def _day_dir(date_time_str: str) -> Path:
    """批次日期目录 DATABASE_ROOT_DIR/{date_time_str}。"""
    return Path(database_settings.DATABASE_ROOT_DIR) / date_time_str


def run_p1(date_time_str: str) -> str:
    """
    运行 p3/p4 join 入库
    :param date_time_str: 日期时间字符串
    :return: joined_wide parquet 路径
    """
    logger.info(f"当前时间{datetime.now()}, 正在进行{date_time_str}的p3/p4数据join入库")
    p1_args = Step1JoinTablesArgs(date_time_str=date_time_str)
    p1_run(p1_args)
    joined_fp = (
        Path(predict_settings.PREDICT_RESULT_DIR)
        / date_time_str
        / f"joined_wide_{date_time_str}.parquet"
    )
    logger.info(
        f"当前时间{datetime.now()}, p3/p4数据join入库{date_time_str}完成, 输出文件{joined_fp}"
    )
    return str(joined_fp)


def run_p2(date_time_str: str) -> str:
    """
    运行 all_scores 按城市切分入库
    :param date_time_str: 日期时间字符串
    :return: 城市库文件所在目录
    """
    logger.info(f"当前时间{datetime.now()}, 正在进行{date_time_str}的all_scores按城市切分入库")
    p2_args = Step2InsertAllScoresArgs(date_time_str=date_time_str)
    p2_run(p2_args)
    day_dir = _day_dir(date_time_str)
    logger.info(
        f"当前时间{datetime.now()}, all_scores按城市切分入库{date_time_str}完成, "
        f"输出目录{day_dir}"
    )
    return str(day_dir)


def run_p3(date_time_str: str) -> str:
    """
    运行工单交叉生成 real_top_1k
    :param date_time_str: 日期时间字符串
    :return: real_top_1k parquet 路径
    """
    logger.info(f"当前时间{datetime.now()}, 正在进行{date_time_str}的工单交叉生成real_top_1k")
    p3_args = Step3MakeTop1kArgs(date_time_str=date_time_str)
    p3_run(p3_args)
    real_fp = _day_dir(date_time_str) / f"real_top_1k_{date_time_str}.parquet"
    logger.info(
        f"当前时间{datetime.now()}, 工单交叉生成real_top_1k{date_time_str}完成, 输出文件{real_fp}"
    )
    return str(real_fp)


def run_p4(date_time_str: str) -> str:
    """
    运行 real_top_1k 时序预测(后两天性能特征)
    :param date_time_str: 日期时间字符串
    :return: ts_predict parquet 路径
    """
    logger.info(f"当前时间{datetime.now()}, 正在进行{date_time_str}的real_top_1k时序预测")
    ts_args = TimeseriesPredictArgs(date_time_str=date_time_str)
    ts_run(ts_args)
    ts_fp = _day_dir(date_time_str) / f"ts_predict_{date_time_str}.parquet"
    logger.info(
        f"当前时间{datetime.now()}, real_top_1k时序预测{date_time_str}完成, 输出文件{ts_fp}"
    )
    return str(ts_fp)


def run_insertdb_pipeline(date_time_str: str) -> bool:
    """
    运行入库管道
    :param date_time_str: 日期时间字符串
    :return: 是否成功
    """
    run_p1(date_time_str)
    run_p2(date_time_str)
    run_p3(date_time_str)
    run_p4(date_time_str)
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run入库管道")
    parser.add_argument("date_time_str", type=str, help="日期时间字符串")
    args = parser.parse_args()

    run_insertdb_pipeline(args.date_time_str)
