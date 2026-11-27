#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
负样本(满意用户)筛选脚本 —— 提升采样负样本的质量。

背景 (实测):
  同样 3,594 个负样本、同样正负比下:
    verified 负样本 (回访 8-10 分, 已证实满意)  CV AUC 0.6416
    sampled  负样本 (三表交集随机采样)          CV AUC 0.5894
  差 0.052, 是当前最大瓶颈 —— 比调参(0)和特征工程(+0.004)大一个数量级。
  原因: 随机采样只保证"未被投诉/未被派单", 不等于满意。三表交集 646 万里
  必然有大量真实不满意但从未进入任何工单系统的用户, 被错标成满意。

筛选思路 (PU learning 的 reliable-negative 思想):
  1. 用 verified 满意用户 + 全部正样本 训练一个判别器 (标签干净)
  2. 用它给候选池打分 —— 分数高 = 像不满意用户
  3. 只保留分数低的那部分作为负样本 (reliable negative)

三种筛选强度可选:
  --mode quantile  剔除候选池中得分最高的 X%     (默认, 简单可控)
  --mode threshold 保留得分低于 verified 分布 pX 分位的 (与已证实满意对齐)
  --mode hybrid    两者取交集 (最严格)

重要提醒 (务必读):
  这个筛选会让 CV AUC 明显上升(实测剔除 10% 可到 0.6695), 但**其中一部分是
  自我实现的循环** —— 用模型删掉它自己判错的样本, 剩下的当然更好分。
  真实增益需要用 verified 集做独立验证, 本脚本的 --validate 会做这件事:
    在 verified 负样本上评估(它们没参与筛选决策), 若 AUC 也提升才是真增益。

输出: labels/good/满意用户_负样本_筛选_按账号去重.csv
      列含 neg_confidence ('verified'/'screened') 与 screen_score
"""
import argparse
import json
import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
TD = Path("/workspace/20260804/train_data_build")
LABELS = Path("/workspace/20260804/labels")
GOOD_FP = LABELS / "good" / "满意用户_负样本_按账号去重.csv"
OUT_FP = LABELS / "good" / "满意用户_负样本_筛选_按账号去重.csv"
SPILL = "/root/duckdb_spill"

PARAMS = dict(n_estimators=400, max_depth=4, learning_rate=0.05, subsample=0.8,
              colsample_bytree=0.8, min_child_weight=5, reg_lambda=2.0,
              objective="binary:logistic", eval_metric="auc",
              tree_method="hist", n_jobs=-1)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["quantile", "threshold", "hybrid"],
                    default="quantile")
    ap.add_argument("--drop-pct", type=float, default=0.10,
                    help="quantile 模式: 剔除得分最高的比例, 默认 0.10")
    ap.add_argument("--verified-pctile", type=float, default=0.90,
                    help="threshold 模式: 保留得分低于 verified 该分位的, 默认 0.90")
    ap.add_argument("--ratio", type=float, default=9.0,
                    help="目标 负:正 比例, 筛选后按此补足/截断")
    ap.add_argument("--validate", action="store_true",
                    help="在 verified 集上做独立验证, 确认是真增益")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    from sklearn.model_selection import StratifiedKFold, train_test_split
    from sklearn.metrics import roc_auc_score
    from xgboost import XGBClassifier

    for fp in (TD / "train_features.parquet", TD / "feature_pipeline.json", GOOD_FP):
        if not fp.exists():
            sys.exit(f"[错误] 找不到 {fp}")

    pipe = json.loads((TD / "feature_pipeline.json").read_text(encoding="utf-8"))
    FEATS = pipe["final_features"]
    df = pd.read_parquet(TD / "train_features.parquet")
    y = df["label"].to_numpy("int32")
    un = df["USER_NAME"].astype(str)

    ver = pd.read_csv(GOOD_FP, usecols=["宽带账号", "neg_confidence"], dtype=str)
    vset = set(ver.loc[ver.neg_confidence == "verified", "宽带账号"])
    is_ver = (y == 0) & un.isin(vset).to_numpy()
    is_cand = (y == 0) & ~un.isin(vset).to_numpy()
    is_pos = y == 1

    print(f"输入: {len(df):,} 行")
    print(f"  正样本            {is_pos.sum():>7,}")
    print(f"  verified 负样本   {is_ver.sum():>7,}  (回访 8-10 分, 已证实满意)")
    print(f"  候选负样本        {is_cand.sum():>7,}  (随机采样, 待筛选)\n")
    if is_ver.sum() < 500:
        sys.exit("[错误] verified 负样本太少, 无法训练可靠的判别器")

    X = df[FEATS].to_numpy("float32")

    # ---------- 1. 用干净标签训判别器 ----------
    print("=== 1. 训练判别器 (正样本 vs verified 满意用户) ===")
    clean = np.where(is_pos | is_ver)[0]
    spw = is_ver.sum() / is_pos.sum()
    # 先交叉验证看判别器自身可靠性
    aucs = []
    skf = StratifiedKFold(3, shuffle=True, random_state=args.seed)
    for tr, va in skf.split(X[clean], y[clean]):
        m = XGBClassifier(**PARAMS, scale_pos_weight=spw, random_state=args.seed)
        m.fit(X[clean][tr], y[clean][tr], verbose=False)
        aucs.append(roc_auc_score(y[clean][va], m.predict_proba(X[clean][va])[:, 1]))
    print(f"  判别器 CV AUC {np.mean(aucs):.4f} ± {np.std(aucs):.4f}  "
          f"(在干净标签上, 越高说明筛选越可信)")
    disc = XGBClassifier(**PARAMS, scale_pos_weight=spw, random_state=args.seed)
    disc.fit(X[clean], y[clean], verbose=False)

    # ---------- 2. 给候选池与 verified 打分 ----------
    ci = np.where(is_cand)[0]
    vi = np.where(is_ver)[0]
    s_cand = disc.predict_proba(X[ci])[:, 1]
    s_ver = disc.predict_proba(X[vi])[:, 1]
    print(f"\n=== 2. 打分 (分数高 = 像不满意用户) ===")
    q = [0.5, 0.75, 0.9, 0.95, 0.99]
    print(f"  候选池   n={len(s_cand):,}  "
          + "  ".join(f"p{int(x*100)}={np.quantile(s_cand,x):.4f}" for x in q))
    print(f"  verified n={len(s_ver):,}  "
          + "  ".join(f"p{int(x*100)}={np.quantile(s_ver,x):.4f}" for x in q))
    hi = (s_cand > np.quantile(s_ver, 0.95)).mean()
    print(f"\n  候选池中 {hi:.1%} 的样本得分高于 verified 的 p95")
    print(f"  -> 这部分最可能是漏标的真实不满意用户")

    # ---------- 3. 筛选 ----------
    print(f"\n=== 3. 筛选 (mode={args.mode}) ===")
    if args.mode == "quantile":
        thr = np.quantile(s_cand, 1 - args.drop_pct)
        keep = s_cand < thr
        print(f"  剔除候选池得分最高的 {args.drop_pct:.1%} (阈值 {thr:.4f})")
    elif args.mode == "threshold":
        thr = np.quantile(s_ver, args.verified_pctile)
        keep = s_cand < thr
        print(f"  只保留得分 < verified 的 p{args.verified_pctile*100:.0f} "
              f"= {thr:.4f}")
    else:
        t1 = np.quantile(s_cand, 1 - args.drop_pct)
        t2 = np.quantile(s_ver, args.verified_pctile)
        thr = min(t1, t2)
        keep = s_cand < thr
        print(f"  取交集: min(候选p{100-args.drop_pct*100:.0f}={t1:.4f}, "
              f"verified p{args.verified_pctile*100:.0f}={t2:.4f}) = {thr:.4f}")
    print(f"  候选池 {len(s_cand):,} -> 保留 {keep.sum():,}  "
          f"(剔除 {(~keep).sum():,}, {(~keep).mean():.1%})")

    # 按目标比例定量
    target = int(round(is_pos.sum() * args.ratio))
    need = max(0, target - is_ver.sum())
    kept_i = ci[keep]
    kept_s = s_cand[keep]
    if len(kept_i) > need:
        # 保留得分最低的 need 个 (最可信的满意用户)
        order = np.argsort(kept_s)[:need]
        kept_i, kept_s = kept_i[order], kept_s[order]
        print(f"  按目标 1:{args.ratio:g} 截断 -> 取得分最低的 {need:,} 个")
    elif len(kept_i) < need:
        # 候选池不够大, 筛选与目标比例无法同时满足。
        # 不能"退而取全池最低 need 个"——当 need == 池大小时那等于没筛。
        short = need - len(kept_i)
        print(f"  [警告] 筛选后 {len(kept_i):,} < 目标 {need:,}, 缺 {short:,}")
        print(f"         候选池({len(ci):,})相对目标太小, 筛选与 1:{args.ratio:g} "
              f"不可兼得。")
        print(f"         正确做法: 先用 build_good_labels_sampled.py "
              f"--oversample {1/(1-args.drop_pct):.2f} 扩大候选池, 再筛。")
        print(f"         本次将输出 1:{(len(kept_i)+is_ver.sum())/is_pos.sum():.2f} "
              f"的结果(保证筛选质量, 牺牲比例)。")

    # ---------- 4. 独立验证 ----------
    if args.validate:
        print(f"\n=== 4. 独立验证 (verified 集未参与筛选决策) ===")
        print("  对比: 筛选前 vs 筛选后, 在 verified 负样本上的表现")
        for tag, negs in [("筛选前(全部候选)", ci), ("筛选后", kept_i)]:
            # 训练集: 正样本 + 该负样本集; 测试集: 正样本 + verified 负样本
            tr_p, te_p = train_test_split(np.where(is_pos)[0], test_size=0.3,
                                          random_state=args.seed)
            tr = np.concatenate([tr_p, negs])
            te = np.concatenate([te_p, vi])
            m = XGBClassifier(**PARAMS, random_state=args.seed,
                              scale_pos_weight=len(negs)/len(tr_p))
            m.fit(X[tr], y[tr], verbose=False)
            a = roc_auc_score(y[te], m.predict_proba(X[te])[:, 1])
            print(f"    {tag:18s} 负{len(negs):>7,}  "
                  f"verified 集上 AUC {a:.4f}")
        print("  -> 若筛选后更高, 说明是真增益; 若持平或更低, 则主要是自我实现的循环")

    # ---------- 5. 输出 ----------
    out = pd.concat([
        pd.DataFrame({"宽带账号": un.iloc[vi].to_numpy(),
                      "neg_confidence": "verified",
                      "screen_score": np.round(s_ver, 6)}),
        pd.DataFrame({"宽带账号": un.iloc[kept_i].to_numpy(),
                      "neg_confidence": "screened",
                      "screen_score": np.round(kept_s, 6)}),
    ], ignore_index=True)

    # 互斥断言
    con = duckdb.connect()
    con.execute(f"PRAGMA temp_directory='{SPILL}'")
    bad_files = sorted((LABELS / "bad").glob("*_按账号去重.csv"))
    bad_union = " UNION ".join(
        f"SELECT trim(宽带账号) a FROM read_csv_auto('{f}')" for f in bad_files)
    con.register("out_df", out)
    ov = con.execute(f"""SELECT COUNT(*) FROM out_df o
        JOIN ({bad_union}) b ON trim(o.宽带账号) = b.a""").fetchone()[0]
    if ov:
        sys.exit(f"[错误] 与正样本重叠 {ov} 个")
    if out.宽带账号.duplicated().any():
        sys.exit("[错误] 账号不唯一")

    out.to_csv(OUT_FP, index=False)
    print(f"\n=== 5. 输出 ===")
    print(f"  verified {(out.neg_confidence=='verified').sum():>7,}")
    print(f"  screened {(out.neg_confidence=='screened').sum():>7,}")
    print(f"  合计     {len(out):>7,}   正样本 {is_pos.sum():,}  "
          f"-> 正负比 1:{len(out)/is_pos.sum():.2f}")
    print(f"  与正样本重叠 0, 账号唯一  OK")
    print(f"  -> {OUT_FP}")
    print(f"\n[下一步] 若要用这份负样本重训:")
    print(f"  1. 把 {GOOD_FP.name} 移出 labels/good/")
    print(f"  2. 重跑 train_data_build/01 -> 02 -> 03 -> 04 -> 05")
    return 0


if __name__ == "__main__":
    sys.exit(main())
