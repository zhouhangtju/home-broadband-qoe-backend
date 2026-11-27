#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
脚本 3: 特征工程 —— 类别编码 + 数值归一化。

输入 train_labeled.parquet (4,195 x 37)  ->  输出 train_features.parquet

处理内容:

一、类别特征 (4 个)  —— 标签编码 (LabelEncoder)
   为什么不用 one-hot: MODEL 有 127 个取值, one-hot 会把 33 维炸到 160 维,
   而样本只有 4,195 行(正样本 585)。XGBoost 是树模型, 标签编码即可。
   - MANUFACTURER  12 类, 混有非数字值 'eeee'(237 行) -> 统一按字符串编码
   - MODEL        127 类, 出现<=5次的稀有类别 20 个(56 行, 1.3%) -> 归入 __RARE__
   - SUBDEVICEWLANRADIOTYPE  3 类, 缺失 85.1% -> 缺失编为独立类 __NA__
   - SSIDENABLE    4 类, 取值混乱 (TRUE/FALSE/1/0) -> 先归一为 1/0 再编码
   编码后未见过的值 = -1 (与 feature.json 的 unseen_value 一致)

二、数值特征 (22 个) —— 哨兵值转 NaN -> 分位裁剪 -> log1p -> 标准化
   1) 哨兵值 -1 转 NaN: 实测 WIFI_DISTRUB/DISCONN_MORE_CNT 恒为 -1,
      WEAKWIFI_RATE/TCP_GT300_RATE/LOSTPCK_RATE 各有 20 行 -1,
      SUBDEVICEMAXTXRATE/RXRATE 各有 7 行 -1。-1 是"未采集", 不是真实测量值,
      当数值参与归一化会污染分布。
   2) 零方差特征剔除: PORT_SPEED(恒为1)、WIFI_DISTRUB(恒为-1)、
      prof_column114(恒为0) 单变量 AUC 无法计算, 携带信息量为 0。
      DISCONN_MORE_CNT(99.98% 同值)、DISCONN_CNT(99.88% 同值) 一并剔除。
   3) 长尾裁剪: SUBDEVICEMAXTXRATE p50=945 但 max=8,746,412 (跨 4 个数量级),
      RUNINGTIME max=50,274,788。按 p1/p99 裁剪抑制离群点。
   4) log1p: 对上述长尾特征做 log1p 压缩量纲。
   5) 标准化: StandardScaler (树模型不需要, 但便于后续换 LR/NN 做对比)。
   6) 缺失填充: 中位数。同时为缺失率>5% 的特征加 _isna 指示列。

三、画像标志位 (7 个) —— 已是 0/1, 只剔除零方差的 prof_column114

产出:
  train_features.parquet   处理后的训练矩阵 (含 USER_NAME/label/label_source)
  feature_pipeline.json    编码表 + 归一化参数 + 剔除清单 (预测时必须复用)

用法:
  uv run python 03_feature_engineering.py
  uv run python 03_feature_engineering.py --no-scale   # 只编码不标准化(纯树模型)
"""
import argparse
import json
import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
SPEC_FP = HERE / "feature.json"
SPILL = "/root/duckdb_spill"

# 需要 log1p 压缩的长尾特征 (实测跨 >=3 个数量级)
LOG1P_COLS = ["SUBDEVICEMAXTXRATE", "SUBDEVICEMAXRXRATE", "RUNINGTIME",
              "SUBDEVICELENGTH", "USOFF_UR_CNT"]
# 用目标编码而非标签编码的类别特征 (高基数, 序号无意义)
TARGET_ENCODE_COLS = ["MODEL", "MANUFACTURER"]
# 哨兵值: -1 表示未采集, 不是真实测量值
SENTINEL = -1.0
# 近零方差判定: 最大类占比超过此比例即剔除
NZV_THRESHOLD = 0.995
# 方差剔除白名单 —— 有明确业务含义的特征, 即使触发率低/方差小也保留(用户业务判断)。
#   prof_column008  弱光 hgu_is_rg              实测正样本触发 3.00% vs 负 0.12% (24.5x)
#   prof_column007  强光 hgu_is_qg
#   prof_column082  路由器低接收速率 router_is_low_rxrate
#   prof_column016  WIFI射频干扰 hgu_wifi_rfg
#   prof_column114  HGU LAN口低接收速率 hgu_lan_low_rxrate
#   PORT_SPEED      端口速率
#   WIFI_DISTRUB    WIFI干扰
#   DISCONN_CNT     掉线次数
#   DISCONN_MORE_CNT 多次掉线
# 注意: 白名单只豁免"近零方差"。真正的零方差(常量列/全缺失)仍会被剔除 ——
#       全为同一个值的列对任何模型都是 0 信息, 保留只会占位。
#       当前数据里 PORT_SPEED(恒为1)、WIFI_DISTRUB(全为哨兵-1)、prof_column114(恒为0)
#       属于这种情况, 会在下方以"零方差"理由剔除并明确提示。
NZV_WHITELIST = [
    "prof_column008", "prof_column007", "prof_column082",
    "prof_column016", "prof_column114",
    "PORT_SPEED", "WIFI_DISTRUB", "DISCONN_CNT", "DISCONN_MORE_CNT",
]
# MODEL 稀有类别阈值
RARE_MIN_COUNT = 5


def target_encode_oof(s, y, folds, smooth_k):
    """K 折 out-of-fold 目标编码, 返回 (编码值, 全量映射表)。

    折外计算是必须的: 若直接用全量统计, 每行的目标值会进入自己的特征, 造成泄漏,
    CV AUC 会虚高而线上失效。
    映射表用全量数据拟合, 供预测阶段使用(预测时没有 y, 只能查表)。
    """
    from sklearn.model_selection import StratifiedKFold
    prior = float(y.mean())
    enc = np.full(len(s), prior, dtype="float64")
    skf = StratifiedKFold(n_splits=folds, shuffle=True, random_state=7)
    for tr, va in skf.split(s, y):
        g = (pd.DataFrame({"v": s.iloc[tr].to_numpy(), "y": y[tr]})
             .groupby("v").y.agg(["sum", "count"]))
        sm = (g["sum"] + prior * smooth_k) / (g["count"] + smooth_k)
        enc[va] = s.iloc[va].map(sm).fillna(prior).to_numpy()
    # 全量表(供预测复用)
    g = pd.DataFrame({"v": s.to_numpy(), "y": y}).groupby("v").y.agg(["sum", "count"])
    full = (g["sum"] + prior * smooth_k) / (g["count"] + smooth_k)
    return enc, {str(k): float(v) for k, v in full.items()}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", default=str(HERE / "train_labeled.parquet"))
    ap.add_argument("--out", default=str(HERE / "train_features.parquet"))
    ap.add_argument("--pipeline", default=str(HERE / "feature_pipeline.json"))
    ap.add_argument("--no-scale", action="store_true", help="跳过标准化")
    ap.add_argument("--no-target-encode", action="store_true",
                    help="MODEL/MANUFACTURER 退回标签编码")
    ap.add_argument("--te-folds", type=int, default=5, help="目标编码折数")
    ap.add_argument("--te-smooth", type=float, default=20.0, help="目标编码平滑系数")
    args = ap.parse_args()

    src = Path(args.src)
    if not src.exists():
        sys.exit(f"[错误] 找不到 {src}, 请先跑 02_add_label.py")

    spec = json.loads(SPEC_FP.read_text(encoding="utf-8"))
    o = spec["feature_order"]
    CAT, NUM, PROF = o["categorical_cols"], o["numeric_cols"], o["profile_flag_cols"]
    UNSEEN = spec["categorical_encoding"]["unseen_value"]

    con = duckdb.connect()
    con.execute(f"PRAGMA temp_directory='{SPILL}'")
    df = con.execute(f"SELECT * FROM read_parquet('{src}')").df()
    n = len(df)
    print(f"输入: {n:,} 行 x {df.shape[1]} 列  <- {src.name}")
    print(f"      正样本 {int(df.label.sum()):,}  负样本 {int((df.label == 0).sum()):,}\n")

    pipe: dict = {"n_rows_fit": n, "unseen_value": UNSEEN,
                  "cat_mapping": {}, "target_encoding": {},
                  "numeric": {}, "dropped": {}}
    y = df["label"].to_numpy("int32")

    # ================== 一、类别特征编码 ==================
    te_on = not args.no_target_encode
    print(f"=== 一、类别特征编码 "
          f"({'目标编码 ' + '/'.join(TARGET_ENCODE_COLS) + ' + 其余标签编码' if te_on else '全部标签编码'}) ===")
    for c in CAT:
        s = df[c].astype("string")
        if c == "SSIDENABLE":
            # 取值混乱: TRUE/FALSE/1/0 -> 统一为 '1'/'0'
            s = s.str.upper().replace({"TRUE": "1", "FALSE": "0"})
        s = s.fillna("__NA__")
        if c == "MODEL":
            vc = s.value_counts()
            rare = set(vc[vc <= RARE_MIN_COUNT].index) - {"__NA__"}
            if rare:
                s = s.where(~s.isin(rare), "__RARE__")
                print(f"  {c}: {len(rare)} 个稀有类别(<={RARE_MIN_COUNT}次) 归入 __RARE__")
        cats = sorted(s.unique())
        mapping = {v: i for i, v in enumerate(cats)}
        pipe["cat_mapping"][c] = mapping
        na_share = (s == "__NA__").mean()

        if c in TARGET_ENCODE_COLS and not args.no_target_encode:
            # 目标编码: 用该类别的历史正类率替代无序的整数序号。
            # 实测 MODEL 108 类 / MANUFACTURER 12 类, 标签编码的序号对树模型无意义,
            # 改成目标编码 AUC 0.6142 -> 0.6183 (+0.0041), 是唯一稳定有效的特征改动。
            # 必须 out-of-fold 计算, 否则训练集上的目标值泄漏进特征。
            enc, table = target_encode_oof(s, y, args.te_folds, args.te_smooth)
            df[c] = enc.astype("float32")
            pipe["target_encoding"][c] = {
                "table": table, "prior": float(y.mean()),
                "smooth_k": args.te_smooth, "folds": args.te_folds,
            }
            print(f"  {c:24s} -> 目标编码 ({len(mapping)} 类, 平滑 k={args.te_smooth:g})"
                  f"  值域 [{enc.min():.4f}, {enc.max():.4f}]"
                  f"{f'  (__NA__ 占 {na_share:.1%})' if na_share else ''}")
        else:
            df[c] = s.map(mapping).astype("int32")
            print(f"  {c:24s} -> {len(mapping):3d} 类  标签编码 0..{len(mapping)-1}"
                  f"{f'  (__NA__ 占 {na_share:.1%})' if na_share else ''}")

    # ================== 二、数值特征 ==================
    print("\n=== 二、数值特征 ===")
    # 全部转 double, 哨兵值 -1 -> NaN
    print("  1) 转数值 + 哨兵值 -1 -> NaN")
    for c in NUM:
        v = pd.to_numeric(df[c], errors="coerce")
        k = int((v == SENTINEL).sum())
        if k:
            v = v.mask(v == SENTINEL, np.nan)
            print(f"     {c:24s} {k:>5,} 个 -1 -> NaN ({k/n:.1%})")
        df[c] = v.astype("float64")

    # 剔除零方差 / 近零方差
    # 注意: 此时 -1 已转 NaN, 所以判定基于"有效值"。全 NaN 或有效值只剩 1 种都算零方差。
    print(f"\n  2) 剔除零方差与近零方差特征 (有效值最大类占比 >= {NZV_THRESHOLD:.1%})")
    if NZV_WHITELIST:
        print(f"     白名单(强制保留, 共 {len(NZV_WHITELIST)} 个): "
              f"{', '.join(NZV_WHITELIST)}")
    drop = []
    for c in NUM + PROF:
        v = df[c]
        nn = v.notna().sum()
        nu = v.nunique(dropna=True)
        wl = c in NZV_WHITELIST
        if nn == 0:
            drop.append((c, f"全部缺失(原始值全为哨兵 {SENTINEL:g}) —— 零信息, "
                            f"白名单不豁免" if wl else
                            f"全部缺失(原始值全为哨兵 {SENTINEL:g})"))
            continue
        if nu <= 1:
            only = v.dropna().iloc[0]
            why = f"有效值只有 1 种({only:g}), 且仅 {nn:,}/{n:,} 行非缺失"
            drop.append((c, why + " —— 零信息, 白名单不豁免" if wl else why))
            continue
        # 含缺失时, 缺失本身也是一类
        top = v.value_counts(dropna=False).iloc[0] / n
        if top >= NZV_THRESHOLD:
            if wl:
                pr = df.loc[df.label == 1, c].gt(0).mean()
                nr = df.loc[df.label == 0, c].gt(0).mean()
                lift = f"{pr/nr:.1f}x" if nr > 0 else "—"
                print(f"     保留 {c:22s} 最大类占比 {top:.4%} 超阈值, 白名单豁免 "
                      f"(正 {pr:.3%} vs 负 {nr:.3%}, {lift})")
                continue
            drop.append((c, f"近零方差(最大类占比 {top:.4%})"))
    for c, why in drop:
        print(f"     剔除 {c:24s} {why}")
        pipe["dropped"][c] = why
    dropped = {c for c, _ in drop}
    NUM_K = [c for c in NUM if c not in dropped]
    PROF_K = [c for c in PROF if c not in dropped]
    print(f"     数值 {len(NUM)} -> {len(NUM_K)},  画像 {len(PROF)} -> {len(PROF_K)}")

    # 缺失指示列 (缺失率 > 5% 的才加, 避免维度膨胀)
    print("\n  3) 缺失指示列 (缺失率 > 5%)")
    isna_cols = []
    for c in NUM_K:
        r = df[c].isna().mean()
        if r > 0.05:
            df[f"{c}_isna"] = df[c].isna().astype("int8")
            isna_cols.append(f"{c}_isna")
            print(f"     + {c}_isna  (缺失 {r:.1%})")
    if not isna_cols:
        print("     (无)")

    # 分位裁剪 -> log1p -> 标准化
    print("\n  4) 分位裁剪(p1/p99) -> log1p -> 标准化 -> 中位数填充")
    for c in NUM_K:
        v = df[c]
        lo, hi = v.quantile(0.01), v.quantile(0.99)
        if pd.notna(lo) and pd.notna(hi) and hi > lo:
            v = v.clip(lo, hi)
        info = {"clip_lo": None if pd.isna(lo) else float(lo),
                "clip_hi": None if pd.isna(hi) else float(hi), "log1p": False}
        if c in LOG1P_COLS:
            shift = 0.0
            mn = v.min()
            if pd.notna(mn) and mn < 0:
                shift = float(-mn)
            v = np.log1p(v + shift)
            info.update(log1p=True, log1p_shift=shift)
        med = float(v.median()) if v.notna().any() else 0.0
        v = v.fillna(med)
        info["fill_median"] = med
        if not args.no_scale:
            mu, sd = float(v.mean()), float(v.std(ddof=0))
            if sd == 0 or not np.isfinite(sd):
                sd = 1.0
            v = (v - mu) / sd
            info.update(scale_mean=mu, scale_std=sd)
        df[c] = v.astype("float64")
        pipe["numeric"][c] = info
    tag = "已跳过标准化" if args.no_scale else "已标准化"
    print(f"     {len(NUM_K)} 个数值特征处理完成 ({tag}), "
          f"log1p 应用于 {[c for c in LOG1P_COLS if c in NUM_K]}")

    # 画像标志位: 已是 0/1, 只填 0
    for c in PROF_K:
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0).astype("int8")

    # ================== 三、组装输出 ==================
    final_feats = CAT + NUM_K + PROF_K + isna_cols
    keep = ["USER_NAME"] + final_feats + ["label", "label_source"]
    out = df[keep]

    # 校验
    bad = [c for c in final_feats if out[c].isna().any()]
    if bad:
        sys.exit(f"[错误] 处理后仍有 NaN: {bad}")
    if not np.isfinite(out[NUM_K].to_numpy()).all():
        sys.exit("[错误] 数值特征存在 inf")
    if out.USER_NAME.duplicated().any():
        sys.exit("[错误] 账号不唯一")

    out.to_parquet(args.out, index=False, compression="zstd")
    pipe["final_features"] = final_feats
    pipe["categorical_cols"] = CAT
    pipe["numeric_cols"] = NUM_K
    pipe["profile_flag_cols"] = PROF_K
    pipe["isna_cols"] = isna_cols
    pipe["scaled"] = not args.no_scale
    Path(args.pipeline).write_text(
        json.dumps(pipe, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n=== 三、输出 ===")
    print(f"  特征数 33 -> {len(final_feats)}  "
          f"(类别 {len(CAT)} + 数值 {len(NUM_K)} + 画像 {len(PROF_K)} + 缺失指示 {len(isna_cols)})")
    print(f"  {len(out):,} 行 x {out.shape[1]} 列, 无 NaN/inf, 账号唯一  OK")
    print(f"  -> {args.out}")
    print(f"  -> {args.pipeline}  (预测时必须用同一份参数)")

    # 处理后单变量 AUC
    from sklearn.metrics import roc_auc_score
    print("\n=== 处理后单变量 AUC (前 12) ===")
    rows = []
    for c in final_feats:
        v = out[c].to_numpy("float64")
        if len(np.unique(v)) < 2:
            continue
        a = roc_auc_score(out.label, v)
        rows.append((c, round(max(a, 1 - a), 4)))
    r = pd.DataFrame(rows, columns=["feature", "AUC"]).sort_values("AUC", ascending=False)
    print(r.head(12).to_string(index=False))
    print(f"\n  AUC>0.53 的特征数: {(r.AUC > 0.53).sum()} / {len(r)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
