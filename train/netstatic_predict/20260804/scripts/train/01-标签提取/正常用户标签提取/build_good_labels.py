#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
从用户回访数据提取"网络满意度高分"用户, 作为负样本(good)。

数据: DW_FC_GEUA_GEBA_REVISIT_2026072{3,4,5,6}.csv  42,797 行 / 36,198 账号
口径: SATIS_SOURCE = '地市个性化外呼' AND NET_SATIS BETWEEN 8 AND 10

为什么只用"地市个性化外呼":
  四个来源里只有它的 NET_SATIS 有真实方差, 其余三个是固定填充值, 不能当负样本。
  实测证据:
    装维随访          27,256 行 -> 11 个地市每一个的最低分都是 10, 无一例外;
                                 1,256 个装维人员各自的"不同分值数"全部 = 1;
                                 22 个账号装维随访记 10 分, 但外呼时打了 <5 分;
                                 155 个重叠账号的外呼分 74% 落在 5-6 分, 仅 14% 在 8-10。
                                 => NET_SATIS 是流程填充值, 不是用户评分。
    低满修复              64 行 -> 全 10 分, 且是低满修复后的复评, 有偏。
    集团上网质量用后即评  1,510 行 -> 1,497/1,510 是 10 分, 接近饱和, 区分度低。
    地市个性化外呼     13,967 行 -> 1-10 完整分布, 低分 939 条。 <-- 唯一可用

为什么丢弃 5-7 分 (2,115 账号):
  中段语义模糊(用户既未明确不满也未明确满意), 让正负两端分开可使决策边界更干净。
  如需纳入, 去掉 --with-mid 的过滤即可。

输出: /workspace/20260804/labels/good/用户回访_网络满意度8to10分_按账号去重.csv
"""
import sys
from pathlib import Path
import duckdb

SRC_GLOB = ("/workspace/创新院数据集/标签数据/用户回访数据/"
            "DW_FC_GEUA_GEBA_REVISIT_*.csv")
SOURCE = "地市个性化外呼"
OUT_DIR = Path("/workspace/20260804/labels/good")
OUT_DEDUP = OUT_DIR / "用户回访_网络满意度8to10分_按账号去重.csv"
BAD_DIR = Path("/workspace/20260804/labels/bad")


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.execute("PRAGMA temp_directory='/root/duckdb_spill'")
    con.execute(f"""CREATE VIEW rv AS SELECT *, trim(ACCOUNTID) AS acct,
        TRY_CAST(NET_SATIS AS INT) AS net
        FROM read_csv_auto('{SRC_GLOB}', union_by_name=true,
                           all_varchar=true, nullstr='\\N')""")

    print(f"回访总行数: {con.execute('SELECT COUNT(*) FROM rv').fetchone()[0]:,}")
    print(f"只用来源  : {SOURCE}\n")
    print("=== 各来源方差对比 (说明为何只用地市个性化外呼) ===")
    print(con.execute("""SELECT SATIS_SOURCE 来源, COUNT(*) 行数,
        COUNT(DISTINCT net) 不同分值数, MIN(net) 最低, MAX(net) 最高,
        COUNT(*) FILTER (WHERE net = 10) 满分,
        round(100.0 * COUNT(*) FILTER (WHERE net = 10) / COUNT(*), 1) "满分%"
      FROM rv GROUP BY 1 ORDER BY 2 DESC""").df().to_string(index=False))

    con.execute(f"CREATE VIEW src AS SELECT * FROM rv WHERE SATIS_SOURCE = '{SOURCE}'")
    print(f"\n=== {SOURCE} 的分值分布 ===")
    print(con.execute("""SELECT net 分值, COUNT(*) 行数, COUNT(DISTINCT acct) 账号数,
        CASE WHEN net BETWEEN 1 AND 4 THEN '正样本(bad)'
             WHEN net BETWEEN 5 AND 7 THEN '丢弃(中段)'
             WHEN net BETWEEN 8 AND 10 THEN '负样本(good)' END AS 用途
      FROM src WHERE net IS NOT NULL GROUP BY 1 ORDER BY 1""").df().to_string(index=False))

    # 高分账号; 排除任一次打过 <=7 分的账号 (同一账号多次回访分数可能不一致)
    con.execute("""CREATE VIEW good_raw AS SELECT * FROM src g
        WHERE g.net BETWEEN 8 AND 10 AND g.acct IS NOT NULL AND g.acct <> ''
          AND NOT EXISTS (SELECT 1 FROM rv b
                          WHERE b.acct = g.acct AND b.net IS NOT NULL AND b.net <= 7)""")

    # 再排除已出现在任一正样本(bad)里的账号 —— 正负样本必须互斥。
    # 实测有 1 例: jhdya58954724 在 0724 14:00 打 8 分, 3 小时后 17:21 投诉网速卡顿。
    # 高分与投诉并存时以投诉为准(投诉是更强的不满信号), 故从负样本剔除。
    bad_files = sorted(BAD_DIR.glob("*_按账号去重.csv")) if BAD_DIR.exists() else []
    if bad_files:
        union = " UNION ".join(
            f"SELECT 宽带账号 AS acct FROM read_csv_auto('{fp}')" for fp in bad_files)
        con.execute(f"CREATE VIEW bad_all AS {union}")
        con.execute("""CREATE VIEW good AS SELECT * FROM good_raw
            WHERE acct NOT IN (SELECT acct FROM bad_all)""")
    else:
        con.execute("CREATE VIEW bad_all AS SELECT NULL AS acct WHERE false")
        con.execute("CREATE VIEW good AS SELECT * FROM good_raw")

    n_hi = con.execute("""SELECT COUNT(DISTINCT acct) FROM src
        WHERE net BETWEEN 8 AND 10 AND acct IS NOT NULL AND acct <> ''""").fetchone()[0]
    n_raw = con.execute("SELECT COUNT(DISTINCT acct) FROM good_raw").fetchone()[0]
    n_ok = con.execute("SELECT COUNT(DISTINCT acct) FROM good").fetchone()[0]
    print(f"\n8-10 分账号             : {n_hi:,}")
    print(f"排除曾打过<=7分的账号后  : {n_raw:,}   (剔除 {n_hi - n_raw:,} 个评分前后矛盾)")
    print(f"排除与正样本重叠的账号后 : {n_ok:,}   (剔除 {n_raw - n_ok:,} 个高分但有投诉)")

    con.execute(f"""COPY (
        SELECT acct AS 宽带账号,
               MIN(net) AS 最低网络满意度分,
               MAX(net) AS 最高网络满意度分,
               COUNT(*) AS 回访记录数,
               MIN(TRY_CAST(SERVICE_SATIS AS INT)) AS 最低服务满意度分,
               ANY_VALUE(SATIS_SOURCE) AS 满意度来源,
               ANY_VALUE(AREA_NAME) AS 地市, ANY_VALUE(CITY_NAME) AS 区县,
               MIN(SURVEY_TIME) AS 最早调查时间, MAX(SURVEY_TIME) AS 最晚调查时间
        FROM good GROUP BY 1 ORDER BY 最低网络满意度分 DESC, 宽带账号
      ) TO '{OUT_DEDUP}' (HEADER, DELIMITER ',')""")
    print(f"\n输出: {n_ok:,} 账号 -> {OUT_DEDUP}")

    print("\n=== 负样本分值构成 ===")
    print(con.execute("""SELECT MIN(net) 最低分, COUNT(*) 账号数 FROM good
        GROUP BY acct""").df().groupby("最低分").sum().to_string())

    # 与正样本互斥性检查
    print("\n=== 与正样本(bad)互斥性检查 (必须全为 0) ===")
    total_bad = set()
    for fp in bad_files:
        ov = con.execute(f"""SELECT COUNT(*) FROM (SELECT DISTINCT acct FROM good) g
            JOIN (SELECT 宽带账号 acct FROM read_csv_auto('{fp}')) b USING (acct)""").fetchone()[0]
        m = con.execute(f"SELECT COUNT(*) FROM read_csv_auto('{fp}')").fetchone()[0]
        print(f"  {fp.name:40s} ({m:5,} 人): 重叠 {ov:4,}  {'OK' if ov == 0 else '!! 冲突'}")
        for r in con.execute(f"SELECT 宽带账号 FROM read_csv_auto('{fp}')").fetchall():
            total_bad.add(r[0])
    print(f"\n  正样本并集: {len(total_bad):,}   负样本: {n_ok:,}   "
          f"正负比 1 : {n_ok/max(len(total_bad),1):.1f}")

    print("\n=== 地市分布 ===")
    print(con.execute("""SELECT AREA_NAME 地市, COUNT(DISTINCT acct) 账号数 FROM good
        GROUP BY 1 ORDER BY 2 DESC""").df().to_string(index=False))

    feat = ("/workspace/创新院数据集/训练数据/01_HGU网络设备数据/"
            "A_FT_RE_ST_HGU_IGW_SDEV_UR_D_2026071*.csv")
    con.execute(f"""CREATE VIEW featu AS SELECT DISTINCT USER_NAME FROM
        read_csv_auto('{feat}', union_by_name=true, all_varchar=true, ignore_errors=true)""")
    q = con.execute("""SELECT COUNT(DISTINCT g.acct), COUNT(DISTINCT f.USER_NAME)
        FROM (SELECT DISTINCT acct FROM good) g
        LEFT JOIN featu f ON g.acct = f.USER_NAME""").fetchone()
    print(f"\n可关联训练特征表(SDEV 0718/0719/0721): {q[1]:,} / {q[0]:,} ({q[1]/max(q[0],1):.1%})")


if __name__ == "__main__":
    sys.exit(main())
