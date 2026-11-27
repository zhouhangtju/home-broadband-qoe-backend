import argparse
import shutil

from config.predict_settings import DUCKDB_CACHE_DIR
from insertdb.run_insertdb import run_insertdb_pipeline
from loguru import logger

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run入库管道")
    parser.add_argument("date_time_str", type=str, help="日期时间字符串")
    parser.add_argument(
        "--no-clean-temp",
        dest="clean_temp",
        action="store_false",
        default=True,
        help="不清理临时文件（默认会清理）",
    )
    args = parser.parse_args()

    run_insertdb_pipeline(args.date_time_str)

    if args.clean_temp:
        logger.info(f"入库管道{args.date_time_str}入库完成, 对临时文件进行清理")
        shutil.rmtree(DUCKDB_CACHE_DIR, ignore_errors=True)
        logger.info("临时文件清理完成")
    else:
        logger.info(f"入库管道{args.date_time_str}入库完成, 保留临时文件")
