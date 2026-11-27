#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
从用户回访数据提取"网络满意度 < 5 分"的用户。
这是唯一口径纯粹的**用户主观**上网满意度标签源。

数据: DW_FC_GEUA_GEBA_REVISIT_2026072{3,4,5,6}.csv  42,797 行 / 36,198 账号
字段: NET_SATIS = 网络满意度评分 (1-10)

口径: TRY_CAST(NET_SATIS AS INT) < 5   (与既有 网络不满意用户_lt5分 一致, 实测分值 1-4)

重要发现 (已实测):
  1. 四个 SATIS_SOURCE 里只有"地市个性化外呼"存在低分, 其余三个几乎全是 10 分:
       地市个性化外呼      13,967 行  <5分 939   分布 1-10 完整
       装维随访           27,256 行  <5分   0   **全部 10 分, 无一例外**
       集团上网质量用后即评   1,510 行  <5分   0   1,497/1,510 是 10 分
       低满修复              64 行  <5分   0   全部 10 分
     => 装维随访(占 64%)的 NET_SATIS 无区分度, 不能当负样本用: 它不代表"满意",
        只代表"没测到"。低满修复全 10 分同理(修复后复评)。
  2. 163 个账号多次回访且分数不一致, 典型是 "1分(地市个性化外呼) + 10分(低满修复)"
     —— 先打低分, 修复后复评 10 分。去重取 MIN 会保留低分。

输出: 用户回访_网络满意度lt5分.csv           (明细)
      用户回访_网络满意度lt5分_按账号去重.csv  (标签用)
"""
import sys
from pathlib import Path
import duckdb

SRC_GLOB = ("/workspace/创新院数据集/标签数据/用户回访数据/"
            "DW_FC_GEUA_GEBA_REVISIT_*.csv")
OUT_DIR = Path("/workspace/20260804/labels/bad")
OUT_FP = OUT_DIR / "用户回访_网络满意度lt5分.csv"
OUT_DEDUP = OUT_DIR / "用户回访_网络满意度lt5分_按账号去重.csv"


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.execute("PRAGMA temp_directory='/root/duckdb_spill'")
    con.execute(f"""CREATE VIEW rv AS SELECT *, trim(ACCOUNTID) AS acct
        FROM read_csv_auto('{SRC_GLOB}', union_by_name=true,
                           all_varchar=true, nullstr='\\N')""")

    n = con.execute("SELECT COUNT(*) FROM rv").fetchone()[0]
    u = con.execute("SELECT COUNT(DISTINCT acct) FROM rv").fetchone()[0]
    print(f"回访总行数: {n:,}  去重账号: {u:,}\n")

    print("=== 各来源的 NET_SATIS 分布 (关键: 只有地市个性化外呼有区分度) ===")
    print(con.execute("""SELECT SATIS_SOURCE 满意度来源, COUNT(*) 行数,
        COUNT(*) FILTER (WHERE TRY_CAST(NET_SATIS AS INT) BETWEEN 1 AND 4) "低分<5",
        COUNT(*) FILTER (WHERE TRY_CAST(NET_SATIS AS INT) BETWEEN 5 AND 7) "中5-7",
        COUNT(*) FILTER (WHERE TRY_CAST(NET_SATIS AS INT) BETWEEN 8 AND 9) "高8-9",
        COUNT(*) FILTER (WHERE TRY_CAST(NET_SATIS AS INT) = 10) "满分10",
        COUNT(*) FILTER (WHERE NET_SATIS IS NULL OR NET_SATIS = '') 空
      FROM rv GROUP BY 1 ORDER BY 2 DESC""").df().to_string(index=False))

    print("\n=== NET_SATIS 全分布 ===")
    print(con.execute("""SELECT TRY_CAST(NET_SATIS AS INT) 分值, COUNT(*) 行数,
        COUNT(DISTINCT acct) 账号数 FROM rv
      WHERE NET_SATIS IS NOT NULL AND NET_SATIS <> ''
      GROUP BY 1 ORDER BY 1""").df().to_string(index=False))

    con.execute("""CREATE VIEW low AS SELECT * FROM rv
        WHERE TRY_CAST(NET_SATIS AS INT) < 5 AND acct IS NOT NULL AND acct <> ''""")

    con.execute(f"""COPY (
        SELECT acct AS 宽带账号,
               TRY_CAST(NET_SATIS AS INT)     AS 网络满意度分,
               TRY_CAST(SERVICE_SATIS AS INT) AS 服务满意度分,
               SATIS_SOURCE AS 满意度来源,
               SURVEY_TIME  AS 调查时间,
               AREA_NAME    AS 地市,
               CITY_NAME    AS 区县,
               YXTICKET     AS 关联工单号,
               USERNAME     AS 服务人员
        FROM low ORDER BY 网络满意度分, 宽带账号
      ) TO '{OUT_FP}' (HEADER, DELIMITER ',')""")

    # 去重取最低分; 同时标注该账号是否还有高分记录(低满修复后复评)
    con.execute(f"""COPY (
        SELECT l.acct AS 宽带账号,
               MIN(TRY_CAST(l.NET_SATIS AS INT)) AS 最低网络满意度分,
               COUNT(*) AS 低分记录数,
               string_agg(DISTINCT l.SATIS_SOURCE, '/') AS 满意度来源,
               ANY_VALUE(l.AREA_NAME) AS 地市, ANY_VALUE(l.CITY_NAME) AS 区县,
               MIN(l.SURVEY_TIME) AS 最早调查时间,
               MAX(l.SURVEY_TIME) AS 最晚调查时间,
               MAX(CASE WHEN r.hi = 1 THEN 1 ELSE 0 END) AS 后续有高分复评
        FROM low l
        LEFT JOIN (SELECT DISTINCT acct, 1 AS hi FROM rv
                   WHERE TRY_CAST(NET_SATIS AS INT) >= 8) r ON l.acct = r.acct
        GROUP BY 1 ORDER BY 2, 1
      ) TO '{OUT_DEDUP}' (HEADER, DELIMITER ',')""")

    r = con.execute("SELECT COUNT(*), COUNT(DISTINCT acct) FROM low").fetchone()
    print(f"\n明细 : {r[0]:,} 行  -> {OUT_FP}")
    print(f"去重 : {r[1]:,} 账号 -> {OUT_DEDUP}")

    print("\n=== 低分构成 ===")
    print(con.execute("""SELECT TRY_CAST(NET_SATIS AS INT) 分值, COUNT(*) 行数,
        COUNT(DISTINCT acct) 账号数 FROM low GROUP BY 1 ORDER BY 1""").df().to_string(index=False))
    print("\n=== 调查日期分布 ===")
    print(con.execute("""SELECT substr(SURVEY_TIME,1,8) 日期, COUNT(*) 行数,
        COUNT(DISTINCT acct) 账号数 FROM low GROUP BY 1 ORDER BY 1""").df().to_string(index=False))
    nh = con.execute("""SELECT COUNT(DISTINCT l.acct) FROM low l
        JOIN (SELECT DISTINCT acct FROM rv WHERE TRY_CAST(NET_SATIS AS INT)>=8) h
          ON l.acct = h.acct""").fetchone()[0]
    print(f"\n其中 {nh} 个账号后续有 >=8 分复评记录 (低满修复后回访), 已在'后续有高分复评'列标注")

    print("\n=== 与其他标签重叠 ===")
    for name, fp in [
        ("网络不满意用户_lt5分_按账号去重", "/workspace/创新院数据集/标签数据/网络不满意用户_lt5分_按账号去重.csv"),
        ("网络质量投诉用户_按账号去重", "/workspace/创新院数据集/标签数据/网络质量投诉用户_按账号去重.csv"),
        ("工单_网络质量差_按账号去重", str(OUT_DIR / "工单_网络质量差_按账号去重.csv")),
        ("外呼_上网质量lt5分_按账号去重", str(OUT_DIR / "外呼_上网质量lt5分_按账号去重.csv")),
    ]:
        if not Path(fp).exists():
            continue
        ov = con.execute(f"""SELECT COUNT(*) FROM (SELECT DISTINCT acct FROM low) a
            JOIN (SELECT 宽带账号 acct FROM read_csv_auto('{fp}')) b USING (acct)""").fetchone()[0]
        m = con.execute(f"SELECT COUNT(DISTINCT 宽带账号) FROM read_csv_auto('{fp}')").fetchone()[0]
        print(f"  {name:32s} ({m:5,} 人): 重叠 {ov:4,}  本表新增 {r[1]-ov:,}")

    feat = ("/workspace/创新院数据集/训练数据/01_HGU网络设备数据/"
            "A_FT_RE_ST_HGU_IGW_SDEV_UR_D_2026071*.csv")
    con.execute(f"""CREATE VIEW featu AS SELECT DISTINCT USER_NAME FROM
        read_csv_auto('{feat}', union_by_name=true, all_varchar=true, ignore_errors=true)""")
    q = con.execute("""SELECT COUNT(DISTINCT l.acct), COUNT(DISTINCT f.USER_NAME)
        FROM (SELECT DISTINCT acct FROM low) l
        LEFT JOIN featu f ON l.acct = f.USER_NAME""").fetchone()
    print(f"\n可关联训练特征表(SDEV 0718/0719/0721): {q[1]:,} / {q[0]:,} ({q[1]/max(q[0],1):.1%})")


if __name__ == "__main__":
    sys.exit(main())
