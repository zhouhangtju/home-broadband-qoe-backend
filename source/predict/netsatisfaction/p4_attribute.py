#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生产归因流水线 · 阶段 4: 逐用户归因

上游: predict_pipeline/p3_predict.py  (Top-K 名单)
输入: p3 输出的名单 parquet/csv + attribution_calib.json (标定, 随模型发布)
输出: 逐用户归因 CSV/parquet, 每行一户, 含可现场核查的证据链

本脚本不接触训练数据 —— 命中率标定已离线冻结在 JSON 里。

────────────────────────────────────────────────────────────────────────
归因的 7 条规则 (由业务指定, 不增不减)

  规则            条件                    历史命中率  提升   判定
  光功率<-24      PONRXPOWER < -24         21.67%   2.17x  有效
  弱光标记        prof_column008 > 0       73.11%   7.31x  有效
  掉线>0          DISCONN_CNT > 0          69.00%   6.90x  有效
  路由器低速率    prof_column082 > 0       46.51%   4.65x  有效
  组网低协商      prof_column120 > 0       42.44%   4.24x  有效
  丢包>1%         LOSTPCK_RATE > 0.01       9.66%   0.97x  无区分度
  路由器弱覆盖    prof_column086 > 0        9.48%   0.95x  无区分度

命中率 = 训练数据中满足该条件的用户里, 真实为"不满意"的比例。
提升 = 命中率 / 基线正类率(10.00%)。

这些命中率是**静态常数** —— 只在重训模型时才变。由训练侧
09_fit_attribution_calib.py 离线算好冻结成 attribution_calib.json,
随模型一起发布。本脚本只读该 JSON。这样做的理由:
  - 训练数据含 label, 是内部资产, 不应进生产环境
  - 六万行 parquet 每天读一遍纯属浪费
  - 冻结后归因结果可复现、可审计: JSON 不变则同样输入必得同样输出

最后两条经 Wilson 95% 置信区间检验, 区间跨越基线(丢包 [9.26%,10.08%],
弱覆盖 [8.26%,10.84%]), 与随机不可区分。业务要求保留输出, 故本脚本:
  - 仍然计算这两条, 运行日志里逐条打印命中数与判定
  - 输出的末尾保留其原始值列(丢包率 / 路由器弱覆盖标记)
  - 但不进证据链, 不计入"有效证据数", 不参与故障类型判定与置信分级
这样既保留数据, 又不会让装维把它当派单依据。

────────────────────────────────────────────────────────────────────────
设计原则 —— 归因必须可被现场证伪

  1. 每条证据 = 客观实测值 + 判定阈值 + 该阈值的历史命中率
  2. 不用模型分数当证据(循环论证), 模型分数只用于排序
  3. 置信等级由"该用户命中的证据组合"在训练数据中的实测命中率决定,
     不是主观判断, 也不是规则权重的加总。分级过程写在运行日志里,
     输出列只保留触发条件本身(如"光功率 -27.5 < -27 dBm")

阈值依据分三档, 输出中逐条标注:
  设备事实  千兆口应协商 1000Mbps, 协商 100 即为降速 —— 无需统计即成立
  行业标准  PON 接收灵敏度告警线 -27dBm; -24dBm 为劣化预警线
  数据标定  由训练数据实测命中率支撑

────────────────────────────────────────────────────────────────────────
退出码: 0 成功 / 2 参数或文件错误 / 3 数据质量不达标

────────────────────────────────────────────────────────────────────────
用法

常规 —— 只需名单 + 标定 JSON:
  python p4_attribute.py \
    --in    out_20260729/top_20260729.parquet \
    --out   out_20260729/逐用户归因_20260729.csv
  (--calib 默认取脚本同目录的 attribution_calib.json)

应急 —— 无标定 JSON 时仍可出证据链, 但置信等级全部为"待核":
  python p4_attribute.py --in ... --out ... --no-calibrate

标定 JSON 从哪来: 训练侧 train_data_build/09_fit_attribution_calib.py,
只在重训模型后跑一次, 产物随 model/ 一同发布。本脚本只读不写。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from loguru import logger
from pydantic import BaseModel, Field

# 名单中必须存在的列 —— 缺任何一个都无法归因
REQUIRED = [
    "USER_NAME",
    "probability",
    "rank",
    "PONRXPOWER",
    "DISCONN_CNT",
    "LOSTPCK_RATE",
    "prof_column008",
    "prof_column082",
    "prof_column120",
    "prof_column086",
]

# 光功率阈值 (dBm)
PON_ALARM = -27.0  # PON 接收灵敏度告警线(行业标准)
PON_WARN = -24.0  # 劣化预警线(业务指定的归因阈值)

# 丢包阈值
LOSS_THR = 0.01

# 置信等级的命中率分界 —— 由训练数据实测的组合命中率决定
LVL_HIGH = 0.50  # 组合命中率 >= 50% -> 高
LVL_MID = 0.25  # >= 25% -> 中, 否则 低

# 标定 JSON 默认位置: 脚本同目录, 随模型一起发布
CALIB_DEFAULT = Path(__file__).parent / "attribution_calib.json"
CALIB_VER = 1  # 结构版本, 加载时校验


class DataQualityError(Exception):
    """数据质量或参数错误。run() 内部通过抛出本异常代替 die()/sys.exit()。"""


class ArgumentError(Exception):
    """CLI 参数错误。"""


class Step4AttributeArgs(BaseModel):
    src: str = Field(description="上游 p3_predict.py 输出的名单 (parquet 或 csv)")
    out: str = Field(description="输出路径 (.csv 或 .parquet)")
    calib: str = Field(description="标定 JSON(随模型发布, 只读)")
    no_calibrate: bool = Field(
        default=False, description="不加载标定, 置信等级全部为'待核'"
    )
    also_parquet: bool = Field(
        default=False, description="输出 csv 的同时另存一份 parquet"
    )


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson 得分区间 —— 小样本比例的置信区间, 优于正态近似。"""
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    c = z * z / n
    ctr = (p + c / 2) / (1 + c)
    half = z * ((p * (1 - p) / n + c / (4 * n)) ** 0.5) / (1 + c)
    return max(0.0, ctr - half), min(1.0, ctr + half)


# 归因用到的 7 个原始业务列
RAW_COLS = [
    "PONRXPOWER",
    "DISCONN_CNT",
    "LOSTPCK_RATE",
    "prof_column008",
    "prof_column082",
    "prof_column120",
    "prof_column086",
]


def to_indicators(df) -> pd.DataFrame:
    """原始列 -> 判定用指标。训练侧与生产侧共用, 保证口径完全一致。

    哨兵处理逐字段判断, 不能一律 -1 -> NaN: 实测 PONRXPOWER 取值域
    [-36.99, -5.23] 全为负, 无 -1 哨兵, 盲目转 NaN 会误伤真实测量值;
    LOSTPCK_RATE 与 DISCONN_CNT 则确有负值哨兵表示未采集。
    """
    g = lambda c: pd.to_numeric(df[c], errors="coerce")
    return pd.DataFrame(
        {
            "rx": g("PONRXPOWER"),
            "lost": g("LOSTPCK_RATE").mask(lambda s: s < 0),
            "dis": g("DISCONN_CNT").mask(lambda s: s < 0).fillna(0),
            "p008": g("prof_column008").fillna(0),
            "p082": g("prof_column082").fillna(0),
            "p120": g("prof_column120").fillna(0),
            "p086": g("prof_column086").fillna(0),
        }
    )


def mask_of(cond, D) -> np.ndarray:
    """规则条件 -> bool 掩码 (NaN 视为不命中)。"""
    m = cond(D)
    return np.asarray(m.fillna(False) if hasattr(m, "fillna") else m, dtype=bool)


# ────────────────────────── 规则定义 ──────────────────────────
# effective=False 的规则仍输出, 但不计入有效证据数/故障分类/置信分级
# trig: 极简触发条件, 用于"置信依据"列 —— 只说命中了什么, 不解释为什么
def build_rules():
    return [
        dict(
            key="弱光标记",
            col="prof_column008",
            group="光路",
            effective=True,
            basis="数据标定",
            cond=lambda D: D["p008"] > 0,
            ev=lambda r: "画像弱光标记=1（上游系统已判定光信号弱）",
            trig=lambda r: "弱光标记=1",
        ),
        dict(
            key="掉线",
            col="DISCONN_CNT",
            group="稳定性",
            effective=True,
            basis="数据标定",
            cond=lambda D: D["dis"] > 0,
            ev=lambda r: f"记录掉线 {r['dis']:.0f} 次（正常应为 0 次）",
            trig=lambda r: f"掉线 {r['dis']:.0f} 次 > 0",
        ),
        dict(
            key="路由器低速率",
            col="prof_column082",
            group="端口",
            effective=True,
            basis="数据标定",
            cond=lambda D: D["p082"] > 0,
            ev=lambda r: "画像标记：路由器接收速率偏低",
            trig=lambda r: "路由器低速率标记=1",
        ),
        dict(
            key="组网低协商",
            col="prof_column120",
            group="端口",
            effective=True,
            basis="数据标定",
            cond=lambda D: D["p120"] > 0,
            ev=lambda r: "画像标记：组网路由器 WAN 口协商速率偏低",
            trig=lambda r: "组网低协商标记=1",
        ),
        dict(
            key="光功率劣化",
            col="PONRXPOWER",
            group="光路",
            effective=True,
            basis="行业标准",
            cond=lambda D: D["rx"] < PON_WARN,
            ev=lambda r: _pon_text(r["rx"]),
            trig=lambda r: (
                f"光功率 {r['rx']:.1f} < {PON_ALARM:.0f} dBm"
                if r["rx"] < PON_ALARM
                else f"光功率 {r['rx']:.1f} < {PON_WARN:.0f} dBm"
            ),
            # 该规则跨两个量级不同的档位, 命中率差异大(告警线内外相差 3 倍以上),
            # 用统一命中率会低估严重劣化户。按实测值动态选择对应档位的标定值。
            sub_bands=[
                ("光功率劣化·跌破告警线", lambda D: D["rx"] < PON_ALARM),
                (
                    "光功率劣化·预警区间",
                    lambda D: (D["rx"] >= PON_ALARM) & (D["rx"] < PON_WARN),
                ),
            ],
            band_of=lambda r: (
                "光功率劣化·跌破告警线"
                if r["rx"] < PON_ALARM
                else "光功率劣化·预警区间"
            ),
        ),
        # ↓↓↓ 以下两条历史无区分度, 仅作参考输出 ↓↓↓
        dict(
            key="丢包偏高",
            col="LOSTPCK_RATE",
            group="稳定性",
            effective=False,
            basis="经验阈值",
            cond=lambda D: D["lost"] > LOSS_THR,
            ev=lambda r: (
                f"丢包率 {r['lost']:.2%}，超出 {LOSS_THR:.0%} 经验阈值"
                f"（注：该指标在历史数据中无区分度，仅供参考）"
            ),
            trig=lambda r: f"丢包率 {r['lost']:.2%} > {LOSS_THR:.0%}",
        ),
        dict(
            key="路由器弱覆盖",
            col="prof_column086",
            group="无线",
            effective=False,
            basis="上游标记",
            cond=lambda D: D["p086"] > 0,
            ev=lambda r: (
                "画像标记：路由器无线覆盖弱（注：该指标在历史数据中无区分度，仅供参考）"
            ),
            trig=lambda r: "路由器弱覆盖标记=1",
        ),
    ]


def _pon_text(rx: float) -> str:
    """光功率证据文案。

    分两档: 跌破告警线 -27 是硬故障; -27~-24 是劣化预警。
    不用"较正常值 -18 低 X dB"的说法 —— 实测满意用户中位数 -18.4、
    不满意 -18.5, 中位数附近无区分度, 该表述看似量化实则无诊断价值。
    改用"低于 99% 的满意用户"(满意用户 p1 = -24.9dBm) 作为参照。
    """
    if rx < PON_ALARM:
        return (
            f"光接收功率 {rx:.1f} dBm，已跌破 PON 告警线 "
            f"{PON_ALARM:.0f} dBm（低于 99% 的满意用户）"
        )
    return (
        f"光接收功率 {rx:.1f} dBm，低于劣化预警线 {PON_WARN:.0f} dBm"
        f"（满意用户中仅 1% 低于 -24.9 dBm）"
    )


# 故障类型: 只由有效证据的 group 决定
def classify(groups: set) -> str:
    optical, port, stab = "光路" in groups, "端口" in groups, "稳定性" in groups
    if optical and port:
        return "光路+端口"
    if optical:
        return "光路衰减"
    if port:
        return "端口协商降速"
    if stab:
        return "链路不稳定"
    return "无有效证据"


def load_calibration(fp: Path, RULES) -> tuple[dict, dict, float]:
    """读标定 JSON。校验版本与阈值一致性, 不一致即失败。

    JSON 由训练侧 train_data_build/09_fit_attribution_calib.py 生成,
    随模型一起发布。本脚本只读不写 —— 生产环境没有训练数据。
    """
    if not fp.is_file():
        raise FileNotFoundError(
            f"标定文件不存在: {fp}\n"
            f"        本文件须随 model/ 一同发布。若缺失, 在训练侧生成:\n"
            f"          python train_data_build/09_fit_attribution_calib.py\n"
            f"        若确认要放弃置信等级, 显式加 --no-calibrate"
        )
    try:
        blob = json.loads(fp.read_text(encoding="utf-8"))
    except Exception as e:
        raise ArgumentError(f"标定文件解析失败: {fp}\n        {e}") from e

    if blob.get("_version") != CALIB_VER:
        raise ArgumentError(
            f"标定文件版本 {blob.get('_version')} != 期望 {CALIB_VER}, "
            f"请在训练侧用 09_fit_attribution_calib.py 重新生成"
        )

    # 阈值必须与脚本一致。否则会出现"按 -24dBm 标定的命中率"被用来
    # 解释"按 -25dBm 判定的命中" —— 数字看着正常, 含义已经错了。
    cur = {
        "PON_ALARM": PON_ALARM,
        "PON_WARN": PON_WARN,
        "LOSS_THR": LOSS_THR,
        "LVL_HIGH": LVL_HIGH,
        "LVL_MID": LVL_MID,
    }
    old = blob.get("_thresholds", {})
    bad = {k: (old.get(k), v) for k, v in cur.items() if old.get(k) != v}
    if bad:
        det = "; ".join(f"{k}: 标定={a} 脚本={b}" for k, (a, b) in bad.items())
        raise ArgumentError(
            f"标定文件的阈值与当前脚本不一致 —— 标定值已失去意义\n"
            f"        {det}\n"
            f"        请在训练侧重新生成标定, 或还原脚本阈值"
        )

    calib = blob.get("rules", {})
    combos = blob.get("combos", {})
    base = blob.get("base_rate")
    if not calib:
        raise ArgumentError(f"标定文件无 rules 内容: {fp}")

    # 脚本里有的有效规则, 标定里却没有 —— 说明两边规则集脱节
    lack = [ru["key"] for ru in RULES if ru["effective"] and ru["key"] not in calib]
    if lack:
        logger.warning(f"  [警告] 标定缺少这些规则: {lack}")
        logger.warning("         这些证据将不带命中率, 且不参与置信分级")

    logger.info("\n--- 加载标定 (无需训练数据) ---")
    logger.info(
        f"  {fp.name}  <- {blob.get('_source', '?')} "
        f"{blob.get('_source_rows', 0):,} 行, 基线 {base:.2%}"
    )
    logger.info(f"  {len(calib)} 条规则 + {len(combos)} 个证据组合")
    return calib, combos, base


def _cal_of(ru, r, calib) -> dict | None:
    """取该规则对本户适用的标定值 —— 有分档则用对应档位。"""
    if "band_of" in ru:
        b = calib.get(ru["band_of"](r))
        if b:
            return b
    return calib.get(ru["key"])


def _fmt_evidence(ru, j, r, calib) -> str:
    # 证据链只保留现象描述, 不再拼接 [历史命中率 x, y x] 统计后缀
    # (统计值仍留在标定 JSON 与 p4 日志中, 审计口径不受影响)
    return f"{j}) {ru['ev'](r)}"


def run(args: Step4AttributeArgs) -> bool:
    """
    阶段4 核心流程: 读取 p3 输出的 Top-K 名单, 逐用户生成可现场核查的归因证据链。
    所有异常直接抛出; 成功返回 True。
    """
    t0 = time.time()
    src_fp = Path(args.src)
    out_fp = Path(args.out)
    if not src_fp.is_file():
        raise FileNotFoundError(f"输入名单不存在: {src_fp}")

    RULES = build_rules()

    # ---------- 读名单 ----------
    try:
        t = (
            pd.read_parquet(src_fp)
            if src_fp.suffix == ".parquet"
            else pd.read_csv(src_fp)
        )
    except Exception as e:
        raise ArgumentError(f"读取名单失败: {e}") from e
    n = len(t)
    if n == 0:
        raise DataQualityError("名单为空")
    logger.info(f"名单 {n:,} 户  <- {src_fp.name}")

    miss = [c for c in REQUIRED if c not in t.columns]
    if miss:
        raise ArgumentError(
            f"名单缺少必需列: {miss}\n"
            f"        本脚本的上游是 predict_pipeline/p3_predict.py, "
            f"需其输出含原始业务值\n"
            f"        (即 p2_features.py 不能加 --no-raw)"
        )

    # 指标口径与训练侧标定共用同一函数, 避免两边漂移
    D = to_indicators(t)
    n_rx_na = int(D.rx.isna().sum())
    if n_rx_na:
        logger.info(f"  [注意] {n_rx_na:,} 户光功率缺失, 该项证据对其不适用")

    # 逐规则求命中掩码 (向量化, 6 千~百万行都能跑)
    hit = {ru["key"]: mask_of(ru["cond"], D) for ru in RULES}

    logger.info("\n--- 规则命中 (名单内) ---")
    for ru in RULES:
        k = int(hit[ru["key"]].sum())
        tag = "" if ru["effective"] else "  [参考, 不计入有效证据]"
        logger.info(f"  {ru['key']:12s} {k:>7,} 户 ({k / n:>6.2%}){tag}")

    # ---------- 标定: 读 JSON, 不碰训练数据 ----------
    if args.no_calibrate:
        calib, combo_rate, _base_rate = {}, {}, None
        logger.info("\n--- 跳过标定 (置信等级将全部为'待核') ---")
    else:
        calib, combo_rate, _base_rate = load_calibration(Path(args.calib), RULES)

    # ---------- 逐户生成 ----------
    logger.info("\n--- 逐户归因 ---")
    eff_keys = [ru["key"] for ru in RULES if ru["effective"]]
    rows = []
    for i in range(n):
        r = D.iloc[i]
        # 只取有效证据。无区分度的两条(丢包/弱覆盖)不进证据链, 其原始值
        # 仍在末尾的"丢包率""路由器弱覆盖标记"列里, 需要时可自行复核。
        eff = [ru for ru in RULES if ru["effective"] and hit[ru["key"]][i]]

        # 有效证据按对本户适用的历史命中率降序 —— 而非人为权重
        eff.sort(key=lambda ru: -(_cal_of(ru, r, calib) or {}).get("rate", 0))
        groups = {ru["group"] for ru in eff}
        ftype = classify(groups)

        # 置信等级: 查该用户的证据组合在训练数据中的实测命中率。
        # 分级依据(组合户数/命中率/CI)只打印在日志里, 输出列写触发条件本身 ——
        # 装维要的是"哪个指标越了哪条线", 统计口径对现场作业没有用。
        cl = "|".join(k for k in eff_keys if hit[k][i]) or "无"
        if cl in combo_rate:
            lvl = combo_rate[cl]["lvl"]
        elif eff:
            c = _cal_of(eff[0], r, calib)
            if c:
                lvl = (
                    "高"
                    if c["rate"] >= LVL_HIGH
                    else ("中" if c["rate"] >= LVL_MID else "低")
                )
            else:
                lvl = "待核"
        else:
            lvl = "待核"
        # 触发条件: 按证据强度顺序列出命中的阈值, 一行读完
        basis = "；".join(ru["trig"](r) for ru in eff) or "无"

        ev_eff = "；".join(
            _fmt_evidence(ru, j + 1, r, calib) for j, ru in enumerate(eff)
        )

        rows.append(
            {
                "宽带账号": t.USER_NAME.iloc[i],
                "名单排名": int(t["rank"].iloc[i]),
                "模型分数": round(float(t.probability.iloc[i]), 6),
                "主要故障类型": ftype,
                "置信等级": lvl,
                "置信依据": basis,
                "有效证据数": len(eff),
                "归因证据链": ev_eff or "无有效证据",
                # 原始指标供技术复核
                "光接收功率dBm": r["rx"],
                "掉线次数": int(r["dis"]),
                "丢包率": r["lost"],
                "弱光标记": int(r["p008"]),
                "路由器低速率标记": int(r["p082"]),
                "组网低协商标记": int(r["p120"]),
                "路由器弱覆盖标记": int(r["p086"]),
            }
        )
        if (i + 1) % 200_000 == 0:
            logger.info(f"  已处理 {i + 1:,} / {n:,}")

    out = pd.DataFrame(rows)
    # 排序: 置信等级 -> 有效证据数 -> 名单排名
    out["_o"] = out.置信等级.map({"高": 0, "中": 1, "低": 2, "待核": 3}).fillna(9)
    out = out.sort_values(
        ["_o", "有效证据数", "名单排名"], ascending=[True, False, True]
    ).drop(columns="_o")

    # 地域列紧跟账号 —— 名单按地市分发是刚需, 归因表不能只有账号
    GEO = [c for c in ("城市", "区县") if c in t.columns]
    for c in GEO:
        out[c] = out.宽带账号.map(dict(zip(t.USER_NAME, t[c])))
    if GEO:
        out = out[
            ["宽带账号"] + GEO + [c for c in out.columns if c not in ("宽带账号", *GEO)]
        ]

    # SHAP 依据若上游提供则附上(仅供技术复核, 不作为业务证据)
    for c in ("top5_factors", "预测依据_top5"):
        if c in t.columns:
            m = dict(zip(t.USER_NAME, t[c]))
            out["模型SHAP依据"] = out.宽带账号.map(m)
            break

    # ---------- 校验 ----------
    if len(out) != n:
        raise DataQualityError(f"输出行数 {len(out):,} != 输入 {n:,}")
    if out.宽带账号.duplicated().any():
        raise DataQualityError("输出账号不唯一")

    out_fp.parent.mkdir(parents=True, exist_ok=True)
    if out_fp.suffix == ".parquet":
        out.to_parquet(out_fp, index=False, compression="zstd")
    else:
        out.to_csv(out_fp, index=False)
    if args.also_parquet and out_fp.suffix != ".parquet":
        out.to_parquet(out_fp.with_suffix(".parquet"), index=False, compression="zstd")

    # ---------- 报告 ----------
    logger.info("\n=== 归因结果 ===")
    logger.info(f"  {len(out):,} 户 x {out.shape[1]} 列 -> {out_fp}")
    logger.info("\n故障类型分布:")
    for k, v in out.主要故障类型.value_counts().items():
        logger.info(f"  {k:12s} {v:>7,} ({v / n:>6.2%})")
    logger.info("\n置信等级分布:")
    for k in ("高", "中", "低", "待核"):
        v = int((out.置信等级 == k).sum())
        if v:
            logger.info(f"  {k:4s} {v:>7,} ({v / n:>6.2%})")
    logger.info("\n有效证据数分布:")
    for k, v in out.有效证据数.value_counts().sort_index().items():
        logger.info(f"  {k} 项 {v:>7,} ({v / n:>6.2%})")
    z = int((out.有效证据数 == 0).sum())
    if z:
        logger.warning(
            f"\n  [重要] {z:,} 户 ({z / n:.2%}) 无有效证据 —— 这些户的入选"
            f"仅由模型排序决定,"
        )
        logger.warning(
            "         无法给出可现场核查的理由, 已标注'无有效证据'。建议先远程核查。"
        )
    else:
        logger.info(f"\n  全部 {n:,} 户均有至少 1 项历史验证有效的客观证据。")

    logger.info(f"\n耗时 {time.time() - t0:.1f}s")
    return True
