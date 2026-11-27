#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生产预测流水线 · 阶段 2: 特征工程 -> 可直接预测的 parquet

输入: 阶段1 输出的宽表 parquet + 训练期保存的 feature_pipeline.json
输出: 一个 parquet, 含 USER_NAME + 模型所需的全部特征(顺序与训练一致)
      同时保留 33 个原始特征值(前缀 raw__), 供阶段3 输出预测依据时展示

核心原则: 所有变换参数都来自训练期的 feature_pipeline.json, 绝不在预测数据上
          重新计算任何统计量。若重新计算, 训练与预测的特征分布不一致, 模型即失效。

变换链 (与训练脚本 03_feature_engineering.py 完全一致):
  类别特征
    MODEL / MANUFACTURER  目标编码 —— 查训练期映射表, 未见过的类别回退 prior
    其余                   标签编码 —— 查训练期 cat_mapping, 未见过的编为 -1
    SSIDENABLE 先把 TRUE/FALSE 归一为 1/0 (源数据取值混乱)
  数值特征
    哨兵值 -1 -> NaN (-1 表示"未采集", 不是真实测量值, 参与运算会污染分布)
    -> p1/p99 裁剪(训练期边界) -> log1p(指定列) -> 中位数填充(训练期值)
    -> 标准化(训练期均值/标准差)
  画像标志位  已是 0/1, 缺失填 0
  缺失指示列  由原始列是否缺失(含哨兵)生成
"""


import json
import time
from pathlib import Path

import numpy as np
import pandas as pd
from loguru import logger
from pydantic import BaseModel, Field


RAW_PREFIX = "raw__"


class DataQualityError(Exception):
    """数据质量或参数错误。run() 内部通过抛出本异常代替 die()/sys.exit()。"""


class ArgumentError(Exception):
    """CLI 参数错误。"""


class Step2FeatureArgs(BaseModel):
    src: str = Field(description="阶段1 输出的宽表 parquet")
    pipeline: str = Field(description="训练期的 feature_pipeline.json(必须与模型配套)")
    out: str = Field(description="输出 parquet 路径")
    no_raw: bool = Field(
        default=False, description="不保留原始特征值(阶段3 将无法输出预测依据的业务值)"
    )


def run(args: Step2FeatureArgs) -> bool:
    """
    阶段2 核心流程: 读取阶段1 宽表, 应用训练期特征工程参数, 产出可直接预测的 parquet。
    所有异常直接抛出; 成功返回 True。
    """
    src_fp = Path(args.src)
    pipe_fp = Path(args.pipeline)
    out_fp = Path(args.out)

    for fp, name in ((src_fp, "输入 parquet"), (pipe_fp, "feature_pipeline.json")):
        if not fp.is_file():
            raise FileNotFoundError(f"{name} 不存在: {fp}")

    try:
        pipe = json.loads(pipe_fp.read_text(encoding="utf-8"))
    except Exception as e:
        raise ArgumentError(f"feature_pipeline.json 解析失败: {e}") from e
    if not isinstance(pipe, dict):
        raise ArgumentError("feature_pipeline.json 格式错误")
    for k in (
        "final_features",
        "categorical_cols",
        "numeric_cols",
        "profile_flag_cols",
        "numeric",
        "scaled",
    ):
        if k not in pipe:
            raise ArgumentError(
                f"{pipe_fp.name} 缺少字段 {k}, 不是有效的 feature_pipeline.json。"
                f"注意勿与 feature.json 混淆 —— 后者是特征来源定义, 不含变换参数。"
            )

    FEATS = pipe["final_features"]
    CAT, NUM, PROF = (
        pipe["categorical_cols"],
        pipe["numeric_cols"],
        pipe["profile_flag_cols"],
    )
    ISNA = pipe.get("isna_cols", [])
    TE = pipe.get("target_encoding", {})
    UNSEEN = pipe.get("unseen_value", -1)

    df = pd.read_parquet(src_fp)
    n = len(df)
    t_start = time.time()

    logger.info("=" * 68)
    logger.info("阶段2  特征工程")
    logger.info("=" * 68)
    logger.info(f"  输入   {src_fp}   {n:,} 行 x {df.shape[1]} 列")
    logger.info(f"  参数   {pipe_fp}")
    logger.info(f"  输出   {out_fp}")
    logger.info(
        f"\n模型需要 {len(FEATS)} 个特征 = 类别 {len(CAT)} + 数值 {len(NUM)} + "
        f"画像 {len(PROF)} + 缺失指示 {len(ISNA)}"
    )
    logger.info(f"标准化: {pipe['scaled']}   目标编码: {list(TE.keys()) or '无'}")
    if n == 0:
        raise DataQualityError("输入为空")

    # 输入完整性: 变换所需的原始列必须齐备
    need = set(CAT) | set(NUM) | set(PROF) | {c[:-5] for c in ISNA} | {"USER_NAME"}
    missing = sorted(need - set(df.columns))
    if missing:
        raise DataQualityError(f"输入缺少变换所需的列: {missing}")
    logger.info(f"[校验] 变换所需 {len(need)} 列齐备")

    out = pd.DataFrame({"USER_NAME": df["USER_NAME"].astype(str)})
    stat = {"te_unseen": {}, "le_unseen": {}, "sentinel": {}, "nan_filled": {}}

    # ---------- 类别特征 ----------
    logger.info("\n--- 类别特征 ---")
    for c in CAT:
        s = df[c].astype("string")
        if c == "SSIDENABLE":
            s = s.str.upper().replace({"TRUE": "1", "FALSE": "0"})
        s = s.fillna("__NA__")
        if c in TE:
            tbl, prior = TE[c]["table"], TE[c]["prior"]
            mapped = s.map(tbl)
            k = int(mapped.isna().sum())
            stat["te_unseen"][c] = k
            out[c] = mapped.fillna(prior).astype("float32")
            logger.info(
                f"  {c:26s} 目标编码  未见过类别 {k:>8,} ({k / n:>6.2%}) -> "
                f"回退 prior={prior:.4f}"
            )
        else:
            m = pipe["cat_mapping"][c]
            mapped = s.map(m)
            k = int(mapped.isna().sum())
            stat["le_unseen"][c] = k
            out[c] = mapped.fillna(UNSEEN).astype("float32")
            logger.info(
                f"  {c:26s} 标签编码  未见过类别 {k:>8,} ({k / n:>6.2%}) -> {UNSEEN}"
            )

    # ---------- 数值特征 ----------
    logger.info("\n--- 数值特征 (全部使用训练期参数) ---")
    for c in NUM:
        p = pipe["numeric"][c]
        v = pd.to_numeric(df[c], errors="coerce")
        k_sent = int((v == -1.0).sum())
        v = v.mask(v == -1.0, np.nan)  # 哨兵值 -1 = 未采集
        stat["sentinel"][c] = k_sent
        if p.get("clip_lo") is not None and p.get("clip_hi") is not None:
            v = v.clip(p["clip_lo"], p["clip_hi"])
        if p.get("log1p"):
            v = np.log1p(v + p.get("log1p_shift", 0.0))
        k_nan = int(v.isna().sum())
        stat["nan_filled"][c] = k_nan
        v = v.fillna(p["fill_median"])
        if pipe["scaled"]:
            sd = p.get("scale_std", 1.0) or 1.0
            v = (v - p.get("scale_mean", 0.0)) / sd
        out[c] = v.astype("float32")
        tag = " log1p" if p.get("log1p") else ""
        logger.info(
            f"  {c:26s} 哨兵 {k_sent:>7,}  填充 {k_nan:>7,} ({k_nan / n:>6.1%}){tag}"
        )

    # ---------- 画像 / 缺失指示 ----------
    for c in PROF:
        out[c] = pd.to_numeric(df[c], errors="coerce").fillna(0).astype("float32")
    logger.info(f"\n--- 画像标志位 {len(PROF)} 个, 缺失指示列 {len(ISNA)} 个 ---")
    for c in ISNA:
        base = c[:-5]
        v = pd.to_numeric(df[base], errors="coerce")
        out[c] = v.mask(v == -1.0, np.nan).isna().astype("float32")
        logger.info(
            f"  {c:26s} 标记为缺失 {int(out[c].sum()):>9,} ({out[c].mean():>6.1%})"
        )

    # ---------- 组装 + 校验 ----------
    miss_feat = [f for f in FEATS if f not in out.columns]
    if miss_feat:
        raise DataQualityError(f"变换后仍缺少特征: {miss_feat}")
    res = out[["USER_NAME"] + FEATS].copy()

    bad_nan = [c for c in FEATS if res[c].isna().any()]
    if bad_nan:
        raise DataQualityError(f"变换后存在 NaN: {bad_nan}")
    arr = res[FEATS].to_numpy("float32")
    if not np.isfinite(arr).all():
        cols = [
            FEATS[i]
            for i in range(len(FEATS))
            if not np.isfinite(res[FEATS[i]].to_numpy()).all()
        ]
        raise DataQualityError(f"变换后存在 inf: {cols}")
    if res["USER_NAME"].duplicated().any():
        raise DataQualityError("账号不唯一")

    # 保留原始值供阶段3 展示预测依据(运维需要看得懂的业务值, 而非标准化后的数)
    if not args.no_raw:
        raw_cols = CAT + NUM + PROF
        for c in raw_cols:
            res[RAW_PREFIX + c] = df[c].to_numpy()
        logger.info(
            f"\n保留 {len(raw_cols)} 个原始特征值(前缀 {RAW_PREFIX}), "
            f"供阶段3 输出预测依据"
        )

    # 地域列(城市/区县)不是模型特征, 但名单要按地市分发, 原样透传给阶段3。
    # 走 raw__ 前缀与特征原始值同一机制, p3 会自动剥前缀还原列名。
    GEO = [c for c in ("城市", "区县") if c in df.columns]
    for c in GEO:
        res[RAW_PREFIX + c] = df[c].to_numpy()
    if GEO:
        logger.info(f"透传地域列: {GEO}")
    else:
        logger.info(
            f"[提示] 输入无 城市/区县 列(p1 用了 no_geo 或老宽表), "
            f"输出名单将不带地域信息"
        )

    out_fp.parent.mkdir(parents=True, exist_ok=True)
    res.to_parquet(out_fp, index=False, compression="zstd")

    logger.info(f"\n--- 校验 ---")
    logger.info(f"  {len(res):,} 行, 账号唯一, 无 NaN/inf")
    logger.info(f"  模型特征 {len(FEATS)} 个, 顺序与 final_features 一致")
    tot_unseen = sum(stat["te_unseen"].values()) + sum(stat["le_unseen"].values())
    if tot_unseen > n * 0.2:
        logger.warning(
            f"  [警告] 未见过的类别值合计 {tot_unseen:,}, 占比偏高, "
            f"预测数据分布可能已偏离训练期"
        )
    logger.info(
        f"\n阶段2 完成  {out_fp}  "
        f"{out_fp.stat().st_size / 1e6:,.1f} MB  总耗时 {time.time() - t_start:.1f}s"
    )
    return True
