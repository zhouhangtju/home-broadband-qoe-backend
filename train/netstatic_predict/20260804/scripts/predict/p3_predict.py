#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生产预测流水线 · 阶段 3: 打分 + Top 0.1% 名单

输入: 阶段2 输出的特征 parquet + 模型路径
输出: 一个 parquet(默认只含 Top 0.1% 名单), 每行包含
        USER_NAME / probability / rank / percentile
        33 个特征的**原始业务值**(运维可直接判读)
        top5_factors  该用户被选中的 5 个主要因素及其贡献度

为什么默认 Top 0.1%:
  留出测试集实测(合并口径, 20 个种子, 模型未见过测试集):
     K       名单容量  准确率   名单误报率  提升度
   0.1%          13   92.31%    7.69%     9.23x   <- 默认, 三项均最优
   0.2%          26   90.19%    9.81%     9.02x
   0.5%          64   87.89%   12.11%     8.79x
   1.0%         129   80.23%   19.77%     8.03x

预测依据 (top5_factors) 用 SHAP 值:
  SHAP 满足加法分解 log-odds = bias + Σ(各特征 SHAP)。
  正值表示该特征把此用户推向"不满意", 数值可加可比。
  与"特征重要性"不同 —— 重要性是全局的, SHAP 是逐用户的, 同一特征对不同
  用户可正可负。这里只保留正贡献(推高分数的因素)并取前 5。
  展示的是原始业务值, 例如 PONRXPOWER=-27.46 而非标准化后的 -1.87。

退出码: 0 成功 / 非 0 失败

用法:
  python p3_predict.py \
    --in       /path/features_20260728.parquet \
    --model    /path/model/xgb_model.json \
    --pipeline /path/feature_pipeline.json \
    --out      /path/top0.1pct_20260728.parquet
  # 可选: --topk 0.005  --also-csv  --full-scores /path/all_scores.parquet
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

EXIT_OK, EXIT_ARG, EXIT_DATA = 0, 2, 3
RAW_PREFIX = "raw__"
TOPN_FACTORS = 5
# 留出测试集实测的名单准确率(合并口径, 20 个种子), 用于输出预期效果
BENCH = {0.001: (0.9231, 0.0688, 9.23), 0.002: (0.9019, 0.0550, 9.02),
         0.005: (0.8789, 0.0345, 8.79), 0.01: (0.8023, 0.0267, 8.03)}


def log(msg: str = "") -> None:
    print(msg, flush=True)


def die(code: int, msg: str) -> None:
    print(f"[ERROR] {msg}", file=sys.stderr, flush=True)
    sys.exit(code)


def main() -> int:
    ap = argparse.ArgumentParser(description="阶段3: 打分 + Top-K 名单")
    ap.add_argument("--in", dest="src", required=True, help="阶段2 输出的特征 parquet")
    ap.add_argument("--model", required=True, help="xgb_model.json")
    ap.add_argument("--pipeline", required=True, help="feature_pipeline.json")
    ap.add_argument("--out", required=True, help="输出 parquet(Top-K 名单)")
    ap.add_argument("--topk", type=float, default=0.001, help="名单比例, 默认 0.001")
    ap.add_argument("--full-scores", default=None,
                   help="另存全量分数 parquet(可选, 便于事后换比例)")
    ap.add_argument("--also-csv", action="store_true", help="同时输出 CSV")
    ap.add_argument("--no-factors", action="store_true", help="跳过 SHAP 归因")
    ap.add_argument("--chunk", type=int, default=500_000, help="打分批大小")
    args = ap.parse_args()
    t_start = time.time()

    if not 0 < args.topk <= 1:
        die(EXIT_ARG, f"--topk 必须在 (0,1] 区间, 当前 {args.topk}")

    try:
        import numpy as np
        import pandas as pd
        import xgboost as xgb
        from xgboost import XGBClassifier
    except ImportError as e:
        die(EXIT_ARG, f"缺少依赖: {e}")

    src_fp, mdl_fp, pipe_fp, out_fp = (Path(args.src), Path(args.model),
                                       Path(args.pipeline), Path(args.out))
    for fp, name in ((src_fp, "输入 parquet"), (mdl_fp, "模型"),
                     (pipe_fp, "feature_pipeline.json")):
        if not fp.is_file():
            die(EXIT_ARG, f"{name} 不存在: {fp}")

    try:
        pipe = json.loads(pipe_fp.read_text(encoding="utf-8"))
    except Exception as e:
        die(EXIT_ARG, f"feature_pipeline.json 解析失败: {e}")
    if not isinstance(pipe, dict) or "final_features" not in pipe:
        die(EXIT_ARG, f"{pipe_fp.name} 不是有效的 feature_pipeline.json"
                      f"(缺少 final_features 字段)。注意勿与 feature.json 混淆 —— "
                      f"后者是特征来源定义, 不含变换参数。")
    FEATS = pipe["final_features"]
    if not FEATS:
        die(EXIT_ARG, "final_features 为空")
    model = XGBClassifier()
    try:
        model.load_model(str(mdl_fp))
    except Exception as e:
        die(EXIT_ARG, f"模型加载失败: {e}")

    # 模型与 pipeline 必须配套 —— 特征顺序错位会静默给出错误结果
    mf = model.get_booster().feature_names
    if mf is not None and list(mf) != list(FEATS):
        die(EXIT_ARG, f"模型特征与 pipeline 不一致(资产不配套)\n"
                      f"  模型 {len(mf)} 个: {mf[:5]}...\n"
                      f"  pipe {len(FEATS)} 个: {FEATS[:5]}...")

    df = pd.read_parquet(src_fp)
    N = len(df)
    log("=" * 68)
    log(f"阶段3  打分 + Top {args.topk:.2%} 名单")
    log("=" * 68)
    log(f"  输入   {src_fp}   {N:,} 行")
    log(f"  模型   {mdl_fp}")
    log(f"  输出   {out_fp}")
    if N == 0:
        die(EXIT_DATA, "输入为空")
    miss = [f for f in FEATS if f not in df.columns]
    if miss:
        die(EXIT_DATA, f"输入缺少模型特征: {miss}")
    log(f"[校验] 模型特征名与 pipeline 一致, 输入含全部 {len(FEATS)} 个特征")

    bench = BENCH.get(round(args.topk, 6))
    if bench:
        log(f"\n[预期效果] 留出测试集实测(合并口径, 20 个种子):")
        log(f"  名单准确率 {bench[0]:.2%} ± {bench[1]:.2%}   提升度 {bench[2]:.2f}x")
    else:
        log(f"\n[提示] --topk {args.topk:.3%} 无实测基准, "
            f"已有基准: {', '.join(f'{k:.1%}' for k in BENCH)}")

    # ---------- 分批打分 ----------
    log(f"\n--- 打分 (批大小 {args.chunk:,}) ---")
    X = df[FEATS]
    probs = np.empty(N, dtype="float64")
    for i in range(0, N, args.chunk):
        j = min(i + args.chunk, N)
        probs[i:j] = model.predict_proba(X.iloc[i:j])[:, 1]
        log(f"  {j:>11,} / {N:,}  ({j/N:.1%})")
    if not np.isfinite(probs).all():
        die(EXIT_DATA, "打分结果含 NaN/inf")

    # ---------- 排序 + 取名单 ----------
    order = np.argsort(-probs, kind="stable")
    kn = max(1, int(round(N * args.topk)))
    sel = order[:kn]
    log(f"\n--- Top {args.topk:.2%} = {kn:,} 人 ---")

    res = pd.DataFrame({
        "USER_NAME": df["USER_NAME"].to_numpy()[sel],
        "probability": probs[sel],
        "rank": np.arange(1, kn + 1, dtype="int64"),
    })
    res["percentile"] = res["rank"] / N

    # 原始业务值 —— 标准化后的数运维看不懂, 必须回填原值
    raw_cols = [c for c in df.columns if c.startswith(RAW_PREFIX)]
    if raw_cols:
        for c in raw_cols:
            res[c[len(RAW_PREFIX):]] = df[c].to_numpy()[sel]
        log(f"  已附带 {len(raw_cols)} 个特征的原始业务值")
    else:
        log(f"  [警告] 输入无 {RAW_PREFIX}* 列(阶段2 用了 --no-raw), "
            f"名单将只含模型输入值, 不含可读的原始值")

    # ---------- SHAP 归因 ----------
    if not args.no_factors:
        log(f"\n--- SHAP 归因 (每人 top{TOPN_FACTORS} 推动因素) ---")
        mx = X.iloc[sel]
        try:
            sv = model.get_booster().predict(xgb.DMatrix(mx), pred_contribs=True)
        except Exception as e:
            die(EXIT_DATA, f"SHAP 计算失败: {e}")
        sv = sv[:, :len(FEATS)]          # 末列是 bias
        idx = np.argsort(-sv, axis=1)[:, :TOPN_FACTORS]
        # 展示原始值(若有), 否则退回模型输入值
        disp = {f: (res[f].to_numpy() if f in res.columns
                    else mx[f].to_numpy()) for f in FEATS}
        lines = []
        for i in range(len(mx)):
            parts = []
            for j in idx[i]:
                if sv[i, j] <= 0:        # 只列推高分数的因素
                    continue
                f = FEATS[j]
                parts.append(f"{f}={disp[f][i]}(+{sv[i, j]:.3f})")
            lines.append(" | ".join(parts))
        res["top5_factors"] = lines
        gl = pd.Series(np.abs(sv).mean(axis=0), index=FEATS).sort_values(ascending=False)
        log(f"  名单内平均 |SHAP| 前 8:")
        for f, v in gl.head(8).items():
            log(f"    {f:28s} {v:.4f}")

    # ---------- 输出 ----------
    out_fp.parent.mkdir(parents=True, exist_ok=True)
    res.to_parquet(out_fp, index=False, compression="zstd")
    if args.also_csv:
        csv_fp = out_fp.with_suffix(".csv")
        res.to_csv(csv_fp, index=False)
        log(f"\n  CSV  {csv_fp}  {csv_fp.stat().st_size/1e6:,.1f} MB")
    if args.full_scores:
        fs = Path(args.full_scores)
        fs.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame({
            "USER_NAME": df["USER_NAME"].to_numpy()[order],
            "probability": probs[order],
            "rank": np.arange(1, N + 1, dtype="int64"),
        }).assign(percentile=lambda d: d["rank"] / N).to_parquet(
            fs, index=False, compression="zstd")
        log(f"  全量分数  {fs}  {fs.stat().st_size/1e6:,.1f} MB")

    # ---------- 校验 ----------
    log(f"\n--- 校验 ---")
    if len(res) != kn:
        die(EXIT_DATA, f"名单行数 {len(res):,} != 预期 {kn:,}")
    if res["USER_NAME"].duplicated().any():
        die(EXIT_DATA, "名单账号不唯一")
    if not res["probability"].is_monotonic_decreasing:
        die(EXIT_DATA, "名单未按概率降序")
    log(f"  {len(res):,} 行, 账号唯一, 概率降序, 列数 {res.shape[1]}")
    log(f"  概率区间 [{res.probability.min():.4f}, {res.probability.max():.4f}]")
    log(f"  全量分位 " + "  ".join(
        f"p{q}={np.quantile(probs, q/100):.4f}" for q in (50, 90, 99, 99.9)))
    if bench:
        log(f"\n  预期命中约 {int(kn*bench[0]):,} 人, 误报约 {kn-int(kn*bench[0]):,} 人")

    log(f"\n[使用须知]")
    log(f"  1. probability 仅用于排序。训练时正类占比为人为构造的 10%, 真实总体")
    log(f"     远低于此, 故绝对概率被系统性高估, 不可解读为'该用户不满意的概率'。")
    log(f"     请按 rank 顺序派单, 不要用固定概率门槛。")
    log(f"  2. 名单成分实测约 88% 为'网络质差'类(系统探测指标异常), 主观打低分的")
    log(f"     占比不足 1%。适合网络质量整治派单, 不适合作'低满用户'名单使用。")
    log(f"\n阶段3 完成  {out_fp}  "
        f"{out_fp.stat().st_size/1e6:,.1f} MB  总耗时 {time.time()-t_start:.1f}s")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
