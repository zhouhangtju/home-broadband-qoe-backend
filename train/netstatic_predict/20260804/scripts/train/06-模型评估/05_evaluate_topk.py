#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
脚本 5: 留出测试集评估 —— Top 1% 阈值下的漏报率与误报率。

评估设计:
  1. 分层留出 20% 作为测试集, 训练集只用剩余 80% (模型完全没见过测试集)
  2. 决策规则: 按预测概率降序取前 1% 判为"不满意"(正类), 其余判为"满意"
  3. 报告混淆矩阵与各项率:
       漏报率 FNR = FN / (TP+FN)   真实不满意但没被抓到的比例  (漏掉的坏用户)
       误报率 FPR = FP / (FP+TN)   真实满意但被误判的比例      (打扰到的好用户)
       另报 FDR = FP / (TP+FP)     名单里的误报占比 (业务上更关心这个)
  4. 多种子重复, 给出均值±标准差
  5. 同时列出其他 K 值与常规 0.5 阈值做对照

注意: Top-K% 是"固定名单容量"的决策方式, 与阈值判定不同。
      取前 1% 时名单容量 = 总数x1%, 而正类占 10%, 所以名单最多只能覆盖
      1%/10% = 10% 的正类 -> 漏报率数学下界就是 90%。这是容量约束, 非模型缺陷。

用法:
  uv run python 05_evaluate_topk.py
  uv run python 05_evaluate_topk.py --k 0.01 --seeds 5
"""
import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
SUBJ_PAT = re.compile(r"用户回访|外呼|投诉")


def rates(y_true, y_pred):
    """返回混淆矩阵与各项率。"""
    tp = int(((y_true == 1) & (y_pred == 1)).sum())
    fn = int(((y_true == 1) & (y_pred == 0)).sum())
    fp = int(((y_true == 0) & (y_pred == 1)).sum())
    tn = int(((y_true == 0) & (y_pred == 0)).sum())
    return {
        "TP": tp, "FN": fn, "FP": fp, "TN": tn,
        "漏报率FNR": fn / max(tp + fn, 1),      # 真实不满意中被漏掉的
        "误报率FPR": fp / max(fp + tn, 1),      # 真实满意中被误判的
        "名单误报率FDR": fp / max(tp + fp, 1),   # 名单里有多少是误报
        "精确率": tp / max(tp + fp, 1),
        "召回率": tp / max(tp + fn, 1),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", default=str(HERE / "train_features.parquet"))
    ap.add_argument("--pipeline", default=str(HERE / "feature_pipeline.json"))
    ap.add_argument("--k", type=float, default=0.01, help="Top-K 比例, 默认 0.01 (前1%%)")
    ap.add_argument("--test-size", type=float, default=0.2)
    ap.add_argument("--seeds", type=int, default=5)
    ap.add_argument("--subj-weight", type=float, default=1.0,
                    help="主观来源正样本权重, 需与 04 训练时一致")
    args = ap.parse_args()

    from sklearn.model_selection import train_test_split
    from sklearn.metrics import roc_auc_score, average_precision_score
    from xgboost import XGBClassifier

    pipe = json.loads(Path(args.pipeline).read_text(encoding="utf-8"))
    FEATS = pipe["final_features"]
    df = pd.read_parquet(args.src)
    X = df[FEATS].astype("float32")
    y = df["label"].to_numpy("int32")
    src_col = df["label_source"].to_numpy()

    print(f"全量: {len(y):,} 行  正 {int(y.sum()):,} / 负 {int((y==0).sum()):,}  "
          f"正类占比 {y.mean():.2%}")
    print(f"留出测试集比例: {args.test_size:.0%}   Top-K = {args.k:.0%}   "
          f"重复 {args.seeds} 个种子")
    W = np.ones(len(y), dtype="float32")
    subj = np.array([bool(SUBJ_PAT.search(str(s))) for s in src_col])
    if args.subj_weight != 1.0:
        W[subj & (y == 1)] = args.subj_weight
        print(f"主观来源正样本权重: {args.subj_weight:g} "
              f"({int((subj & (y==1)).sum()):,} 个)")
    print()

    n_pos_all = int(y.sum())
    params = dict(
        n_estimators=400, max_depth=4, learning_rate=0.05,
        subsample=0.8, colsample_bytree=0.8, min_child_weight=5, reg_lambda=2.0,
        scale_pos_weight=(len(y) - n_pos_all) / n_pos_all,
        objective="binary:logistic", eval_metric="auc",
        tree_method="hist", n_jobs=-1,
    )

    idx = np.arange(len(y))
    runs, extra_k, thr05 = [], [], []
    for s in range(args.seeds):
        itr, ite = train_test_split(idx, test_size=args.test_size,
                                    stratify=y, random_state=42 + s * 100)
        m = XGBClassifier(**params, random_state=42 + s * 100)
        m.fit(X.iloc[itr], y[itr], sample_weight=W[itr], verbose=False)
        p = m.predict_proba(X.iloc[ite])[:, 1]
        yt = y[ite]

        n_test = len(yt)
        k_n = max(1, int(round(n_test * args.k)))
        pred = np.zeros(n_test, dtype=int)
        pred[np.argsort(-p)[:k_n]] = 1
        r = rates(yt, pred)
        r.update(seed=42 + s * 100, n_test=n_test, k_n=k_n,
                 auc=roc_auc_score(yt, p), pr=average_precision_score(yt, p),
                 提升度=r["精确率"] / yt.mean())
        runs.append(r)
        print(f"  seed={r['seed']}  测试集 {n_test:,} 行 (正 {int(yt.sum()):,})  "
              f"AUC {r['auc']:.4f}   名单 {k_n} 人 -> "
              f"TP {r['TP']:>3} FP {r['FP']:>3}   "
              f"漏报 {r['漏报率FNR']:.2%}  误报 {r['误报率FPR']:.2%}")

        for kk in (0.005, 0.01, 0.02, 0.03, 0.05, 0.10, 0.20):
            kn = max(1, int(round(n_test * kk)))
            pd_ = np.zeros(n_test, dtype=int)
            pd_[np.argsort(-p)[:kn]] = 1
            rr = rates(yt, pd_)
            rr.update(K=kk, seed=s, 提升度=rr["精确率"] / yt.mean())
            extra_k.append(rr)
        r5 = rates(yt, (p >= 0.5).astype(int))
        r5.update(seed=s, 判为正=int((p >= 0.5).sum()))
        thr05.append(r5)

    R = pd.DataFrame(runs)
    print(f"\n{'='*66}")
    print(f"=== 留出测试集 Top {args.k:.0%} 决策结果 ({args.seeds} 个种子) ===")
    print(f"{'='*66}")
    print(f"\n测试集规模 {int(R.n_test.mean()):,} 行, 名单容量 {int(R.k_n.mean())} 人")
    print(f"AUC {R.auc.mean():.4f} ± {R.auc.std(ddof=0):.4f}\n")

    print("平均混淆矩阵:")
    print(f"                      预测: 不满意(名单内)   预测: 满意(名单外)")
    print(f"  真实: 不满意          TP = {R.TP.mean():>8.1f}          FN = {R.FN.mean():>8.1f}")
    print(f"  真实: 满意            FP = {R.FP.mean():>8.1f}          TN = {R.TN.mean():>8.1f}")

    print(f"\n核心指标:")
    for name, col in [("漏报率 FNR", "漏报率FNR"), ("误报率 FPR", "误报率FPR"),
                      ("名单误报率 FDR", "名单误报率FDR"),
                      ("精确率", "精确率"), ("召回率", "召回率")]:
        print(f"  {name:16s} {R[col].mean():>7.2%}  ± {R[col].std(ddof=0):.2%}")
    print(f"  {'提升度':16s} {R.提升度.mean():>7.2f}x  ± {R.提升度.std(ddof=0):.2f}")

    # 容量约束说明
    base = y.mean()
    ub_recall = min(1.0, args.k / base)
    print(f"\n  [容量约束] 名单只占 {args.k:.0%}, 而正类占 {base:.1%},")
    print(f"             故召回率上界 = {args.k:.0%}/{base:.1%} = {ub_recall:.1%},")
    print(f"             漏报率下界 = {1-ub_recall:.1%}  (完美模型也无法更低)")
    print(f"             实际召回 {R.召回率.mean():.2%} / 上界 {ub_recall:.1%} = "
          f"{R.召回率.mean()/ub_recall:.1%} 的理论最优")

    print(f"\n=== 不同 K 值对照 ===")
    E = pd.DataFrame(extra_k).groupby("K").agg(
        名单人数=("TP", lambda _: 0), TP=("TP", "mean"), FP=("FP", "mean"),
        漏报率=("漏报率FNR", "mean"), 误报率=("误报率FPR", "mean"),
        名单误报率=("名单误报率FDR", "mean"),
        精确率=("精确率", "mean"), 召回率=("召回率", "mean"), 提升度=("提升度", "mean")).reset_index()
    E["名单人数"] = (E.K * R.n_test.mean()).round().astype(int)
    E["K"] = E.K.map(lambda v: f"{v:.1%}")
    for c in ["漏报率", "误报率", "名单误报率", "精确率", "召回率"]:
        E[c] = E[c].map("{:.2%}".format)
    E["提升度"] = E.提升度.map("{:.2f}x".format)
    E[["TP", "FP"]] = E[["TP", "FP"]].round(0).astype(int)
    print(E.to_string(index=False))

    T = pd.DataFrame(thr05)
    print(f"\n=== 对照: 常规 0.5 阈值 (不限名单容量) ===")
    print(f"  判为正类 {T.判为正.mean():.0f} 人 ({T.判为正.mean()/R.n_test.mean():.1%} 的测试集)")
    print(f"  漏报率 {T.漏报率FNR.mean():.2%}   误报率 {T.误报率FPR.mean():.2%}   "
          f"精确率 {T.精确率.mean():.2%}   召回率 {T.召回率.mean():.2%}")

    # 按来源看 Top-K 漏报
    print(f"\n=== Top {args.k:.0%} 名单对各正样本来源的覆盖 (末次 seed) ===")
    ys, ps = y[ite], p
    kn = max(1, int(round(len(ys) * args.k)))
    sel = np.zeros(len(ys), dtype=bool)
    sel[np.argsort(-ps)[:kn]] = True
    rows = []
    for s_ in sorted(set(src_col[ite][ys == 1])):
        m_ = (src_col[ite] == s_) & (ys == 1)
        if m_.sum() < 5:
            continue
        rows.append((s_, int(m_.sum()), int((m_ & sel).sum()),
                     f"{(m_ & sel).sum()/m_.sum():.1%}",
                     f"{1-(m_ & sel).sum()/m_.sum():.1%}"))
    print(pd.DataFrame(rows, columns=["正样本来源", "测试集人数", "被抓到", "召回", "漏报"])
          .to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
