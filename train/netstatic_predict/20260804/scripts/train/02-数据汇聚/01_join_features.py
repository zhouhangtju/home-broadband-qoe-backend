#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
脚本 1: 分别从 4 个文件取出各自的特征, 再按用户 join。

严格按 feature.json 的 tables[*].features 取列 —— 每个文件只取自己那几个特征,
所以 join 时不存在重名, 不需要处理 _1/_2 后缀, 也不会漏列。

  SDEV    01_HGU网络设备数据    5 个特征   key: USER_NAME
  IGW     02_IGW基础数据       10 个特征   key: USER_NAME
  HTHP    03_用户感知数据      11 个特征   key: ACCOUNTNUMBER (base64 需解码)
  PROFILE 04_用户画像数据       7 个画像标志位  key: column000 (无表头)
                              -------
                              33 个特征

流程:
  step1  4 个文件各自单独提取 -> 4 个中间视图, 每个只含 key + 自己的特征
  step2  按 USER_NAME 做 join (前三张 INNER, 画像 LEFT)
  step3  校验并写出 parquet

用法:
  uv run python 01_join_features.py --labeled-only   # 只要有标签的账号(推荐, 快)
  uv run python 01_join_features.py                  # 全量
  uv run python 01_join_features.py --limit 50000    # 抽样调试
"""
import argparse
import json
import sys
import time
from pathlib import Path

import duckdb

HERE = Path(__file__).resolve().parent
SPEC_FP = HERE / "feature.json"
LABEL_DIR = Path("/workspace/20260804/labels")
SPILL = "/root/duckdb_spill"


def reader(t: dict) -> str:
    """按 feature.json 的 read_opts 构造 read_csv 表达式。"""
    o = t["read_opts"]
    if t.get("headerless"):
        # 画像表无表头, 且存在 140 列畸形行 -> ignore_errors
        # (与 final_ver/00_raw_data_pipeline.py:265 读法一致)
        return (f"read_csv('{t['path']}', delim='{o['delim']}', header=false, "
                f"all_varchar=true, sample_size={o.get('sample_size', 200000)}, "
                f"ignore_errors=true)")
    return (f"read_csv_auto('{t['path_glob']}', "
            f"union_by_name={str(o.get('union_by_name', False)).lower()}, "
            f"ignore_errors={str(o.get('ignore_errors', False)).lower()}, "
            f"all_varchar=true)")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--labeled-only", action="store_true")
    ap.add_argument("--out", default=str(HERE / "features_joined.parquet"))
    args = ap.parse_args()

    spec = json.loads(SPEC_FP.read_text(encoding="utf-8"))
    tb = spec["tables"]
    order = spec["feature_order"]
    CAT, NUM, PROF = (order["categorical_cols"], order["numeric_cols"],
                      order["profile_flag_cols"])
    main_feats = CAT + NUM

    # ---- 前置校验: feature.json 的分配必须无重复、无遗漏 ----
    alloc: dict[str, str] = {}
    for name in ("SDEV", "IGW", "HTHP"):
        for f in tb[name]["features"]:
            if f in alloc:
                sys.exit(f"[错误] {f} 同时被分配给 {alloc[f]} 和 {name}")
            alloc[f] = name
    dup = set(main_feats) ^ set(alloc)
    if dup:
        sys.exit(f"[错误] feature.json 的分配与 feature_order 不一致: {dup}")
    if len(alloc) + len(PROF) != 33:
        sys.exit(f"[错误] 特征总数 {len(alloc) + len(PROF)} != 33")
    print("=== 特征来源分配 (每个特征只属于一个文件) ===")
    for name in ("SDEV", "IGW", "HTHP", "PROFILE"):
        fs = tb[name]["features"]
        print(f"  {name:8s} {len(fs):2d} 个: {', '.join(fs)}")
    print(f"  {'合计':8s} {len(alloc) + len(PROF):2d} 个\n")

    con = duckdb.connect()
    con.execute(f"PRAGMA temp_directory='{SPILL}'")
    con.execute("PRAGMA preserve_insertion_order=false")

    # 只要有标签的账号 —— 先建好过滤集, 让下面每张表都能提前收窄
    filt = ""
    if args.labeled_only:
        files = sorted(LABEL_DIR.glob("*/*_按账号去重.csv"))
        if not files:
            sys.exit(f"[错误] {LABEL_DIR} 下没有标签文件")
        union = " UNION ".join(
            f"SELECT trim(宽带账号) AS acct FROM read_csv_auto('{fp}')" for fp in files)
        con.execute(f"CREATE TABLE lbl AS {union}")
        n = con.execute("SELECT COUNT(*) FROM lbl").fetchone()[0]
        print(f"--labeled-only: {len(files)} 个标签文件, {n:,} 个账号")
        for fp in files:
            print(f"    [{fp.parent.name}] {fp.name}")
        filt = "AND k IN (SELECT acct FROM lbl)"
        print()

    # ================ step1: 4 个文件各自单独提取 ================
    # 每张表: 取 key + 自己的特征, 按账号 ANY_VALUE 聚合去重(同账号跨多日有多行)
    steps = [
        ("s_sdev", "SDEV", "trim(USER_NAME)"),
        ("s_igw",  "IGW",  "trim(USER_NAME)"),
        # HTHP 的 ACCOUNTNUMBER 是 base64 编码
        ("s_hthp", "HTHP", "trim(from_base64(ACCOUNTNUMBER)::VARCHAR)"),
    ]
    print("=== step1: 各文件单独提取 ===")
    for view, name, keyexpr in steps:
        t = tb[name]
        cols = ", ".join(f"ANY_VALUE({c}) AS {c}" for c in t["features"])
        t0 = time.time()
        con.execute(f"""CREATE TABLE {view} AS
            SELECT k AS USER_NAME, {cols} FROM (
              SELECT {keyexpr} AS k, {', '.join(t['features'])}
              FROM {reader(t)}
            ) WHERE k IS NOT NULL AND k <> '' {filt}
            GROUP BY k""")
        n = con.execute(f"SELECT COUNT(*) FROM {view}").fetchone()[0]
        print(f"  {name:8s} -> {view:8s} {len(t['features']):2d} 个特征, "
              f"{n:>9,} 个账号  ({time.time()-t0:.1f}s)")

    # 画像: 7 个标志位由原始列 TRY_CAST>0 构造
    # key 是 column005 (hgu_wb_account), 不是 column000 (那是设备ID)
    t = tb["PROFILE"]
    pkey = spec["join_key"]["PROFILE"]
    raw = [c.replace("prof_", "") for c in PROF]
    flag = spec["profile_flag_rule"]["expr"].replace("t3.", "")
    t0 = time.time()
    con.execute(f"""CREATE TABLE s_prof AS
        SELECT k AS USER_NAME,
               {', '.join(f'MAX({flag.replace("{col}", r)}) AS {p}'
                          for r, p in zip(raw, PROF))}
        FROM (SELECT trim({pkey}) AS k, {', '.join(raw)} FROM {reader(t)})
        WHERE k IS NOT NULL AND k <> '' {filt}
        GROUP BY k""")
    n = con.execute("SELECT COUNT(*) FROM s_prof").fetchone()[0]
    print(f"  {'PROFILE':8s} -> {'s_prof':8s} {len(PROF):2d} 个标志位, "
          f"{n:>9,} 个账号  ({time.time()-t0:.1f}s)  key={pkey}")
    if n == 0:
        sys.exit(f"[错误] 画像表用 {pkey} 匹配到 0 个账号, join key 可能不对")

    # ================ step2: 按用户 join ================
    # 每张表的列互不重名, 直接 USING(USER_NAME) 即可
    print("\n=== step2: 按 USER_NAME join ===")
    limit = f"LIMIT {args.limit}" if args.limit else ""
    t0 = time.time()
    con.execute(f"""CREATE TABLE joined AS
        SELECT t0.USER_NAME,
               {', '.join(main_feats)},
               {', '.join(f'coalesce({c}, 0) AS {c}' for c in PROF)},
               CASE WHEN t3.USER_NAME IS NULL THEN 0 ELSE 1 END AS profile_hit
        FROM s_sdev t0
        INNER JOIN s_igw  t1 USING (USER_NAME)
        INNER JOIN s_hthp t2 USING (USER_NAME)
        LEFT  JOIN s_prof t3 USING (USER_NAME)
        {limit}""")
    n = con.execute("SELECT COUNT(*) FROM joined").fetchone()[0]
    print(f"  SDEV ∩ IGW ∩ HTHP  (+画像 LEFT JOIN) = {n:,} 行  ({time.time()-t0:.1f}s)")
    if n == 0:
        sys.exit("[错误] join 结果为空")

    con.execute(f"COPY joined TO '{args.out}' (FORMAT PARQUET, COMPRESSION ZSTD)")
    print(f"  已写出 -> {args.out}")

    # ================ step3: 校验 ================
    print("\n=== step3: 校验 ===")
    con.execute(f"CREATE VIEW chk AS SELECT * FROM read_parquet('{args.out}')")
    cols = [r[0] for r in con.execute("DESCRIBE chk").fetchall()]
    expect = ["USER_NAME"] + main_feats + PROF + ["profile_hit"]
    if cols != expect:
        sys.exit(f"[错误] 列不符\n  实际 {len(cols)}: {cols}\n  预期 {len(expect)}: {expect}")
    print(f"  列数 {len(cols)} = 1(key) + 33(特征) + 1(profile_hit), 顺序与 feature_order 一致  OK")
    # 确认没有 _1/_2 后缀残留
    bad = [c for c in cols if c.endswith(("_1", "_2"))]
    if bad:
        sys.exit(f"[错误] 出现重名后缀列: {bad}")
    print("  无 _1/_2 后缀列  OK")

    r = con.execute("SELECT COUNT(*), COUNT(DISTINCT USER_NAME), SUM(profile_hit) FROM chk").fetchone()
    if r[0] != r[1]:
        sys.exit(f"[错误] 账号不唯一: {r[0]:,} 行 / {r[1]:,} 账号")
    print(f"  {r[0]:,} 行, 账号唯一  OK")
    print(f"  画像命中 {r[2]:,} ({r[2]/r[0]:.2%})")

    import pandas as pd
    pd.set_option("display.max_rows", 60)
    print("\n=== 33 个特征的非空率 ===")
    rows = [(f, alloc[f], (k := con.execute(f'SELECT COUNT("{f}") FROM chk').fetchone()[0]),
             f"{k/r[0]:.1%}") for f in main_feats]
    print(pd.DataFrame(rows, columns=["feature", "来源文件", "非空", "非空率"]).to_string(index=False))
    print("\n  画像标志位触发数:")
    for c in PROF:
        k = int(con.execute(f'SELECT SUM("{c}") FROM chk').fetchone()[0] or 0)
        print(f"    {c}: {k:>8,} ({k/r[0]:.2%}){'   <- 全为 0' if k == 0 else ''}")

    files = sorted(LABEL_DIR.glob("*/*_按账号去重.csv"))
    if files:
        print("\n=== 与标签的可关联性 ===")
        tp = tn = 0
        for fp in files:
            m = con.execute(f"SELECT COUNT(*) FROM read_csv_auto('{fp}')").fetchone()[0]
            ov = con.execute(f"""SELECT COUNT(*) FROM chk c JOIN
                (SELECT trim(宽带账号) acct FROM read_csv_auto('{fp}')) b
                ON c.USER_NAME = b.acct""").fetchone()[0]
            tag = fp.parent.name
            if tag == "bad":
                tp += ov
            else:
                tn += ov
            print(f"  [{tag:4s}] {fp.name:44s} {m:6,} -> {ov:6,} ({ov/m:.1%})")
        print(f"\n  正样本(bad) {tp:,}   负样本(good) {tn:,}   "
              f"正负比 1 : {tn/max(tp,1):.1f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
