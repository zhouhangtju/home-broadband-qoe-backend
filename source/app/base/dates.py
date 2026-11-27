"""日期目录定位: DATABASE_ROOT_DIR/{YYYYMMDD}。"""
import re
from pathlib import Path

from config.database_settings import DATABASE_ROOT_DIR


def resolve_date_dir(datetime_str: str) -> Path:
    """定位日期目录: 精确匹配, 不存在则抛 FileNotFoundError(不回退其他日期)。"""
    date = re.sub(r"\D", "", datetime_str)[:8]
    date_dir = Path(DATABASE_ROOT_DIR) / date
    if not date_dir.is_dir():
        raise FileNotFoundError(f"日期 {date} 没有数据 (目录 {date_dir} 不存在)")
    return date_dir
