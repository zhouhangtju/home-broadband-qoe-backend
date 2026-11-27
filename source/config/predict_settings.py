### 数据相关配置
DATA_DIR = (
    "/data"  # 数据存放位置
)


##### 临时文件
PREDICT_TEMP_DIR = "/predict_temp"  # 用于预测临时文件的存放位置
DUCKDB_CACHE_DIR = "/duckdb_cache"  # DUCKDB缓存目录


##### 预测产物
PREDICT_RESULT_DIR = "/predict_res"  # 用于预测结果存放的位置

###### 预测相关配置

PREDICT_MODEL_DIR = "data/netsatisfaction/model/xgb_model.json"  # 模型文件相对路径
FEATURE_PIPELINE_DIR = "data/netsatisfaction/feature_pipeline.json"  # 特征工程管道文件相对路径
FEATURE_DIR = "data/netsatisfaction/feature.json"  # 特征文件存放位置
ATTRIBUTION_CALIB_DIR = "data/netsatisfaction/attribution_calib.json"
ALLOW_DEAD_PROFILE_COLS = "column082,column114,column086,column120"
PREDICT_TOP_K_SETTINGS = 0.0005

###### 时序预测相关配置

TIMESERIES_MODEL_DIR = "data/timeseries/multi_output_model.json"  # 时序模型(29 特征 日->次日)
TIMESERIES_FEATURE_DIR = "data/timeseries/timeseries_feature.json"  # 29 特征清单, 列序与模型一致勿改
TIMESERIES_CLEAN_RULES_DIR = "data/timeseries/clean_rules.json"  # 输入清洗规则
TIMESERIES_PREDICT_DAYS = 2  # 向后预测天数(递推: 后一天输出作为再后一天输入)

###### 其他配置

DUCKDB_PROCESS_THREADS = 0  # 自动根据系统核心数分配
