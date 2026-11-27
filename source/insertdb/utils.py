"""insertdb 各阶段共用工具。"""

from pathlib import Path

import duckdb
from config import predict_settings


def connect_duckdb() -> duckdb.DuckDBPyConnection:
    """建立启用磁盘缓存的 DuckDB 连接。"""
    cache_dir = Path(predict_settings.DUCKDB_CACHE_DIR)
    cache_dir.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.execute(f"PRAGMA temp_directory='{cache_dir}'")  # 内存不足时落盘
    con.execute("PRAGMA preserve_insertion_order=false")
    if predict_settings.DUCKDB_PROCESS_THREADS > 0:
        con.execute(f"PRAGMA threads={predict_settings.DUCKDB_PROCESS_THREADS}")
    return con


def count_parquet(con: duckdb.DuckDBPyConnection, fp: Path) -> int:
    """统计 parquet 文件行数。"""
    row = con.execute(f"SELECT count(*) FROM read_parquet('{fp}')").fetchone()
    return int(row[0]) if row else 0
