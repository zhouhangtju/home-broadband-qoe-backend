import re
from pathlib import Path
from config import predict_settings
from loguru import logger
from pydantic import BaseModel

DATA_FORMAT = {
    "sdev": "A_FT_RE_ST_HGU_IGW_SDEV_UR_D_",
    "igw": "A_FT_SE_ST_FB_IGW_BASE_UR_D_",
    "hthp": "D_RE_BA_NRE_TRAN_HTHP_USER_D_",
    "profile": "dwd_hgu_profile_d_",
}

class DataFile(BaseModel):
    sdev: str
    igw: str
    hthp: str
    profile: str

def find_data_file(date_time_str: str) -> DataFile:
    search_dir = Path(predict_settings.DATA_DIR)
    if not search_dir.is_dir():
        raise FileNotFoundError(f"数据目录不存在: {search_dir}")

    # 将日期统一成 8 位纯数字 "20260801"
    date_clean = re.sub(r"\D", "", date_time_str)

    result = {}
    for key, prefix in DATA_FORMAT.items():
        # 匹配模式：以 prefix 开头，中间可以有任意内容，包含日期，以常见扩展名结束
        pattern = f"*{prefix}*{date_clean}*.*"

        matched = next(
            (f for f in search_dir.rglob(pattern) if f.is_file()),
            None
        )
        result[key] = str(matched) if matched else ""

    missing = [k for k, v in result.items() if not v]
    if missing:
        raise FileNotFoundError(
            f"未找到以下数据文件: {missing}\n"
            f"  搜索目录: {search_dir}\n"
            f"  日期: {date_clean}\n"
            f"  已找到: { {k: v for k, v in result.items() if v} }"
        )

    logger.info(f"已找到全部数据文件 (日期 {date_clean}):")
    for k, v in result.items():
        logger.info(f"  {k:8s} {v}")

    return DataFile(**result)