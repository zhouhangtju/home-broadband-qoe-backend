#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""多输出单模型: multi_strategy='multi_output_tree' 的 XGBRegressor。

与 p3 逐列方案的区别: 一个 booster、一套树结构, 叶子是 29 维向量,
所有目标共享分裂 (能表达目标间相关性, 如 DISCONN_CNT 与 WEAKWIFI_RATE 联动)。

数据: 清洗版配对 ts_pair_*_clean.parquet, 取样口径与 p3 一致 (各 100 万行, seed 42/43)。
label 不允许 NaN: 逐列用训练均值填补后训练; 评估仍在原始非空行掩码上做,
与 p3 同口径。输出单文件 time_model/multi_output_model.json + metrics_multi.json。
"""
import json
import time
from pathlib import Path

import duckdb
import numpy as np
import xgboost as xgb
from loguru import logger

BASE = Path("/workspace/timeserires_predict")
OUT = BASE / "ts_out"
MODEL_DIR = BASE / "time_model"
SPEC = json.loads((BASE / "timeseries_feature.json").read_text(encoding="utf-8"))
FEATS = SPEC["numeric_cols"] + SPEC["profile_flag_cols"]
TRAIN_PAIR = OUT / "ts_pair_20260727_20260728_clean.parquet"
TEST_PAIR = OUT / "ts_pair_20260728_20260729_clean.parquet"
SAMPLE = 1_000_000

con = duckdb.connect()
con.execute("PRAGMA threads=16")


def load(fp: Path, seed: int):
    cols = ", ".join([f'"in_{c}"' for c in FEATS] + [f'"out_{c}"' for c in FEATS])
    df = con.execute(
        f"SELECT {cols} FROM read_parquet('{fp}') "
        f"USING SAMPLE reservoir({SAMPLE} ROWS) REPEATABLE ({seed})").df()
    X = df[[f"in_{c}" for c in FEATS]].to_numpy(dtype=np.float32)
    Y = df[[f"out_{c}" for c in FEATS]].to_numpy(dtype=np.float32)
    return X, Y


def metrics(y, p):
    e = p - y
    ss_tot = float(np.sum((y - y.mean()) ** 2))
    return (float(np.mean(np.abs(e))), float(np.sqrt(np.mean(e * e))),
            1.0 - float(np.sum(e * e)) / ss_tot if ss_tot > 0 else None)


t0 = time.time()
Xtr, Ytr_raw = load(TRAIN_PAIR, seed=42)
Xte, Yte_raw = load(TEST_PAIR, seed=43)
logger.info(f"训练 {Xtr.shape[0]:,} / 测试 {Xte.shape[0]:,} 行, "
            f"{Xtr.shape[1]} 输入 -> {Ytr_raw.shape[1]} 输出 (multi_output_tree)")

# label 均值填补 (仅训练用; 评估用原始值+非空掩码)
col_mean = np.nanmean(Ytr_raw, axis=0)
Ytr = np.where(np.isnan(Ytr_raw), col_mean, Ytr_raw).astype(np.float32)

tm = time.time()
model = xgb.XGBRegressor(
    n_estimators=300, learning_rate=0.1, max_depth=6,
    subsample=0.8, colsample_bytree=0.8,
    tree_method="hist", multi_strategy="multi_output_tree",
    n_jobs=32, random_state=42, objective="reg:squarederror")
model.fit(Xtr, Ytr)
logger.info(f"训练完成 {time.time() - tm:.0f}s")

pred = model.predict(Xte)  # (n_test, 29)
model.save_model(str(MODEL_DIR / "multi_output_model.json"))

results = {}
for i, f in enumerate(FEATS):
    yte = Yte_raw[:, i]
    te_m = ~np.isnan(yte)
    ytr_v = Ytr_raw[:, i]
    tr_m = ~np.isnan(ytr_v)
    row = {"target_null_rate": {"train": float(1 - tr_m.mean()),
                                "test": float(1 - te_m.mean())}}
    if te_m.sum() == 0 or tr_m.sum() == 0:
        row["status"] = "target_all_null"
        results[f] = row
        logger.warning(f"[{i+1:2d}/29] {f:26s} 全空, 跳过评估")
        continue
    pers = Xte[te_m, i].copy()
    pers[np.isnan(pers)] = float(np.mean(ytr_v[tr_m]))
    mae_p, rmse_p, r2_p = metrics(yte[te_m], pers)
    row["persistence"] = {"mae": mae_p, "rmse": rmse_p, "r2": r2_p}
    tr_std, te_std = float(np.std(ytr_v[tr_m])), float(np.std(yte[te_m]))
    if tr_std == 0 or te_std == 0:
        row["status"] = ("train_target_constant" if tr_std == 0
                         else "test_target_constant")
        results[f] = row
        logger.warning(f"[{i+1:2d}/29] {f:26s} 目标恒定, 仅记录 persistence")
        continue
    mae_m, rmse_m, r2_m = metrics(yte[te_m], pred[te_m, i])
    row["status"] = "ok"
    row["model"] = {"mae": mae_m, "rmse": rmse_m, "r2": r2_m}
    results[f] = row
    logger.info(f"[{i+1:2d}/29] {f:26s} MAE {mae_m:.6g} (pers {mae_p:.6g}) "
                f"R2 {r2_m:+.4f} (pers {r2_p:+.4f})")

(OUT / "metrics_multi.json").write_text(
    json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
logger.info(f"完成: 单模型 {MODEL_DIR / 'multi_output_model.json'} "
            f"({(MODEL_DIR / 'multi_output_model.json').stat().st_size / 1e6:.1f} MB), "
            f"指标 {OUT / 'metrics_multi.json'}, 总耗时 {time.time() - t0:.0f}s")
