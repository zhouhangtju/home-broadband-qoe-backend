"""网络质量预测服务: real_top_1k 名单与后两天时序预测。

数据来源:
    DATABASE_ROOT_DIR/{日期}/real_top_1k_{日期}.parquet   预测名单(质差用户+工单交叉)
    DATABASE_ROOT_DIR/{日期}/ts_predict_{日期}.parquet    29 特征后两天预测值
口径: 低满概率 score = probability × 100 (1~100);
     特征名与 timeseries_feature.json 的模型特征清单一致。
"""

import json
from pathlib import Path

import pandas as pd
from config import predict_settings
from predict.timeseries.predict import CONSTANT_FEATURES, FEATURE_ALIAS

from app.base.dates import resolve_date_dir


def _feature_names() -> list[str]:
    """时序模型 29 特征(列序与模型一致)。"""
    spec = json.loads(
        Path(predict_settings.TIMESERIES_FEATURE_DIR).read_text(encoding="utf-8")
    )
    return spec["numeric_cols"] + spec["profile_flag_cols"]


# 特征代码 -> 中文业务指标名(无映射的回退原代码)
FEATURE_NAME_CN = {
    "SUBDEVICELENGTH": "子设备数量",
    "SUBDEVICEMAXTXRATE": "子设备最大发送速率",
    "SUBDEVICEMAXRXRATE": "子设备最大接收速率",
    "LANNEGBITRATE": "端口协商速率",
    "RUNINGTIME": "运行时长",
    "CPURATE": "CPU占用率",
    "RAMRATE": "内存占用率",
    "PONTXPOWER": "光发送功率",
    "PONRXPOWER": "光接收功率",
    "INTERFERENCEPERCENT_35": "干扰占比",
    "INTERFERENCEPERCENT_CNT": "干扰次数",
    "USOFF_UR_CNT": "异常上网记录次数",
    "PORT_SPEED": "端口速率",
    "WIFI_DISTRUB": "WIFI干扰值",
    "WEAKWIFI_RATE": "弱WIFI占比",
    "OLT_UP_PEAK_BW_UTIL": "OLT上联峰值带宽利用率",
    "OLT_PON_PEAK_BW_UTIL": "OLT PON口峰值带宽利用率",
    "DISCONN_CNT": "掉线次数",
    "DISCONN_MORE_CNT": "多次掉线计数",
    "TCP_GT300_RATE": "TCP时延超300ms占比",
    "LOSTPCK_RATE": "丢包率",
    "VD_WIFISIGNALSTRENGTH": "视频业务WIFI信号强度",
    "prof_column007": "强光",
    "prof_column008": "弱光",
    "prof_column016": "WIFI射频干扰",
    "prof_column082": "路由器低接收速率",
    "prof_column086": "路由器弱覆盖",
    "prof_column114": "HGU LAN口低接收速率",
    "prof_column120": "组网路由器WAN口低协商",
}


# 指标单位(展示用, 拼在中文指标名后); 标记类/无明确单位的指标不列
FEATURE_UNITS = {
    "SUBDEVICELENGTH": "台",
    "SUBDEVICEMAXTXRATE": "Mbps",
    "SUBDEVICEMAXRXRATE": "Mbps",
    "LANNEGBITRATE": "Mbps",
    "RUNINGTIME": "秒",
    "CPURATE": "%",
    "RAMRATE": "%",
    "PONTXPOWER": "dBm",
    "PONRXPOWER": "dBm",
    "INTERFERENCEPERCENT_35": "%",
    "INTERFERENCEPERCENT_CNT": "次",
    "USOFF_UR_CNT": "次",
    "PORT_SPEED": "Mbps",
    "WEAKWIFI_RATE": "%",
    "OLT_UP_PEAK_BW_UTIL": "%",
    "OLT_PON_PEAK_BW_UTIL": "%",
    "DISCONN_CNT": "次",
    "DISCONN_MORE_CNT": "次",
    "TCP_GT300_RATE": "%",
    "LOSTPCK_RATE": "%",
    "VD_WIFISIGNALSTRENGTH": "dBm",
}


def metric_display_name(feature: str) -> str:
    """中文指标名 + 单位, 如「光接收功率(dBm)」; 无单位的只出中文名。"""
    cn = FEATURE_NAME_CN.get(feature, feature)
    unit = FEATURE_UNITS.get(feature)
    return f"{cn}({unit})" if unit else cn


def metric_display_value(value) -> float | None:
    """指标数值统一保留 2 位小数; 缺失(NaN/None)返回 None。"""
    if value is None or pd.isna(value):
        return None
    return round(float(value), 2)


def _parquet_fp(datetime_str: str, name: str) -> Path:
    """日期目录下的名单/预测 parquet, 不存在则抛 FileNotFoundError。"""
    date_dir = resolve_date_dir(datetime_str)
    fp = date_dir / f"{name}_{date_dir.name}.parquet"
    if not fp.exists():
        raise FileNotFoundError(f"该日期没有{name}数据: {fp}")
    return fp


def get_predicted_users(
    datetime_str: str,
    city: str | None,
    district: str | None,
    user_id: str | None,
    page_index: int,
    page_row_size: int,
) -> dict:
    """预测用户名单分页: 城市/区县/用户过滤, 按名单排名升序。"""
    df = pd.read_parquet(_parquet_fp(datetime_str, "real_top_1k"))
    if city:
        df = df[df["city"] == city]
    if district:
        df = df[df["district"] == district]
    if user_id:
        df = df[df["user_name"] == user_id]
    df = df.sort_values("rank")
    total = len(df)
    page = df.iloc[(page_index - 1) * page_row_size : page_index * page_row_size]
    items = [
        {
            "username": r.user_name,
            "city": r.city,
            "district": r.district,
            "score": int(round(r.probability * 100)),
        }
        for r in page.itertuples()
    ]
    return {"list": items, "pageIndex": page_index, "total": total}


def get_user_network_quality(datetime_str: str, user_id: str) -> dict:
    """单个用户: 当前日指标(名单原值) + 后两天预测值(时序模型)。"""
    real = pd.read_parquet(_parquet_fp(datetime_str, "real_top_1k"))
    real = real[real["user_name"] == user_id]
    if real.empty:
        raise FileNotFoundError(f"用户 {user_id} 不在预测名单中")
    row = real.iloc[0]

    ts = pd.read_parquet(_parquet_fp(datetime_str, "ts_predict"))
    ts = ts[ts["user_name"] == user_id]
    ts_row = None if ts.empty else ts.iloc[0]

    features = []
    for f in _feature_names():
        # 当前值: 名单里是改名后的列; 恒定特征列用训练常量
        if f in CONSTANT_FEATURES:
            current = CONSTANT_FEATURES[f]
        else:
            current = row.get(FEATURE_ALIAS.get(f, f))
        features.append(
            {
                "name": metric_display_name(f),
                "current": metric_display_value(current),
                "predD1": metric_display_value(
                    None if ts_row is None else ts_row[f"pred_d1_{f}"]
                ),
                "predD2": metric_display_value(
                    None if ts_row is None else ts_row[f"pred_d2_{f}"]
                ),
            }
        )

    def _clean(v):
        """pandas 的 NaN(None 语义) 统一转 Python None"""
        return None if v is None or pd.isna(v) else v

    return {
        "username": user_id,
        "city": row["city"],
        "district": _clean(row.get("district")),
        "manufacturer": _clean(row.get("manufacturer")),
        "model": _clean(row.get("model")),
        "wlanRadioType": _clean(row.get("wlan_radio_type")),
        "ssidEnable": _clean(row.get("ssid_enable")),
        "features": features,
    }
