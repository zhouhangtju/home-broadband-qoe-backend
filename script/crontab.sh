0 16,18,20,22 * * * /home/zhouhang3/download_hgu_profile.sh >> /home/zhouhang3/logs/cron.txt 2>&1

# 每天 0:00 执行 auto_remove_task.sh
0 0 * * * /home/zzaistudio/tasks/auto_remove_task.sh >> /data/sftp/mysftp/auto_task_run_logs/auto_remove/clean_old_files_$(date +\%Y\%m\%d).log 2>&1

# 每天 1:00 执行 run_everyday.sh，传入 5 天前的日期
0 1 * * * /home/zzaistudio/tasks/run_everyday.sh $(/usr/bin/date -d "5 days ago" +\%Y\%m\%d) >> /data/sftp/mysftp/auto_task_run_logs/run_everyday_$(date +\%Y\%m\%d).log 2>&1

# 每天 12:00 执行 run_static.sh（每天与前一天取交集，滚动统计）
0 12 * * * /home/zzaistudio/tasks/run_static.sh