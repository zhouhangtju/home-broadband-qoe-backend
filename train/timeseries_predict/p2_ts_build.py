#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""时序数据集构建: 相邻两日宽表按 USER_NAME 配对。

对 (0727, 0728) 与 (0728, 0729) 各产出一份 parquet:
  USER_NAME + in_<特征>(前一日, 29 列) + out_<特征>(后一日, 29 列)
特征清单读 timeseries_feature.json, 全部 TRY_CAST 为 DOUBLE
(宽表里存的是 VARCHAR; CAST 失败的脏值成为 NULL, XGBoost 原生容忍)。
画像标志在 p1 已物化为 0/1, 不会产生 NULL。
"""
import json
import time
from pathlib import Path

import duckdb
from loguru import logger

BASE = Path("/workspace/timeserires_predict")
SPEC = json.loads((BASE / "timeseries_feature.json").read_text(encoding="utf-8"))
FEATS = SPEC["numeric_cols"] + SPEC["profile_flag_cols"]
PAIRS = [("20260727", "20260728"), ("20260728", "20260729")]
OUT = BASE / "ts_out"
OUT.mkdir(exist_ok=True)

con = duckdb.connect()
con.execute("PRAGMA threads=16")
con.execute("PRAGMA preserve_insertion_order=false")


def sel(tbl: str, prefix: str) -> str:
    return ", ".join(
        f'TRY_CAST({tbl}."{c}" AS DOUBLE) AS {prefix}{c}' for c in FEATS)


for a, b in PAIRS:
    t0 = time.time()
    fa, fb = BASE / "p1_out" / f"p1_wide_{a}.parquet", BASE / "p1_out" / f"p1_wide_{b}.parquet"
    na = con.execute(f"SELECT COUNT(*) FROM read_parquet('{fa}')").fetchone()[0]
    nb = con.execute(f"SELECT COUNT(*) FROM read_parquet('{fb}')").fetchone()[0]
    join_q = f"""SELECT a.USER_NAME, {sel('a', 'in_')}, {sel('b', 'out_')}
                 FROM read_parquet('{fa}') a
                 JOIN read_parquet('{fb}') b USING (USER_NAME)"""
    nj = con.execute(f"SELECT COUNT(*) FROM ({join_q})").fetchone()[0]
    dst = OUT / f"ts_pair_{a}_{b}.parquet"
    con.execute(f"COPY ({join_q}) TO '{dst}' (FORMAT PARQUET, COMPRESSION ZSTD)")
    logger.info(
        f"配对 {a}->{b}: {na:,} ∩ {nb:,} -> 关联上 {nj:,} 用户 "
        f"({nj / min(na, nb):.2%} of 较小侧), {dst.name} "
        f"{dst.stat().st_size / 1e6:,.1f} MB, {time.time() - t0:.1f}s")

logger.info("时序配对数据集构建完成")
