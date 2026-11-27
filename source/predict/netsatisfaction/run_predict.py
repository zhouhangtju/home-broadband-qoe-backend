import csv
import gzip
import os
import re
from datetime import datetime
from pathlib import Path

from config import predict_settings
from loguru import logger

from .p1_ingest import Step1IngestArgs
from .p1_ingest import run as p1_run
from .p2_features import Step2FeatureArgs
from .p2_features import run as p2_run
from .p3_predict import Step3PredictArgs
from .p3_predict import run as p3_run
from .p4_attribute import Step4AttributeArgs
from .p4_attribute import run as p4_run
from .utils import DATA_FORMAT
from .utils import find_data_file

# 输入文件质量报表列定义
REPORT_HEADER = [
    "批次日期",
    "运行时间",
    "文件类型",
    "问题类型",
    "文件路径",
    "文件行数",
    "文件大小(字节)",
]


def _count_lines(path: Path) -> int:
    """统计文件行数(兼容 .gz 与无结尾换行的文件)。"""
    opener = gzip.open if path.suffix == ".gz" else open
    n = 0
    last = b""
    with opener(path, "rb") as f:
        while True:
            chunk = f.read(1 << 20)
            if not chunk:
                break
            n += chunk.count(b"\n")
            last = chunk[-1:]
    if last and last != b"\n":
        n += 1  # 末行无换行符也计一行
    return n


def check_input_files(date_time_str: str) -> bool:
    """
    检查当日输入文件, 将问题记入 CSV 报表 (只记录, 不拦截预测)。
    问题口径: 文件缺失 / 空文件(0行) / 仅表头或无数据行(1行)。
    报表路径: 环境变量 DATA_QUALITY_REPORT, 默认 /logs/data_quality_report.csv
    """
    date_clean = re.sub(r"\D", "", date_time_str)
    search_dir = Path(predict_settings.DATA_DIR)
    report_csv = Path(
        os.environ.get("DATA_QUALITY_REPORT", "/logs/data_quality_report.csv")
    )
    now_str = datetime.now().strftime("%F %T")

    rows = []
    for key, prefix in DATA_FORMAT.items():
        matched = next(
            (
                f
                for f in search_dir.rglob(f"*{prefix}*{date_clean}*.*")
                if f.is_file()
            ),
            None,
        )
        if matched is None:
            rows.append([date_time_str, now_str, key, "文件缺失", "", 0, 0])
            logger.warning(
                f"[输入检查] {key}: 文件缺失 (搜索目录 {search_dir}, 日期 {date_clean})"
            )
            continue
        lines = _count_lines(matched)
        size = matched.stat().st_size
        if lines == 0:
            issue = "空文件(0行)"
        elif lines == 1:
            issue = "仅表头或无数据行"
        else:
            issue = ""
        if issue:
            rows.append(
                [date_time_str, now_str, key, issue, str(matched), lines, size]
            )
            logger.warning(f"[输入检查] {key}: {issue}  {matched}")
        else:
            logger.info(f"[输入检查] {key}: 正常 ({lines} 行)  {matched}")

    if not rows:
        return True

    try:
        report_csv.parent.mkdir(parents=True, exist_ok=True)
        write_header = not report_csv.exists()
        with open(report_csv, "a", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            if write_header:
                w.writerow(REPORT_HEADER)
            w.writerows(rows)
        logger.info(f"[输入检查] {len(rows)} 个问题已记入 {report_csv}")
    except Exception as e:
        # 报表写失败不拦截预测, 但要在日志里留痕
        logger.error(f"[输入检查] 报表写入失败: {report_csv}  {e}")
    return True


def run_p1(date_time_str: str) -> str:
    """
    运行预测数据预处理
    :param date_time_str: 日期时间字符串
    :return: 预处理后的文件路径
    """
    logger.info(f"当前时间{datetime.now()}, 正在进行{date_time_str}的预测数据预处理")
    data_file = find_data_file(date_time_str)
    p1_out_file_dir = str(
        Path(predict_settings.PREDICT_TEMP_DIR) / f"p1_wide_{date_time_str}.parquet"
    )
    p1_args = Step1IngestArgs(
        sdev=data_file.sdev,
        igw=data_file.igw,
        hthp=data_file.hthp,
        profile=data_file.profile,
        out=p1_out_file_dir,
        spec=predict_settings.FEATURE_DIR,
        temp_dir=predict_settings.PREDICT_TEMP_DIR,
        allow_dead_profile_cols=predict_settings.ALLOW_DEAD_PROFILE_COLS,
    )
    p1_run(p1_args)
    logger.info(
        f"当前时间{datetime.now()}, 预处理数据{date_time_str}完成, 输出文件{p1_out_file_dir}"
    )

    return p1_out_file_dir


def run_p2(p1_out_file_dir: str, date_time_str: str):
    """
    运行预测特征工程
    :param p1_out_file_dir: p1预处理后的文件路径
    :return: 特征工程后的文件路径
    """
    logger.info(f"当前时间{datetime.now()}, 正在进行{p1_out_file_dir}的特征工程")
    p2_out_file_dir = str(
        Path(predict_settings.PREDICT_TEMP_DIR) / f"p2_wide_{date_time_str}.parquet"
    )
    p2_args = Step2FeatureArgs(
        src=p1_out_file_dir,
        pipeline=predict_settings.FEATURE_PIPELINE_DIR,
        out=p2_out_file_dir,
    )
    p2_run(p2_args)
    logger.info(
        f"当前时间{datetime.now()}, 特征工程数据{p1_out_file_dir}完成, 输出文件{p2_out_file_dir}"
    )
    return p2_out_file_dir


def run_p3(p2_out_file_dir: str, date_time_str: str):
    """
    运行预测模型推理
    :param p2_out_file_dir: p2特征工程后的文件路径
    :return: 模型推理后的文件路径
    """
    logger.info(f"当前时间{datetime.now()}, 正在进行{p2_out_file_dir}的模型推理")
    # 预测结果按批次日期放入子目录
    result_dir = Path(predict_settings.PREDICT_RESULT_DIR) / date_time_str
    p3_out_file_dir = str(result_dir / f"p3_wide_{date_time_str}.parquet")
    p3_args = Step3PredictArgs(
        src=p2_out_file_dir,
        model=predict_settings.PREDICT_MODEL_DIR,
        pipeline=predict_settings.FEATURE_PIPELINE_DIR,
        out=p3_out_file_dir,
        topk=predict_settings.PREDICT_TOP_K_SETTINGS,
        # 全量分数与 Top 名单同批产出 —— 全量结果同样要能按地市拆分/事后换比例
        full_scores=str(result_dir / f"all_scores_{date_time_str}.parquet"),
    )
    p3_run(p3_args)
    logger.info(
        f"当前时间{datetime.now()}, 模型推理数据{p2_out_file_dir}完成, 输出文件{p3_out_file_dir}"
    )
    return p3_out_file_dir


def run_p4(p3_out_file_dir: str, date_time_str: str):
    """
    运行预测逐用户归因
    :param p3_out_file_dir: p3模型推理后的文件路径
    :return: 逐用户归因后的文件路径
    """
    logger.info(f"当前时间{datetime.now()}, 正在进行{p3_out_file_dir}的逐用户归因")
    p4_out_file_dir = str(
        Path(predict_settings.PREDICT_RESULT_DIR)
        / date_time_str
        / f"p4_wide_{date_time_str}.parquet"
    )
    p4_args = Step4AttributeArgs(
        src=p3_out_file_dir,
        out=p4_out_file_dir,
        calib=predict_settings.ATTRIBUTION_CALIB_DIR,
    )
    p4_run(p4_args)
    logger.info(
        f"当前时间{datetime.now()}, 逐用户归因数据{p3_out_file_dir}完成, 输出文件{p4_out_file_dir}"
    )
    return p4_out_file_dir


def run_pipeline(date_time_str: str):
    """
    运行预测管道
    :param date_time_str: 日期时间字符串
    :return: 是否成功
    """
    # 先做输入文件检查并记录问题(只记录不拦截), 再跑预测
    try:
        check_input_files(date_time_str)
    except Exception as e:
        logger.error(f"[输入检查] 检查过程异常(不拦截预测): {e}")
    p1_out_file_dir = run_p1(date_time_str)
    p2_out_file_dir = run_p2(p1_out_file_dir, date_time_str)
    p3_out_file_dir = run_p3(p2_out_file_dir, date_time_str)
    run_p4(p3_out_file_dir, date_time_str)
    return True
