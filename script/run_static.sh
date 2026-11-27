#!/bin/bash

# 自动获取当前日期（无需参数）
DATE=$(date +%Y%m%d)

LOG_BASE="/data/sftp/mysftp/v2/auto_task_run_logs"
TOP1K_LOG_DIR="${LOG_BASE}/auto_static_2day_top1k"
SCREEN_LOG_DIR="${LOG_BASE}/auto_static_screen_stats"
mkdir -p "${TOP1K_LOG_DIR}" "${SCREEN_LOG_DIR}"

# ---------- 第三个任务：static_2day_top1k ----------
docker run --rm --name static_top1k_${DATE} \
  -v /data/sftp/mysftp/upload:/data \
  -v /data/sftp/mysftp/v2/duckdb_cache:/duckdb_cache \
  -v /data/sftp/mysftp/v2/predict_tmp:/predict_temp \
  -v /data/sftp/mysftp/v2/predict_res:/predict_res \
  -v /home/zzaistudio/workspace/backendv2/source:/app \
  -v /data/sftp/mysftp/v2/database:/database \
  -v "${TOP1K_LOG_DIR}:/logs" \
  --workdir /app \
  backendv2:v1.0.1 \
  bash -c "python static_2day_top1k.py > /logs/auto_static_2day_top1k_${DATE}.log 2>&1"

echo "static_2day_top1k 执行完成"

# ---------- 第四个任务：static_screen_stats ----------
docker run --rm --name auto_static_screen_stats_${DATE} \
  -v /data/sftp/mysftp/upload:/data \
  -v /data/sftp/mysftp/v2/duckdb_cache:/duckdb_cache \
  -v /data/sftp/mysftp/v2/predict_tmp:/predict_temp \
  -v /data/sftp/mysftp/v2/predict_res:/predict_res \
  -v /home/zzaistudio/workspace/backendv2/source:/app \
  -v /data/sftp/mysftp/v2/database:/database \
  -v "${SCREEN_LOG_DIR}:/logs" \
  --workdir /app \
  backendv2:v1.0.1 \
  bash -c "python static_screen_stats.py > /logs/auto_static_screen_stats_${DATE}.log 2>&1"

echo "static_screen_stats 执行完成"