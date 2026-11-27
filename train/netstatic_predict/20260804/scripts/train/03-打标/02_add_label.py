#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
脚本 2: 打标签 —— 给 01 的 join 结果每行加一列 label。

  label = 1  账号出现在 labels/bad/*_按账号去重.csv    (网络质量差 / 不满意)
  label = 0  账号出现在 labels/good/*_按账号去重.csv   (满意, 8-10 分)
  两边都没有的账号被丢弃 (无标签, 不能用于监督训练)

bad 目录下三个来源, 命中任一即为正样本:
  用户回访_网络满意度lt5分        918 人  用户主观打分 1-4 分
  工单_投诉网络质量差             760 人  用户主动投诉体验问题
  外呼_上网质量lt5分               18 人  外呼上网质量低分

good 只有一个来源:
  用户回访_网络满意度8to10分   10,689 人  仅"地市个性化外呼"(唯一有真实方差的来源)

正负样本已在 build_good_labels.py 里做过互斥, 本脚本会再断言一次冲突为 0。
额外输出 label_source 列, 记录命中了哪些来源, 便于后续按来源做消融实验。

用法:
  uv run python 02_add_label.py
  uv run python 02_add_label.py --in xxx.parquet --out yyy.parquet
"""
import argparse
import sys
from pathlib import Path

import duckdb

HERE = Path(__file__).resolve().parent
LABEL_DIR = Path("/workspace/20260804/labels")
SPILL = "/root/duckdb_spill"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", default=str(HERE / "features_joined.parquet"))
    ap.add_argument("--out", default=str(HERE / "train_labeled.parquet"))
    args = ap.parse_args()

    src = Path(args.src)
    if not src.exists():
        sys.exit(f"[错误] 找不到 {src}, 请先跑 01_join_features.py")

    bad_files = sorted((LABEL_DIR / "bad").glob("*_按账号去重.csv"))
    good_files = sorted((LABEL_DIR / "good").glob("*_按账号去重.csv"))
    if not bad_files or not good_files:
        sys.exit(f"[错误] 标签文件不全: bad={len(bad_files)} good={len(good_files)}")

    con = duckdb.connect()
    con.execute(f"PRAGMA temp_directory='{SPILL}'")

    con.execute(f"CREATE VIEW feat AS SELECT * FROM read_parquet('{src}')")
    n_feat = con.execute("SELECT COUNT(*) FROM feat").fetchone()[0]
    print(f"特征表: {n_feat:,} 行  <- {src.name}\n")

    # 每个标签文件建一张 (acct, source) 表, source 用文件名去掉后缀
    print("=== 标签来源 ===")
    parts = []
    for fp, lab in [(f, 1) for f in bad_files] + [(f, 0) for f in good_files]:
        name = fp.name.replace("_按账号去重.csv", "")
        n = con.execute(f"SELECT COUNT(*) FROM read_csv_auto('{fp}')").fetchone()[0]
        hit = con.execute(f"""SELECT COUNT(*) FROM feat f JOIN
            (SELECT trim(宽带账号) a FROM read_csv_auto('{fp}')) b
            ON f.USER_NAME = b.a""").fetchone()[0]
        print(f"  label={lab}  {name:34s} {n:6,} 人 -> 命中特征表 {hit:5,} ({hit/n:.1%})")
        parts.append(f"""SELECT trim(宽带账号) AS acct, {lab} AS lab, '{name}' AS src
                         FROM read_csv_auto('{fp}')""")
    con.execute("CREATE TABLE lbl AS " + " UNION ALL ".join(parts))

    # 冲突检查: 同一账号既在 bad 又在 good
    conflict = con.execute("""SELECT acct, string_agg(DISTINCT src, ' | ') s FROM lbl
        GROUP BY acct HAVING COUNT(DISTINCT lab) > 1""").fetchall()
    if conflict:
        print(f"\n[错误] {len(conflict)} 个账号同时是正负样本:")
        for a, s in conflict[:10]:
            print(f"    {a}  {s}")
        sys.exit("正负样本必须互斥, 请修正 labels/ 下的标签文件")
    print("\n[校验] 正负样本无冲突  OK")

    # 按账号聚合: label 取 MAX(等价于"命中任一 bad 即为 1"), 同时记录所有命中来源
    con.execute("""CREATE TABLE lbl_agg AS
        SELECT acct, MAX(lab) AS label, string_agg(DISTINCT src, '+') AS label_source
        FROM lbl GROUP BY acct""")

    # 打标签 —— 每行末尾加 label, 无标签的账号丢弃
    con.execute(f"""COPY (
        SELECT f.*, l.label, l.label_source
        FROM feat f
        INNER JOIN lbl_agg l ON f.USER_NAME = l.acct
      ) TO '{args.out}' (FORMAT PARQUET, COMPRESSION ZSTD)""")

    # ---------- 校验 ----------
    con.execute(f"CREATE VIEW out AS SELECT * FROM read_parquet('{args.out}')")
    cols_in = [r[0] for r in con.execute("DESCRIBE feat").fetchall()]
    cols_out = [r[0] for r in con.execute("DESCRIBE out").fetchall()]
    if cols_out != cols_in + ["label", "label_source"]:
        sys.exit(f"[错误] 列结构不符\n  输入 {len(cols_in)}\n  输出 {cols_out}")
    print(f"[校验] 列数 {len(cols_in)} -> {len(cols_out)} (末尾追加 label, label_source)  OK")

    r = con.execute("""SELECT COUNT(*), COUNT(DISTINCT USER_NAME),
        SUM(label), COUNT(*) FILTER (WHERE label = 0),
        COUNT(*) FILTER (WHERE label IS NULL) FROM out""").fetchone()
    if r[0] != r[1]:
        sys.exit(f"[错误] 账号不唯一: {r[0]:,} 行 / {r[1]:,} 账号")
    if r[4]:
        sys.exit(f"[错误] 有 {r[4]:,} 行 label 为 NULL")
    if r[2] + r[3] != r[0]:
        sys.exit(f"[错误] label 不止 0/1 两种取值")
    print(f"[校验] {r[0]:,} 行, 账号唯一, label 无 NULL 且仅取 0/1  OK")

    dropped = n_feat - r[0]
    print(f"\n=== 结果 ===")
    print(f"  正样本 label=1 : {r[2]:>6,}")
    print(f"  负样本 label=0 : {r[3]:>6,}")
    print(f"  合计           : {r[0]:>6,}   正类占比 {r[2]/r[0]:.2%}, 正负比 1:{r[3]/max(r[2],1):.1f}")
    print(f"  丢弃(无标签)   : {dropped:>6,}  ({dropped/n_feat:.1%} 的特征表账号没有标签)")
    print(f"\n  已写出 -> {args.out}")

    print("\n=== label_source 构成 ===")
    print(con.execute("""SELECT label, label_source, COUNT(*) n FROM out
        GROUP BY 1,2 ORDER BY 1 DESC, 3 DESC""").df().to_string(index=False))

    print("\n=== 正负样本的特征差异抽查 (均值) ===")
    import pandas as pd
    pd.set_option("display.width", 200)
    checks = ["PONRXPOWER", "WEAKWIFI_RATE", "DISCONN_CNT", "LOSTPCK_RATE",
              "TCP_GT300_RATE", "WIFI_DISTRUB", "VD_WIFISIGNALSTRENGTH",
              "prof_column120", "prof_column086"]
    rows = []
    for c in checks:
        q = con.execute(f"""SELECT
            round(AVG(TRY_CAST("{c}" AS DOUBLE)) FILTER (WHERE label=1), 4),
            round(AVG(TRY_CAST("{c}" AS DOUBLE)) FILTER (WHERE label=0), 4) FROM out""").fetchone()
        rows.append((c, q[0], q[1]))
    print(pd.DataFrame(rows, columns=["feature", "label=1(不满意)", "label=0(满意)"]).to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
