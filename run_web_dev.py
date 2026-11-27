#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地开发启动器: 把数据目录指到 source/temp 测试数据后拉起 web 服务。

用法(仓库根目录):
    .venv/bin/python run_web_dev.py [端口]   # 默认 10000
访问 http://127.0.0.1:<端口>/ 即前端页面。
"""

import sys
from pathlib import Path

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 10000

sys.path.insert(0, str(Path(__file__).parent / "source"))

# 必须在导入任何业务模块之前改写配置(各模块在 import 时绑定路径)
import config.database_settings as _ds
import config.predict_settings as _ps

TEMP = (Path(__file__).parent / "source" / "temp").resolve()
_ds.DATABASE_ROOT_DIR = str(TEMP)
_ps.DATA_DIR = str(TEMP / "data")
_ps.PREDICT_RESULT_DIR = str(TEMP / "predict_res")
_ps.DUCKDB_CACHE_DIR = TEMP / ".duckdb_cache"

import uvicorn

from main_app import app  # noqa: E402

if __name__ == "__main__":
    print(f"数据目录: {TEMP}")
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="info")
