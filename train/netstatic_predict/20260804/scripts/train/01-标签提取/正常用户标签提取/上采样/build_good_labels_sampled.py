#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
构建负样本(满意用户)。方案 D: 三表交集采样 + 保留"已证实满意"标记。

目标正负比 1:9 (不满意:满意), 即负样本 = 正样本 x 9。

两层负样本, 用 neg_confidence 区分:

  verified  已证实满意 —— 用户回访 NET_SATIS 8-10 分, 来源限"地市个性化外呼"
            这是唯一有真实主观打分的来源, 约 3,914 人(可关联三表交集后)
            置信度高, 可单独做验证集或给更高权重

  sampled   采样推定满意 —— 三表交集中无任何 bad 标签的账号, 随机补足到 1:9
            量不受限(可用池 6,458,855), 基准率贴近真实总体
            注意: 是"未被投诉/未被探测", 不等于"已证实满意"

为什么不用装维随访(27,256 行全是 10 分):
  实测那批 10 分是流程填充值, 不是用户评分 ——
    11 个地市每一个的最低分都是 10;
    1,256 个装维人员各自的"不同分值数"全部 = 1;
    22 个账号装维随访记 10 分, 但外呼时打了 <5 分;
    155 个重叠账号的外呼分 74% 落在 5-6 分, 仅 14% 在 8-10。
  用它会混进约 1,400 个真实不满意用户被错标为满意。

采样污染率估计:
  三表交集 6,465,292, bad 标签 17,656 -> 总体不满意率约 0.27%
  即采样负样本里约 0.27% 是漏标的真实不满意用户, 可接受
  (对比: 用装维随访的污染率约 12%)

采样用 hash(USER_NAME) 确定性抽取, 保证可复现。

输出: labels/good/满意用户_负样本_按账号去重.csv
      列含 neg_confidence ('verified' / 'sampled')
"""
import argparse
import sys
from pathlib import Path

import duckdb

REVISIT_GLOB = ("/workspace/创新院数据集/标签数据/用户回访数据/"
                "DW_FC_GEUA_GEBA_REVISIT_*.csv")
TRAIN = "/workspace/创新院数据集/训练数据"
SDEV = f"{TRAIN}/01_HGU网络设备数据/A_FT_RE_ST_HGU_IGW_SDEV_UR_D_2026071*.csv"
IGW = f"{TRAIN}/02_IGW基础数据/A_FT_SE_ST_FB_IGW_BASE_UR_D_2026071*.csv"
HTHP = f"{TRAIN}/03_用户感知数据/D_RE_BA_NRE_TRAN_HTHP_USER_D_2026071*.csv"

BAD_DIR = Path("/workspace/20260804/labels/bad")
OUT_DIR = Path("/workspace/20260804/labels/good")
OUT_FP = OUT_DIR / "满意用户_负样本_按账号去重.csv"
VERIFIED_SOURCE = "地市个性化外呼"
SPILL = "/root/duckdb_spill"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ratio", type=float, default=9.0,
                    help="负:正 比例, 默认 9 (即 1:9 不满意:满意)")
    ap.add_argument("--seed", type=int, default=42, help="采样种子(影响 hash 偏移)")
    ap.add_argument("--oversample", type=float, default=1.0,
                    help="候选池放大倍数。>1 时多采一批, 供 screen_negative_samples.py "
                         "筛掉一部分后仍能满足目标比例。如筛 10%% 则设 1.12")
    args = ap.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.execute(f"PRAGMA temp_directory='{SPILL}'")
    con.execute("PRAGMA preserve_insertion_order=false")

    # ---------- 正样本(bad)并集 ----------
    bad_files = sorted(BAD_DIR.glob("*_按账号去重.csv"))
    if not bad_files:
        sys.exit(f"[错误] {BAD_DIR} 下没有标签文件")
    union = " UNION ".join(
        f"SELECT trim(宽带账号) AS a FROM read_csv_auto('{fp}')" for fp in bad_files)
    con.execute(f"CREATE TABLE bad AS {union}")
    n_bad = con.execute("SELECT COUNT(*) FROM bad").fetchone()[0]
    print(f"=== 正样本(bad) ===")
    for fp in bad_files:
        k = con.execute(f"SELECT COUNT(*) FROM read_csv_auto('{fp}')").fetchone()[0]
        print(f"  {k:>7,}  {fp.name}")
    print(f"  {n_bad:>7,}  <- 并集\n")

    # ---------- 三表交集 (特征侧可用池) ----------
    print("=== 三表交集 (负样本可用池) ===")
    for name, sql in [
        ("sdev", f"""SELECT DISTINCT trim(USER_NAME) u FROM read_csv_auto('{SDEV}',
            union_by_name=true, all_varchar=true, ignore_errors=true)
            WHERE USER_NAME IS NOT NULL AND trim(USER_NAME) <> ''"""),
        ("igw", f"""SELECT DISTINCT trim(USER_NAME) u FROM read_csv_auto('{IGW}',
            union_by_name=true, all_varchar=true, ignore_errors=true)
            WHERE USER_NAME IS NOT NULL AND trim(USER_NAME) <> ''"""),
        ("hthp", f"""SELECT DISTINCT trim(from_base64(ACCOUNTNUMBER)::VARCHAR) u
            FROM read_csv_auto('{HTHP}', union_by_name=true, all_varchar=true,
            ignore_errors=true) WHERE ACCOUNTNUMBER IS NOT NULL AND ACCOUNTNUMBER <> ''"""),
    ]:
        con.execute(f"CREATE TABLE {name} AS {sql}")
        print(f"  {name:5s}: {con.execute(f'SELECT COUNT(*) FROM {name}').fetchone()[0]:>10,}")

    con.execute("""CREATE TABLE pool AS
        SELECT s.u FROM sdev s JOIN igw i ON s.u = i.u JOIN hthp h ON s.u = h.u
        WHERE s.u NOT IN (SELECT a FROM bad)""")
    n_pool = con.execute("SELECT COUNT(*) FROM pool").fetchone()[0]
    n_inter = con.execute("""SELECT COUNT(*) FROM sdev s JOIN igw i ON s.u=i.u
        JOIN hthp h ON s.u=h.u""").fetchone()[0]
    print(f"  三表交集    : {n_inter:>10,}")
    print(f"  排除 bad 后 : {n_pool:>10,}  <- 可用池")
    print(f"  总体不满意率估计: {n_bad/n_inter:.3%}  "
          f"(即采样负样本约 {n_bad/n_inter:.2%} 是漏标的真实不满意用户)\n")

    # ---------- 层 1: verified 已证实满意 ----------
    con.execute(f"""CREATE TABLE rv AS SELECT trim(ACCOUNTID) AS acct,
        TRY_CAST(NET_SATIS AS INT) AS net, SATIS_SOURCE, SERVICE_SATIS,
        AREA_NAME, CITY_NAME, SURVEY_TIME
        FROM read_csv_auto('{REVISIT_GLOB}', union_by_name=true,
                           all_varchar=true, nullstr='\\N')""")
    # 排除任一次打过 <=7 分的账号 (评分前后矛盾)
    con.execute(f"""CREATE TABLE verified AS
        SELECT acct AS USER_NAME, MIN(net) AS net_satis_min, MAX(net) AS net_satis_max,
               COUNT(*) AS 回访记录数,
               ANY_VALUE(AREA_NAME) AS 地市, ANY_VALUE(CITY_NAME) AS 区县,
               MIN(SURVEY_TIME) AS 最早调查时间, MAX(SURVEY_TIME) AS 最晚调查时间
        FROM rv g
        WHERE SATIS_SOURCE = '{VERIFIED_SOURCE}' AND net BETWEEN 8 AND 10
          AND acct IS NOT NULL AND acct <> ''
          AND acct NOT IN (SELECT a FROM bad)
          AND NOT EXISTS (SELECT 1 FROM rv b WHERE b.acct = g.acct
                          AND b.net IS NOT NULL AND b.net <= 7)
          AND acct IN (SELECT u FROM pool)
        GROUP BY acct""")
    n_ver = con.execute("SELECT COUNT(*) FROM verified").fetchone()[0]
    print(f"=== 层1 verified (已证实满意) ===")
    print(f"  来源: 用户回访 / {VERIFIED_SOURCE} / NET_SATIS 8-10 分")
    print(f"  且在三表交集内、不在 bad、无 <=7 分矛盾记录")
    print(f"  -> {n_ver:,} 人\n")

    # ---------- 层 2: sampled 采样补足 ----------
    # 关键: 必须按"能关联到特征的正样本数"定量, 不能用 bad 并集总数。
    # bad 并集 17,656 但只有约 37% 在三表交集内(SDEV 覆盖率限制),
    # 若按 17,656 x 9 采样, join 之后实际比例会变成 1:24.6 而不是 1:9。
    n_bad_pool = con.execute("""SELECT COUNT(*) FROM bad b
        JOIN sdev s ON b.a = s.u JOIN igw i ON b.a = i.u
        JOIN hthp h ON b.a = h.u""").fetchone()[0]
    target = int(round(n_bad_pool * args.ratio))
    need = max(0, target - n_ver)
    if args.oversample > 1.0:
        need = int(round(need * args.oversample))
    print(f"=== 层2 sampled (采样推定满意) ===")
    print(f"  bad 并集 {n_bad:,}, 其中在三表交集内(可关联特征) {n_bad_pool:,} "
          f"({n_bad_pool/n_bad:.1%})")
    print(f"  目标负样本 = 可关联正样本 {n_bad_pool:,} x {args.ratio:g} = {target:,}")
    if args.oversample > 1.0:
        print(f"  候选池放大 {args.oversample:g}x (供后续筛选剔除)")
    print(f"  已有 verified {n_ver:,}, 需补 {need:,}")
    if need > n_pool - n_ver:
        sys.exit(f"[错误] 可用池不足: 需 {need:,} 但只有 {n_pool - n_ver:,}")

    # 确定性采样: 按 hash 排序取前 need 个, 保证可复现
    con.execute(f"""CREATE TABLE sampled AS
        SELECT u AS USER_NAME FROM pool
        WHERE u NOT IN (SELECT USER_NAME FROM verified)
        ORDER BY hash(u || '{args.seed}')
        LIMIT {need}""")
    n_smp = con.execute("SELECT COUNT(*) FROM sampled").fetchone()[0]
    print(f"  -> {n_smp:,} 人 (hash 确定性采样, seed={args.seed})\n")

    # ---------- 合并输出 ----------
    con.execute(f"""COPY (
        SELECT USER_NAME AS 宽带账号, 'verified' AS neg_confidence,
               net_satis_min AS 最低网络满意度分, net_satis_max AS 最高网络满意度分,
               回访记录数, 地市, 区县, 最早调查时间, 最晚调查时间
        FROM verified
        UNION ALL
        SELECT USER_NAME AS 宽带账号, 'sampled' AS neg_confidence,
               NULL, NULL, NULL, NULL, NULL, NULL, NULL
        FROM sampled
        ORDER BY neg_confidence, 宽带账号
      ) TO '{OUT_FP}' (HEADER, DELIMITER ',')""")

    # ---------- 校验 ----------
    con.execute(f"CREATE VIEW out AS SELECT * FROM read_csv_auto('{OUT_FP}')")
    r = con.execute("""SELECT COUNT(*), COUNT(DISTINCT 宽带账号),
        COUNT(*) FILTER (WHERE neg_confidence='verified'),
        COUNT(*) FILTER (WHERE neg_confidence='sampled') FROM out""").fetchone()
    if r[0] != r[1]:
        sys.exit(f"[错误] 账号不唯一: {r[0]:,} 行 / {r[1]:,} 账号")
    ov = con.execute("""SELECT COUNT(*) FROM out o JOIN bad b
        ON trim(o.宽带账号) = b.a""").fetchone()[0]
    if ov:
        sys.exit(f"[错误] 与正样本重叠 {ov} 个, 正负必须互斥")
    notin = con.execute("""SELECT COUNT(*) FROM out o
        WHERE trim(o.宽带账号) NOT IN (SELECT u FROM pool)""").fetchone()[0]
    if notin:
        sys.exit(f"[错误] {notin} 个账号不在三表交集内, 取不到特征")

    print("=== 校验 ===")
    print(f"  {r[0]:,} 行, 账号唯一  OK")
    print(f"  与正样本重叠 0  OK")
    print(f"  全部在三表交集内  OK\n")

    print("=== 结果 ===")
    print(f"  verified : {r[2]:>7,}  ({r[2]/r[0]:.1%})")
    print(f"  sampled  : {r[3]:>7,}  ({r[3]/r[0]:.1%})")
    print(f"  负样本合计: {r[0]:>7,}")
    print(f"  正样本(可关联特征): {n_bad_pool:>7,}")
    tot = n_bad_pool + r[0]
    print(f"\n  join 后预期正负比 = 1 : {r[0]/n_bad_pool:.2f}   "
          f"(不满意 {n_bad_pool/tot:.1%} : 满意 {r[0]/tot:.1%})")
    print(f"  -> {OUT_FP}")

    print("\n[提醒] 需重跑 train_data_build/01 -> 02 -> 03 -> 04")
    return 0


if __name__ == "__main__":
    sys.exit(main())
