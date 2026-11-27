#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
从外呼数据 (remote_call_*.csv) 提取"上网质量得分 < 5 分"的用户。

关键点: tag 列语义随外呼任务变化, 而 CSV 里没有 task 列, 需按 order_id 前缀反推。
详见 /workspace/20260804/外呼数据表头说明.md
"""
import sys
from pathlib import Path
import duckdb

SRC_GLOB = "/workspace/创新院数据集/标签数据/外呼数据/remote_call_*.csv"
OUT_DIR  = Path("/workspace/20260804/labels/bad")
OUT_FP   = OUT_DIR / "外呼_上网质量lt5分.csv"
OUT_DEDUP = OUT_DIR / "外呼_上网质量lt5分_按账号去重.csv"

# 各任务的列映射 (order_id 前缀 -> 上网质量得分列 / 装维得分列 / 不满意原因列)
# 已用取值类型分布交叉验证, 见说明文档
TASK_MAP = """
CASE WHEN oid LIKE 'ZJ-%'   THEN '装机竣工回访(非宁波)'
     WHEN oid LIKE 'ZDFW-%' THEN '质差修复已上门回访'
     WHEN oid LIKE 'cp-%' AND regexp_matches(t1, '^[0-9]+分$') THEN '装机竣工回访(宁波式)'
     WHEN oid LIKE 'cp-%'   THEN '投诉单报结回访'
     ELSE '未知(无工单号)' END"""
NET_SCORE = """
CASE WHEN oid LIKE 'ZJ-%'   THEN t3
     WHEN oid LIKE 'ZDFW-%' THEN t4
     WHEN oid LIKE 'cp-%' AND regexp_matches(t1, '^[0-9]+分$') THEN t2
     WHEN oid LIKE 'cp-%'   THEN t6 END"""
SVC_SCORE = """
CASE WHEN oid LIKE 'ZJ-%'   THEN t4
     WHEN oid LIKE 'ZDFW-%' THEN t5
     WHEN oid LIKE 'cp-%' AND regexp_matches(t1, '^[0-9]+分$') THEN t3
     WHEN oid LIKE 'cp-%'   THEN t7 END"""
REASON = """
CASE WHEN oid LIKE 'ZJ-%'   THEN t5
     WHEN oid LIKE 'ZDFW-%' THEN t6
     WHEN oid LIKE 'cp-%' AND regexp_matches(t1, '^[0-9]+分$') THEN t4
     WHEN oid LIKE 'cp-%'   THEN t8 END"""

TAGS = [(1, '装机分'), (2, '上网分'), (3, '总体得分'), (4, '不满意原因'),
        (5, '场景标签5'), (6, '场景标签6'), (7, '场景标签7'), (8, '场景标签8'),
        (9, '场景标签9'), (10, '场景标签10'), (11, '场景标签11')]


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.execute("PRAGMA temp_directory='/root/duckdb_spill'")

    sel = ", ".join(f'"tag{i}({n})" AS t{i}' for i, n in TAGS)
    # all_varchar: tag 列同一物理列混装分值/文本, 必须按字符串读
    # nullstr='\N' + 后续排除空串: 两种空值形式都存在
    con.execute(f"""
      CREATE VIEW rc AS SELECT
        "id(主键ID)"             AS id,
        "order_id(工单号)"        AS oid,
        "customer_account(宽带账号)" AS acct,
        {sel},
        "call_date(外呼日期)"      AS call_date
      FROM read_csv_auto('{SRC_GLOB}', union_by_name=true,
                         all_varchar=true, nullstr='\\N')""")

    con.execute(f"""
      CREATE VIEW parsed AS SELECT
        id, oid, acct, call_date,
        {TASK_MAP}  AS task,
        {NET_SCORE} AS net_raw,
        {SVC_SCORE} AS svc_raw,
        {REASON}    AS reason_raw,
        t1          AS connect_status
      FROM rc""")

    con.execute("""
      CREATE VIEW scored AS SELECT
        acct, oid, task, call_date, connect_status,
        TRY_CAST(replace(net_raw, '分', '') AS INT) AS net_score,
        TRY_CAST(replace(svc_raw, '分', '') AS INT) AS svc_score,
        nullif(trim(reason_raw), '')                AS reason
      FROM parsed
      WHERE regexp_matches(coalesce(net_raw, ''), '^[0-9]+分$')""")

    tot = con.execute("SELECT COUNT(*) FROM rc").fetchone()[0]
    n_scored = con.execute("SELECT COUNT(*) FROM scored").fetchone()[0]
    print(f"总行数           : {tot:,}")
    print(f"有上网质量得分   : {n_scored:,}")
    print(con.execute("""SELECT task, COUNT(*) n,
             COUNT(*) FILTER (WHERE net_score < 5) lt5
           FROM scored GROUP BY 1 ORDER BY 2 DESC""").df().to_string(index=False))

    # 明细
    con.execute(f"""COPY (
        SELECT acct AS 宽带账号, net_score AS 上网质量得分, svc_score AS 装维得分,
               reason AS 不满意原因, task AS 外呼任务, oid AS 工单号,
               call_date AS 外呼日期, connect_status AS 接通状态
        FROM scored
        WHERE net_score < 5 AND acct IS NOT NULL AND acct <> ''
        ORDER BY 上网质量得分, 宽带账号
      ) TO '{OUT_FP}' (HEADER, DELIMITER ',')""")

    # 按账号去重: 取最低分。只保留不满意原因 = '上网质量问题'
    # (排除"客户评价标准与移动不一致"等非网络质量原因, 以及原因为空的记录)
    con.execute(f"""COPY (
        SELECT acct AS 宽带账号,
               MIN(net_score) AS 最低上网质量得分,
               COUNT(*)       AS 低分记录数,
               string_agg(DISTINCT task, '/')   AS 涉及外呼任务,
               string_agg(DISTINCT reason, '/') AS 不满意原因,
               MIN(call_date) AS 最早外呼时间,
               MAX(call_date) AS 最晚外呼时间
        FROM scored
        WHERE net_score < 5 AND acct IS NOT NULL AND acct <> ''
          AND reason = '上网质量问题'
        GROUP BY 1 ORDER BY 2, 1
      ) TO '{OUT_DEDUP}' (HEADER, DELIMITER ',')""")

    n_row = con.execute("""SELECT COUNT(*) FROM scored
        WHERE net_score < 5 AND acct IS NOT NULL AND acct <> ''""").fetchone()[0]
    n_acct = con.execute("""SELECT COUNT(DISTINCT acct) FROM scored
        WHERE net_score < 5 AND acct IS NOT NULL AND acct <> ''""").fetchone()[0]
    n_nq = con.execute("""SELECT COUNT(DISTINCT acct) FROM scored
        WHERE net_score < 5 AND acct IS NOT NULL AND acct <> ''
          AND reason = '上网质量问题'""").fetchone()[0]
    print(f"\n低分(<5)明细行            : {n_row:,}  -> {OUT_FP}")
    print(f"低分(<5)去重账号(全部)    : {n_acct:,}")
    print(f"低分(<5)且原因=上网质量问题: {n_nq:,}  -> {OUT_DEDUP}")
    print(con.execute("""SELECT coalesce(reason,'(空)') 不满意原因, COUNT(*) n FROM scored
           WHERE net_score < 5 AND acct IS NOT NULL AND acct <> ''
           GROUP BY 1 ORDER BY 2 DESC""").df().to_string(index=False))

    # 与既有标签重叠 (按去重文件的口径: 原因=上网质量问题)
    ex = "/workspace/创新院数据集/标签数据/网络不满意用户_lt5分_按账号去重.csv"
    ov = con.execute(f"""SELECT COUNT(*) FROM (
        SELECT DISTINCT acct FROM scored
        WHERE net_score < 5 AND acct IS NOT NULL AND reason = '上网质量问题') a
      JOIN (SELECT 宽带账号 acct FROM read_csv_auto('{ex}')) b USING (acct)""").fetchone()[0]
    print(f"\n与既有 网络不满意用户_lt5分 重叠账号: {ov}  (即新增 {n_nq - ov} 人)")


if __name__ == "__main__":
    sys.exit(main())
