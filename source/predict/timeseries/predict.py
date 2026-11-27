#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""时序预测: real_top_1k 用户的数值性能特征向后 N 天预测。

输入: DATABASE_ROOT_DIR/{入库日期}/real_top_1k_{批次}.parquet
      (多个日期目录时取最新一份)
模型: TIMESERIES_MODEL_DIR —— multi-output XGBRegressor,
      当日 29 个数值特征 -> 次日 29 个特征, 列序见 TIMESERIES_FEATURE_DIR
输出: 输入同目录 ts_predict_{批次}.parquet:
      - 用户/地域/类别列原值透传(类别数据不做预测, 用原数据)
      - pred_d{i}_{特征} × 29 × N 天, 递推预测:
        pred_d1 = model(T日输入), pred_d2 = model(pred_d1), ...

口径与训练一致的三处修正:
  1. 输入套用 TIMESERIES_CLEAN_RULES_DIR 清洗规则(inf/物理上限/-1 哨兵 -> NULL)
  2. real_top_1k 缺 3 个恒定特征列, 按训练时恒定值常量填充
     (依据 timeseries_feature.json known_caveats)
  3. PORT_SPEED / WIFI_DISTRUB / prof_column114 / prof_column120 训练时目标恒定,
     对应预测列只是常数占位, 无预测意义。
"""
import argparse
import json
import re
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import xgboost as xgb
from config import database_settings, predict_settings
from loguru import logger
from pydantic import BaseModel, Field


class DataQualityError(Exception):
    """数据质量或参数错误。run() 内部通过抛出本异常代替 die()/sys.exit()。"""


class TimeseriesPredictArgs(BaseModel):
    date_time_str: str = Field(description="批次日期, 用于定位 real_top_1k 名单")
    out: str = Field(
        default="",
        description="输出 parquet, 默认输入同目录 ts_predict_{date}.parquet",
    )


# 模型特征名 -> real_top_1k(joined_wide 口径)列名
FEATURE_ALIAS = {
    "SUBDEVICELENGTH": "subdevice_length",
    "SUBDEVICEMAXTXRATE": "subdevice_max_tx_rate",
    "SUBDEVICEMAXRXRATE": "subdevice_max_rx_rate",
    "LANNEGBITRATE": "lan_neg_bitrate",
    "RUNINGTIME": "running_time",
    "CPURATE": "cpu_rate",
    "RAMRATE": "ram_rate",
    "PONTXPOWER": "pon_tx_power",
    "PONRXPOWER": "pon_rx_power",
    "INTERFERENCEPERCENT_35": "interference_percent_35",
    "INTERFERENCEPERCENT_CNT": "interference_percent_cnt",
    "USOFF_UR_CNT": "usoff_ur_cnt",
    "PORT_SPEED": "port_speed",
    "WIFI_DISTRUB": "wifi_distrub",
    "WEAKWIFI_RATE": "weakwifi_rate",
    "OLT_UP_PEAK_BW_UTIL": "olt_up_peak_bw_util",
    "OLT_PON_PEAK_BW_UTIL": "olt_pon_peak_bw_util",
    "DISCONN_CNT": "disconn_cnt",
    "DISCONN_MORE_CNT": "disconn_more_cnt",
    "TCP_GT300_RATE": "tcp_gt300_rate",
    "LOSTPCK_RATE": "lostpck_rate",
    "VD_WIFISIGNALSTRENGTH": "vd_wifi_signal_strength",
}

# real_top_1k 中不存在的恒定特征列 -> 训练时恒定值填充
# (timeseries_feature.json known_caveats: PORT_SPEED 恒1, WIFI_DISTRUB 全-1 哨兵,
#  prof_column114 全0)
CONSTANT_FEATURES = {
    "PORT_SPEED": 1.0,
    "WIFI_DISTRUB": -1.0,
    "prof_column114": 0.0,
}

# 类别列: 不预测, 原值透传
CATEGORICAL_COLUMNS = [
    "user_name",
    "city",
    "district",
    "manufacturer",
    "model",
    "wlan_radio_type",
    "ssid_enable",
]


def _find_real_top_1k(date_time_str: str) -> Path:
    """定位 real_top_1k_{date}.parquet: 优先批次日期目录, 兼容旧的入库当天目录(取最新)。"""
    root = Path(database_settings.DATABASE_ROOT_DIR)
    name = f"real_top_1k_{date_time_str}.parquet"
    exact = root / date_time_str / name
    if exact.is_file():
        return exact
    found = sorted(p for p in root.glob(f"*/{name}") if p.is_file())
    if not found:
        raise DataQualityError(f"未找到 {name} (搜索目录 {root}/{{日期}}/)")
    return found[-1]


def _apply_rule(v: pd.Series, rule: str) -> pd.Series:
    """单条清洗规则 -> 布尔掩码(命中即置 NULL), 规则形如 '> 1e7' / '= -1'。"""
    m = re.match(r"(>=|<=|>|<|!=|=)\s*(.+)", rule.strip())
    if not m:
        raise DataQualityError(f"无法解析清洗规则: {rule!r}")
    op, raw = m.group(1), m.group(2)
    threshold = float(raw)
    ops = {
        ">": lambda s: s > threshold,
        ">=": lambda s: s >= threshold,
        "<": lambda s: s < threshold,
        "<=": lambda s: s <= threshold,
        "=": lambda s: s == threshold,
        "!=": lambda s: s != threshold,
    }
    return ops[op](v)


def run(args: TimeseriesPredictArgs) -> bool:
    """
    核心流程: 读取 real_top_1k, 递推预测 N 天数值特征, 写出 parquet。
    所有异常直接抛出; 成功返回 True。
    """
    t_start = time.time()
    date = args.date_time_str
    days = predict_settings.TIMESERIES_PREDICT_DAYS
    if not 1 <= days <= 7:
        raise DataQualityError(f"TIMESERIES_PREDICT_DAYS={days} 超出 (0,7] 区间")

    in_fp = _find_real_top_1k(date)
    out_fp = Path(args.out) if args.out else in_fp.parent / f"ts_predict_{date}.parquet"

    logger.info(f"时序预测开始  批次 {date}  输入 {in_fp}")

    # ---------- 特征清单 / 清洗规则 / 模型 ----------
    spec = json.loads(
        Path(predict_settings.TIMESERIES_FEATURE_DIR).read_text(encoding="utf-8")
    )
    feats = spec["numeric_cols"] + spec["profile_flag_cols"]
    rules = {
        k: v
        for k, v in json.loads(
            Path(predict_settings.TIMESERIES_CLEAN_RULES_DIR).read_text(
                encoding="utf-8"
            )
        ).items()
        if not k.startswith("_")
    }
    model = xgb.XGBRegressor()
    model.load_model(predict_settings.TIMESERIES_MODEL_DIR)
    booster_names = model.get_booster().feature_names
    if booster_names:
        # 模型带列名时严格校验; 本模型以无列名 numpy 训练, 列序契约由特征清单保证
        if booster_names != feats:
            raise DataQualityError(
                f"模型输入列序与特征清单不一致:\n  模型: {booster_names}\n  清单: {feats}"
            )
    else:
        logger.info("  模型未内嵌列名, 按特征清单列序输入 (timeseries_feature.json 勿改序)")

    # ---------- 取数 + 清洗(与训练同口径) ----------
    df = pd.read_parquet(in_fp)
    miss_alias = [
        f
        for f in feats
        if f not in CONSTANT_FEATURES and FEATURE_ALIAS.get(f, f) not in df.columns
    ]
    if miss_alias:
        raise DataQualityError(f"real_top_1k 缺少特征列: {miss_alias}")
    x = pd.DataFrame(index=df.index)
    for f in feats:
        if f in CONSTANT_FEATURES:
            x[f] = CONSTANT_FEATURES[f]
        else:
            v = pd.to_numeric(df[FEATURE_ALIAS.get(f, f)], errors="coerce")
            v = v.where(np.isfinite(v))  # inf/-inf -> NULL, 全局规则
            if f in rules:
                v = v.mask(_apply_rule(v, rules[f]))
            x[f] = v
    logger.info(f"  输入 {len(df):,} 用户 × {len(feats)} 特征, 清洗规则 {len(rules)} 条已套用")

    # ---------- 递推预测 N 天 ----------
    preds: list[np.ndarray] = []
    cur = x.to_numpy(dtype=np.float32)
    for i in range(days):
        cur = model.predict(cur)
        assert cur.shape == (len(df), len(feats)), (
            f"模型输出形状 {cur.shape} 与特征数不符, 检查列序/版本"
        )
        preds.append(cur)
        # 恒定占位列预测值无意义, 递推时回填训练常量, 避免噪声进入下一轮
        for f, c in CONSTANT_FEATURES.items():
            cur[:, feats.index(f)] = c
    logger.info(f"  预测完成: 递推 {days} 天 (d1..d{days})")

    # ---------- 输出: 类别列原值 + 各天预测 ----------
    res = df[CATEGORICAL_COLUMNS].copy()
    for i, pred in enumerate(preds, start=1):
        res = pd.concat(
            [res,
             pd.DataFrame(
                 pred.astype(np.float32),
                 columns=[f"pred_d{i}_{f}" for f in feats],
                 index=res.index,
             )],
            axis=1,
        )
    out_fp.parent.mkdir(parents=True, exist_ok=True)
    res.to_parquet(out_fp, index=False, compression="zstd")

    logger.info(
        f"时序预测完成  {out_fp}  {len(res):,} 行 × {len(res.columns)} 列  "
        f"{out_fp.stat().st_size / 1e6:,.1f} MB  总耗时 {time.time() - t_start:.1f}s\n"
        f"  (注: PORT_SPEED/WIFI_DISTRUB/prof_column114/prof_column120 "
        f"训练时目标恒定, 对应预测列为常数占位)"
    )
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="real_top_1k 时序预测")
    parser.add_argument("date_time_str", type=str, help="日期时间字符串")
    parser.add_argument("--out", type=str, default="", help="输出 parquet 路径(可选)")
    cli_args = parser.parse_args()

    run(TimeseriesPredictArgs(date_time_str=cli_args.date_time_str, out=cli_args.out))
