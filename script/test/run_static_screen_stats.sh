#!/bin/bash

# 获取当前日期，格式如 20260831
DATE=$(date +%Y%m%d)

LOG_DIR="/data/sftp/mysftp/v2/auto_task_run_logs/auto_static_screen_stats"
mkdir -p "${LOG_DIR}"

docker run -d --rm --name auto_static_screen_stats_${DATE} \
  -v /data/sftp/mysftp/upload:/data \
  -v /data/sftp/mysftp/v2/duckdb_cache:/duckdb_cache \
  -v /data/sftp/mysftp/v2/predict_tmp:/predict_temp \
  -v /data/sftp/mysftp/v2/predict_res:/predict_res \
  -v /home/zzaistudio/workspace/backendv2/source:/app \
  -v /data/sftp/mysftp/v2/database:/database \
  -v "${LOG_DIR}:/logs" \
  --workdir /app \
  backendv2:v1.0.1 \
  bash -c "python static_screen_stats.py > /logs/auto_static_screen_stats_${DATE}.log 2>&1"

echo "流水线执行完成"