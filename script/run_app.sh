docker run -d --name web \
  -v /data/sftp/mysftp/upload:/data \
  -v /data/sftp/mysftp/v2/duckdb_cache:/duckdb_cache \
  -v /data/sftp/mysftp/v2/predict_tmp:/predict_temp \
  -v /data/sftp/mysftp/v2/predict_res:/predict_res \
  -v /home/zzaistudio/workspace/backendv2/source:/app \
  -v /data/sftp/mysftp/v2/database:/database \
  -v "${PREDICT_LOG_DIR}:/logs" \
  --workdir /app \
  backendv2:v1.0.1 \
  python main_app.py
