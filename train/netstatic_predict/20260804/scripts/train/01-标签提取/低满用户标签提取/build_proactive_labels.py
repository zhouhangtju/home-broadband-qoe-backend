#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
从投诉工单数据提取"主动服务"类网络质差用户, 作为正样本补充。

数据: D_OM_BA_WR_ORDER_INFO_MONTH_H_20260724.csv (100,258 行, 221 列)

两类 (均为 ORDERACTIONTYPE='主动服务', 与用户主动投诉性质不同):

  A. 满意度修复 -> 上网质量低满     7,703 人
     BUSINESSTYPE='满意度修复' AND TITLE LIKE '%上网质量%'
     运营商依据满意度调查结果派单修复的用户。
     细分: 地市个性化外呼->上网质量及装维服务低满 5,892
           地市个性化外呼->上网质量低满         1,700
           省内CATI->上网质量低满                 79
           语音质检低满->上网质量及装维服务低满      31
           装维随访->上网质量低满                  1

  B. 网络质差整治                   8,305 人
     BUSINESSTYPE='网络质差整治'
     系统主动探测网络指标差后派单整治的用户。
     细分: 第三方老旧路由器      3,304
           端口速率协商不一致调优 2,605
           频繁中断整治         1,221
           家庭内网质差           675
           接收光功率整治         529
           其他                   34

输出各自独立文件, 保留 label_source 以便训练时按来源分组评估 AUC ——
这两类与 33 个网络特征同源(端口协商->PORT_SPEED, 光功率->PONRXPOWER,
老旧路由器->MANUFACTURER/MODEL), 分组报告可以看出 AUC 提升来自哪里。

输出: labels/bad/工单_满意度修复_上网质量低满_按账号去重.csv
      labels/bad/工单_网络质差整治_按账号去重.csv
"""
import sys
from pathlib import Path

import duckdb

SRC_FP = ("/workspace/创新院数据集/标签数据/投诉工单数据/"
          "D_OM_BA_WR_ORDER_INFO_MONTH_H_20260724.csv")
OUT_DIR = Path("/workspace/20260804/labels/bad")

TASKS = [
    {
        "name": "工单_满意度修复_上网质量低满",
        "where": "BUSINESSTYPE = '满意度修复' AND TITLE LIKE '%上网质量%'",
        "detail": "replace(TITLE, '主动服务->满意度修复->', '')",
    },
    {
        "name": "工单_网络质差整治",
        "where": "BUSINESSTYPE = '网络质差整治'",
        "detail": "replace(TITLE, '主动服务->网络质差整治->', '')",
    },
]


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.execute("PRAGMA temp_directory='/root/duckdb_spill'")
    # 221 列混合类型 -> all_varchar; CUSTOMERACCOUNT 存在前导空格 -> trim
    con.execute(f"""CREATE VIEW wo AS SELECT *, trim(CUSTOMERACCOUNT) AS acct
        FROM read_csv_auto('{SRC_FP}', all_varchar=true, nullstr='\\N')""")
    print(f"工单总行数: {con.execute('SELECT COUNT(*) FROM wo').fetchone()[0]:,}\n")

    for t in TASKS:
        out = OUT_DIR / f"{t['name']}_按账号去重.csv"
        con.execute(f"""CREATE OR REPLACE VIEW cand AS SELECT
            acct, {t['detail']} AS 细分,
            ORDERID, CREATETIME, FINISHTIME, REGION, COUNTY,
            CURSTATENAME, ORDERACTIONTYPE
          FROM wo WHERE {t['where']} AND acct IS NOT NULL AND acct <> ''""")

        r = con.execute("""SELECT COUNT(*), COUNT(DISTINCT ORDERID),
            COUNT(DISTINCT acct) FROM cand""").fetchone()
        print(f"=== {t['name']} ===")
        print(f"  {r[0]:,} 行  {r[1]:,} 工单  {r[2]:,} 账号")
        print(con.execute("""SELECT ORDERACTIONTYPE 工单动作类型, COUNT(*) 行数
            FROM cand GROUP BY 1 ORDER BY 2 DESC""").df().to_string(index=False))
        print(con.execute("""SELECT 细分, COUNT(DISTINCT acct) 账号数 FROM cand
            GROUP BY 1 ORDER BY 2 DESC""").df().to_string(index=False))

        con.execute(f"""COPY (
            SELECT acct AS 宽带账号,
                   COUNT(DISTINCT ORDERID) AS 工单数,
                   string_agg(DISTINCT 细分, '/') AS 细分,
                   ANY_VALUE(ORDERACTIONTYPE) AS 工单动作类型,
                   ANY_VALUE(REGION) AS 地市, ANY_VALUE(COUNTY) AS 区县,
                   MIN(CREATETIME) AS 最早工单时间, MAX(CREATETIME) AS 最晚工单时间,
                   CASE WHEN regexp_matches(acct, '^1[3-9][0-9]{{9}}$')
                        THEN '手机号(非宽带账号)' ELSE '' END AS 账号异常
            FROM cand GROUP BY 1 ORDER BY 2 DESC, 1
          ) TO '{out}' (HEADER, DELIMITER ',')""")
        print(f"  -> {out.name}\n")

    # 汇总: 所有 bad 标签的并集与两两重叠
    print("=== labels/bad 汇总 ===")
    files = sorted(OUT_DIR.glob("*_按账号去重.csv"))
    for fp in files:
        n = con.execute(f"SELECT COUNT(*) FROM read_csv_auto('{fp}')").fetchone()[0]
        print(f"  {n:>6,}  {fp.name}")
    union = " UNION ".join(
        f"SELECT trim(宽带账号) a FROM read_csv_auto('{fp}')" for fp in files)
    tot = con.execute(f"SELECT COUNT(*) FROM ({union})").fetchone()[0]
    print(f"  {tot:>6,}  <- 并集(去重)")

    print("\n=== 两两重叠 ===")
    for i, a in enumerate(files):
        for b in files[i + 1:]:
            ov = con.execute(f"""SELECT COUNT(*) FROM
                (SELECT trim(宽带账号) x FROM read_csv_auto('{a}')) p
                JOIN (SELECT trim(宽带账号) x FROM read_csv_auto('{b}')) q USING(x)""").fetchone()[0]
            if ov:
                print(f"  {ov:>5,}  {a.name.replace('_按账号去重.csv','')} ∩ "
                      f"{b.name.replace('_按账号去重.csv','')}")

    print("\n[提醒] 正样本已变更, 必须重跑 good_lable_exctract/build_good_labels.py "
          "以重建正负互斥")
    return 0


if __name__ == "__main__":
    sys.exit(main())
