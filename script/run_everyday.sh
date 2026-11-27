#!/bin/bash

DATE=${1:-$(date +%Y%m%d)}

# 日志目录
LOG_BASE="/data/sftp/mysftp/v2/auto_task_run_logs"
PREDICT_LOG_DIR="${LOG_BASE}/auto_predict"
INSERT_LOG_DIR="${LOG_BASE}/auto_insert"
mkdir -p "${PREDICT_LOG_DIR}" "${INSERT_LOG_DIR}"

# ---------- 第一个任务：预测 ----------
docker run --rm --name predict_pipeline_${DATE} \
  -v /data/sftp/mysftp/upload:/data \
  -v /data/sftp/mysftp/v2/duckdb_cache:/duckdb_cache \
  -v /data/sftp/mysftp/v2/predict_tmp:/predict_temp \
  -v /data/sftp/mysftp/v2/predict_res:/predict_res \
  -v /home/zzaistudio/workspace/backendv2/source:/app \
  -v /data/sftp/mysftp/v2/database:/database \
  -v "${PREDICT_LOG_DIR}:/logs" \
  --workdir /app \
  backendv2:v1.0.1 \
  bash -c "python p1_run_netsatisfaction_predict_pipeline.py ${DATE} > /logs/predict_${DATE}.log 2>&1"

echo "预测任务执行完成"

# ---------- 第二个任务：插入数据库 ----------
docker run --rm --name insertdb_${DATE} \
  -v /data/sftp/mysftp/upload:/data \
  -v /data/sftp/mysftp/v2/duckdb_cache:/duckdb_cache \
  -v /data/sftp/mysftp/v2/predict_tmp:/predict_temp \
  -v /data/sftp/mysftp/v2/predict_res:/predict_res \
  -v /home/zzaistudio/workspace/backendv2/source:/app \
  -v /data/sftp/mysftp/v2/database:/database \
  -v "${INSERT_LOG_DIR}:/logs" \
  --workdir /app \
  backendv2:v1.0.1 \
  bash -c "python p2_run_insert_db.py ${DATE} > /logs/insertdb_${DATE}.log 2>&1"

echo "数据库插入任务执行完成"