#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""离群值/哨兵清洗: ts_pair_*.parquet -> ts_pair_*_clean.parquet

三类处理(规则作用于 in_/out_ 两侧, 规则文件落盘 clean_rules.json 可追溯):
  1. 全列: inf/-inf -> NULL (TRY_CAST 溢出产物)
  2. 物理上限: SUBDEVICEMAXTXRATE/RXRATE > 1e7 (10 Gbps) -> NULL
     依据: 两列 p99.9 为 9.2e5/4.7e6, 但 p99.99 跳到 1.3e9/2.1e9, max=inf ——
     顶部 0.01% 是采集垃圾带, 与真实速率断裂三个数量级
  3. 百分比越界: CPURATE/RAMRATE > 100 -> NULL
  4. 哨兵值: DISCONN_MORE_CNT = -1 -> NULL
     依据: p50 与 p99 均为 -1, 即 99% 行是"未采集"哨兵, 0 才是"无超额掉线"

不动: USOFF_UR_CNT/DISCONN_CNT 的重尾(最大 ~2400, 真实重度掉线用户, 是预测信号);
PONRXPOWER 等无越界列。
"""
import json
import time
from pathlib import Path

import duckdb
from loguru import logger

BASE = Path("/workspace/timeserires_predict")
OUT = BASE / "ts_out"
SPEC = json.loads((BASE / "timeseries_feature.json").read_text(encoding="utf-8"))
FEATS = SPEC["numeric_cols"] + SPEC["profile_flag_cols"]
PAIRS = ["ts_pair_20260727_20260728", "ts_pair_20260728_20260729"]

RULES = {
    "SUBDEVICEMAXTXRATE": "> 1e7",
    "SUBDEVICEMAXRXRATE": "> 1e7",
    "CPURATE": "> 100",
    "RAMRATE": "> 100",
    "DISCONN_MORE_CNT": "= -1",
}

(OUT / "clean_rules.json").write_text(
    json.dumps({**RULES, "_global": "inf/-inf -> NULL (all numeric cols)",
                "_说明": "不满足规则的值置 NULL; X 输入侧 XGBoost 原生容忍, "
                         "目标侧由训练脚本的逐目标非空掩码排除"},
               ensure_ascii=False, indent=2), encoding="utf-8")

con = duckdb.connect()
con.execute("PRAGMA threads=16")


def expr(c: str, prefix: str) -> str:
    col = f'"{prefix}{c}"'
    cond = f"NOT isfinite({col})"
    if c in RULES:
        cond += f" OR {col} {RULES[c]}"
    return f"CASE WHEN {cond} THEN NULL ELSE {col} END AS {prefix}{c}"


for pair in PAIRS:
    t0 = time.time()
    src = OUT / f"{pair}.parquet"
    dst = OUT / f"{pair}_clean.parquet"
    cols = ", ".join(
        expr(c, p) for p in ("in_", "out_") for c in FEATS)
    con.execute(f"""COPY (SELECT USER_NAME, {cols}
                    FROM read_parquet('{src}'))
                   TO '{dst}' (FORMAT PARQUET, COMPRESSION ZSTD)""")

    # 清洗量报告: 每条规则命中的行数(in_/out_ 合计, 两前缀相加)
    hits = {c: 0 for c in RULES}
    inf_total = 0
    for c in RULES:
        r = con.execute(f"""SELECT
            COUNT(*) FILTER (WHERE NOT isfinite("in_{c}") OR "in_{c}" {RULES[c]}) +
            COUNT(*) FILTER (WHERE NOT isfinite("out_{c}") OR "out_{c}" {RULES[c]})
            FROM read_parquet('{src}')""").fetchone()[0]
        hits[c] = r
    inf_total = con.execute(f"""SELECT
        {', '.join(f'COUNT(*) FILTER (WHERE NOT isfinite("in_{c}")) + COUNT(*) FILTER (WHERE NOT isfinite("out_{c}"))' for c in FEATS)}
        FROM read_parquet('{src}')""").fetchone()
    logger.info(f"{pair}: 清洗完成 {time.time()-t0:.1f}s, 规则命中(in_+out_): "
                + ", ".join(f"{c}={n:,}" for c, n in hits.items())
                + f"; inf 值总计 {sum(inf_total):,} -> {dst.name} "
                f"{dst.stat().st_size/1e6:,.1f} MB")

logger.info("清洗完成")
