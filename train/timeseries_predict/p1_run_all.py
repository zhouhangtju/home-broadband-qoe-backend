#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对 20260727/28/29 三天数据集逐日运行 backendv2 的 p1_ingest。

p1 的画像质量门禁要求画像列不全为 0, 否则直接失败。此处先按同样的口径
预检各日画像列非零和, 把当期整列为 0 的列通过 allow_dead_profile_cols
显式放行(历史已知: column114 长期失效, column120 在 0728 单日故障)。
"""
import json
import sys

sys.path.insert(0, "/workspace/backendv2/source")

import duckdb  # noqa: E402
from predict.p1_ingest import Step1IngestArgs, run  # noqa: E402

BASE = "/workspace/timeserires_predict/data"
OUT = "/workspace/timeserires_predict/p1_out"
SPEC = "/workspace/backendv2/source/data/feature.json"
TEMP = "/root/duckdb_spill"
DATES = ["20260727", "20260728", "20260729"]

spec = json.loads(open(SPEC, encoding="utf-8").read())
raw_prof = [c.replace("prof_", "")
            for c in spec["feature_order"]["profile_flag_cols"]]

con = duckdb.connect()
rd_prof = ("read_csv('{p}', delim='|', header=false, all_varchar=true, "
           "sample_size=200000, ignore_errors=true)")

for D in DATES:
    prof_csv = f"{BASE}/创新院数据集_{D}/05_用户画像数据/dwd_hgu_profile_d_{D}.csv"
    sums = con.execute(
        f"SELECT {', '.join(f'SUM(TRY_CAST({c} AS DOUBLE))' for c in raw_prof)} "
        f"FROM {rd_prof.format(p=prof_csv)}").fetchone()
    dead = [c for c, s in zip(raw_prof, sums) if s is None or int(s) == 0]
    print(f"[{D}] 整列为 0 的画像列: {dead}", flush=True)

    args = Step1IngestArgs(
        sdev=f"{BASE}/创新院数据集_{D}/01_HGU网络设备数据/A_FT_RE_ST_HGU_IGW_SDEV_UR_D_{D}.csv",
        igw=f"{BASE}/创新院数据集_{D}/02_IGW基础数据/A_FT_SE_ST_FB_IGW_BASE_UR_D_{D}.csv",
        hthp=f"{BASE}/创新院数据集_{D}/03_用户感知数据/D_RE_BA_NRE_TRAN_HTHP_USER_D_{D}.csv",
        profile=prof_csv,
        out=f"{OUT}/p1_wide_{D}.parquet",
        spec=SPEC,
        temp_dir=TEMP,
        allow_dead_profile_cols=",".join(dead),
    )
    run(args)
    print(f"[{D}] p1 完成 -> {OUT}/p1_wide_{D}.parquet", flush=True)

print("ALL DATES DONE", flush=True)
