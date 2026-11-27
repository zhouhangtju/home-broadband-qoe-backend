#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
从投诉工单数据提取"用户投诉网络质量差"的用户 (目标: 预测上网满意度)。

数据: D_OM_BA_WR_ORDER_INFO_MONTH_H_20260724.csv (100,258 行, 221 列)
      注意: README 说仅覆盖 0724 的 14:00-23:59, CREATETIME 实际跨 0611-0724
            但 87% 集中在 0724

只保留【用户主动投诉】, 两类主动服务工单已剔除:

  A. 满意度修复 -> 上网质量低满   【剔除】7,703 人
     ORDERACTIONTYPE='主动服务'。用户已打低分、运营商已派单修复。
     标签本身就来自满意度调查结果 -> 直接泄漏。
     且 69% 的工单时间早于特征窗口, 因果方向也反。

  B. 网络质差整治               【剔除】8,305 人
     ORDERACTIONTYPE='主动服务'。系统探测网络指标差后主动派单, 不是用户投诉。
     且与 33 个网络特征同源(端口协商->PORT_SPEED, 光功率->PONRXPOWER,
     老旧路由器->MANUFACTURER/MODEL), 模型会退化成重新拟合那套探测规则。

  C. 用户投诉-网络体验          【保留】
     BUSINESSTYPE 是 '->' 分隔的投诉分类路径, 含 '网络体验' 环节。
     来源: 客户投诉(新) / 网络协调单  —— 均为用户主动发起。
     现象取剥掉尾部 '->全局流转' 后的最后一段。
     已排除硬故障与非宽带现象, 见 EXCLUDE_PHEN。

输出: /workspace/20260804/labels/bad/工单_投诉网络质量差.csv           (明细)
      /workspace/20260804/labels/bad/工单_投诉网络质量差_按账号去重.csv  (标签用)
"""
import sys
from pathlib import Path
import duckdb

SRC_FP = ("/workspace/创新院数据集/标签数据/投诉工单数据/"
          "D_OM_BA_WR_ORDER_INFO_MONTH_H_20260724.csv")
OUT_DIR = Path("/workspace/20260804/labels/bad")
OUT_FP = OUT_DIR / "工单_投诉网络质量差.csv"
OUT_DEDUP = OUT_DIR / "工单_投诉网络质量差_按账号去重.csv"

# 排除的现象 —— 目标是"上网质量/满意度", 这些不属于
EXCLUDE_PHEN = [
    # 硬故障: 链路完全中断, 是故障而非体验差
    "网络无法连接", "LOS红灯，无法上网", "光猫亮红灯，无法上网", "光猫无法通电",
    # 非宽带: IPTV 机顶盒
    "电视无信号或无法进入主页面", "视频无法播放/播放不流畅", "部分视频无法播放",
    # 非宽带: 政企专线应用层 / 认证配置
    "远程计算机无法响应", "用户名密码错误或无效",
]


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.execute("PRAGMA temp_directory='/root/duckdb_spill'")
    # 221 列混合类型 -> all_varchar; CUSTOMERACCOUNT 存在前导空格 -> trim
    con.execute(f"""CREATE VIEW wo AS SELECT *, trim(CUSTOMERACCOUNT) AS acct
        FROM read_csv_auto('{SRC_FP}', all_varchar=true, nullstr='\\N')""")

    # 现象 = 剥掉尾部重复的 '->全局流转' 后取最后一段
    con.execute("""CREATE VIEW netexp AS SELECT
        acct,
        split_part(BUSINESSTYPE, '->', 1) AS 投诉来源,
        list_extract(str_split(
            regexp_replace(BUSINESSTYPE, '(->全局流转)+$', ''), '->'), -1) AS 投诉现象,
        BUSINESSTYPE AS 投诉分类路径,
        ORDERID, CREATETIME, FINISHTIME, REGION, COUNTY, CURSTATENAME,
        ORDERACTIONTYPE, nullif(trim(TROUBLEDETAIL), '') AS trouble
      FROM wo
      WHERE BUSINESSTYPE LIKE '%网络体验%'
        AND acct IS NOT NULL AND acct <> ''""")

    excl = ", ".join(f"'{p}'" for p in EXCLUDE_PHEN)
    con.execute(f"CREATE VIEW cand AS SELECT * FROM netexp WHERE 投诉现象 NOT IN ({excl})")

    print(f"工单总行数: {con.execute('SELECT COUNT(*) FROM wo').fetchone()[0]:,}")
    for name, cond in [("A_满意度修复_上网质量低满",
                        "BUSINESSTYPE = '满意度修复' AND TITLE LIKE '%上网质量%'"),
                       ("B_网络质差整治", "BUSINESSTYPE = '网络质差整治'")]:
        k = con.execute(f"""SELECT COUNT(DISTINCT trim(CUSTOMERACCOUNT)) FROM wo
            WHERE {cond}""").fetchone()[0]
        print(f"已剔除 {name:22s}: {k:,} 账号 (主动服务工单)")

    print("\n=== 用户投诉-网络体验: 过滤前后 ===")
    a = con.execute("SELECT COUNT(*), COUNT(DISTINCT acct) FROM netexp").fetchone()
    b = con.execute("SELECT COUNT(*), COUNT(DISTINCT acct) FROM cand").fetchone()
    print(f"  含'网络体验'全部 : 行={a[0]:6,}  账号={a[1]:6,}")
    print(f"  排除硬故障/非宽带: 行={b[0]:6,}  账号={b[1]:6,}")

    print("\n=== 被排除的现象 ===")
    print(con.execute(f"""SELECT 投诉现象, COUNT(*) 行数, COUNT(DISTINCT acct) 账号数
        FROM netexp WHERE 投诉现象 IN ({excl})
        GROUP BY 1 ORDER BY 2 DESC""").df().to_string(index=False))

    print("\n=== 保留的现象 ===")
    print(con.execute("""SELECT 投诉现象, COUNT(*) 行数,
        COUNT(DISTINCT ORDERID) 工单数, COUNT(DISTINCT acct) 账号数
        FROM cand GROUP BY 1 ORDER BY 4 DESC""").df().to_string(index=False))

    print("\n=== 投诉来源 (均为用户主动发起) ===")
    print(con.execute("""SELECT 投诉来源, ORDERACTIONTYPE 工单动作类型, COUNT(*) 行数,
        COUNT(DISTINCT acct) 账号数 FROM cand
        GROUP BY 1,2 ORDER BY 3 DESC""").df().to_string(index=False))

    # 明细: 源表小时切片会重复同一工单 -> DISTINCT
    con.execute(f"""COPY (
        SELECT DISTINCT
               acct AS 宽带账号, 投诉现象, 投诉来源, 投诉分类路径,
               ORDERID AS 工单号, CREATETIME AS 创建时间, FINISHTIME AS 完成时间,
               REGION AS 地市, COUNTY AS 区县, CURSTATENAME AS 工单状态,
               trouble AS 故障描述
        FROM cand ORDER BY 宽带账号, 创建时间
      ) TO '{OUT_FP}' (HEADER, DELIMITER ',')""")

    con.execute(f"""COPY (
        SELECT acct AS 宽带账号,
               COUNT(DISTINCT ORDERID) AS 投诉工单数,
               string_agg(DISTINCT 投诉现象, '/') AS 投诉现象,
               COUNT(DISTINCT 投诉现象) AS 涉及现象数,
               string_agg(DISTINCT 投诉来源, '/') AS 投诉来源,
               ANY_VALUE(REGION) AS 地市, ANY_VALUE(COUNTY) AS 区县,
               MIN(CREATETIME) AS 最早工单时间, MAX(CREATETIME) AS 最晚工单时间,
               CASE WHEN regexp_matches(acct, '^1[3-9][0-9]{{9}}$')
                    THEN '手机号(非宽带账号)' ELSE '' END AS 账号异常
        FROM cand GROUP BY 1 ORDER BY 2 DESC, 1
      ) TO '{OUT_DEDUP}' (HEADER, DELIMITER ',')""")

    n_raw = con.execute("SELECT COUNT(*) FROM cand").fetchone()[0]
    n_row = con.execute("""SELECT COUNT(*) FROM (SELECT DISTINCT acct, 投诉现象, 投诉来源,
        投诉分类路径, ORDERID, CREATETIME, FINISHTIME, REGION, COUNTY, CURSTATENAME,
        trouble FROM cand)""").fetchone()[0]
    n_acct = con.execute("SELECT COUNT(DISTINCT acct) FROM cand").fetchone()[0]
    n_ph = con.execute("""SELECT COUNT(DISTINCT acct) FROM cand
        WHERE regexp_matches(acct, '^1[3-9][0-9]{9}$')""").fetchone()[0]
    print(f"\n明细 : {n_raw:,} -> {n_row:,} 行 (源表小时切片去重)  -> {OUT_FP}")
    print(f"去重 : {n_acct:,} 账号  -> {OUT_DEDUP}")
    print(f"       其中 {n_ph} 个是手机号(无法关联特征表), 已标注")

    print("\n=== 与其他标签重叠 ===")
    for name, fp in [
        ("网络质量投诉用户_按账号去重", "/workspace/创新院数据集/标签数据/网络质量投诉用户_按账号去重.csv"),
        ("网络不满意用户_lt5分_按账号去重", "/workspace/创新院数据集/标签数据/网络不满意用户_lt5分_按账号去重.csv"),
        ("用户回访_网络满意度lt5分_按账号去重", str(OUT_DIR / "用户回访_网络满意度lt5分_按账号去重.csv")),
        ("外呼_上网质量lt5分_按账号去重", str(OUT_DIR / "外呼_上网质量lt5分_按账号去重.csv")),
    ]:
        if not Path(fp).exists():
            continue
        ov = con.execute(f"""SELECT COUNT(*) FROM (SELECT DISTINCT acct FROM cand) a
            JOIN (SELECT 宽带账号 acct FROM read_csv_auto('{fp}')) b USING (acct)""").fetchone()[0]
        m = con.execute(f"SELECT COUNT(DISTINCT 宽带账号) FROM read_csv_auto('{fp}')").fetchone()[0]
        print(f"  {name:34s} ({m:5,} 人): 重叠 {ov:4,}  本表新增 {n_acct-ov:,}")

    print("\n=== 创建时间分布 ===")
    print(con.execute("""SELECT substr(CREATETIME,1,10) 日期, COUNT(DISTINCT acct) 账号数
        FROM cand GROUP BY 1 ORDER BY 1""").df().to_string(index=False))

    feat = ("/workspace/创新院数据集/训练数据/01_HGU网络设备数据/"
            "A_FT_RE_ST_HGU_IGW_SDEV_UR_D_2026071*.csv")
    con.execute(f"""CREATE VIEW featu AS SELECT DISTINCT USER_NAME FROM
        read_csv_auto('{feat}', union_by_name=true, all_varchar=true, ignore_errors=true)""")
    q = con.execute("""SELECT COUNT(DISTINCT c.acct), COUNT(DISTINCT f.USER_NAME)
        FROM (SELECT DISTINCT acct FROM cand) c
        LEFT JOIN featu f ON c.acct = f.USER_NAME""").fetchone()
    print(f"\n可关联训练特征表(SDEV 0718/0719/0721): {q[1]:,} / {q[0]:,} ({q[1]/max(q[0],1):.1%})")


if __name__ == "__main__":
    sys.exit(main())
