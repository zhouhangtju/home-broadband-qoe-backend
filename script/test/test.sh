docker run -it --rm --name test \
  -v /data/sftp/mysftp/upload:/data \
  -v /data/sftp/mysftp/v2/duckdb_cache:/duckdb_cache \
  -v /data/sftp/mysftp/v2/predict_tmp:/predict_temp \
  -v /data/sftp/mysftp/v2/predict_res:/predict_res \
  -v /home/zzaistudio/workspace/backendv2/source:/app \
  -v /data/sftp/mysftp/v2/database:/database \
  -v "${LOG_DIR}:/logs" \
  --workdir /app \
  backendv2:v1.0.1 \
  bash