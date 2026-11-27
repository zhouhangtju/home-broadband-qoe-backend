#!/bin/bash

# ============================================================
# 指定日期运行统计: 以传入日期为统计日, 与之前最近的可用日期配对取交集
# 用法:
#   bash run_static_by_date.sh 20260728
#   bash run_static_by_date.sh 20260728 20260726   # 显式指定配对日
# 与 run_static.sh 的区别:
#   - run_static.sh       自动取数据库里最近一天, 同时跑 top1k + screen_stats
#   - run_static_by_date.sh  用户指定统计日, 只跑 top1k(上屏后续手动跑)
# ============================================================

set -e
set -u

# ---------- 参数校验 ----------
if [ $# -lt 1 ]; then
  echo "用法: bash $(basename "$0") <stat_date YYYYMMDD> [pair_date YYYYMMDD]" >&2
  echo "示例: bash $(basename "$0") 20260728" >&2
  echo "      bash $(basename "$0") 20260728 20260726" >&2
  exit 1
fi

STAT_DATE="$1"
PAIR_DATE="${2:-}"

if ! [[ "${STAT_DATE}" =~ ^[0-9]{8}$ ]]; then
  echo "错误: stat_date 必须是 8 位数字(YYYYMMDD), 实际: ${STAT_DATE}" >&2
  exit 1
fi

if [ -n "${PAIR_DATE}" ] && ! [[ "${PAIR_DATE}" =~ ^[0-9]{8}$ ]]; then
  echo "错误: pair_date 必须是 8 位数字(YYYYMMDD), 实际: ${PAIR_DATE}" >&2
  exit 1
fi

# ---------- 目录准备 ----------
RUN_DATE=$(date +%Y%m%d)
LOG_BASE="/data/sftp/mysftp/v2/auto_task_run_logs"
TOP1K_LOG_DIR="${LOG_BASE}/manual_static_by_date_top1k"
mkdir -p "${TOP1K_LOG_DIR}"

# ---------- 组装 python 命令 ----------
PY_ARGS="--stat-date ${STAT_DATE}"
if [ -n "${PAIR_DATE}" ]; then
  PY_ARGS="${PY_ARGS} --pair-date ${PAIR_DATE}"
fi

LOG_FILE="auto_static_by_date_top1k_${STAT_DATE}_run${RUN_DATE}.log"

echo "[run_static_by_date] stat_date=${STAT_DATE} pair_date=${PAIR_DATE:-auto} log=${TOP1K_LOG_DIR}/${LOG_FILE}"

# ---------- docker 跑 static_by_date.py ----------
docker run --rm --name static_by_date_top1k_${STAT_DATE}_${RUN_DATE} \
  -v /data/sftp/mysftp/upload:/data \
  -v /data/sftp/mysftp/v2/duckdb_cache:/duckdb_cache \
  -v /data/sftp/mysftp/v2/predict_tmp:/predict_temp \
  -v /data/sftp/mysftp/v2/predict_res:/predict_res \
  -v /home/zzaistudio/workspace/backendv2/source:/app \
  -v /data/sftp/mysftp/v2/database:/database \
  -v "${TOP1K_LOG_DIR}:/logs" \
  --workdir /app \
  backendv2:v1.0.1 \
  bash -c "python static_by_date.py ${PY_ARGS} > /logs/${LOG_FILE} 2>&1"

echo "static_by_date (stat_date=${STAT_DATE}) 执行完成"
echo "日志: ${TOP1K_LOG_DIR}/${LOG_FILE}"
