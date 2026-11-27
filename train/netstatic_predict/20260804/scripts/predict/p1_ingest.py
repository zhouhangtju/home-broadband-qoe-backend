#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生产预测流水线 · 阶段 1: 原始 CSV 汇聚 -> 宽表 parquet

输入: 四个原始 CSV 的路径 (按文件名区分, 显式传参, 不做目录猜测)
输出: 一个 parquet, 含 USER_NAME + 33 个原始特征 + profile_hit

四张表与各自负责的特征 (来源定义读 feature.json, 不在本脚本硬编码):
  SDEV     HGU网络设备数据   key USER_NAME               ->  5 个特征
  IGW      IGW基础数据       key USER_NAME               -> 10 个特征
  HTHP     用户感知数据      key ACCOUNTNUMBER (base64)  -> 11 个特征
  PROFILE  用户画像数据      key column005 (无表头)       ->  7 个画像标志位

设计要点:
  1. 每张表只取自己负责的特征 —— 三表存在重名列(SUBDEVICELENGTH/RUNINGTIME),
     分表取列可从根上避免 join 后的 _1/_2 后缀与列错配。
  2. 各表先按账号聚合去重, 再 join, 避免行数膨胀。
     聚合用 **确定性规则** 而非 ANY_VALUE:
       实测同一账号存在多行的比例 —— SDEV 0.55%, IGW 11.89%, HTHP 0%。
       ANY_VALUE 取哪一行由执行计划决定, 同样输入两次运行可能选到不同行,
       导致预测分数不可复现(实测 30 万样本中 532 人分数不同, 最大差 0.47)。
       故改为: 数值列取 MAX, 字符列取 MIN —— 结果唯一, 可复现。
       数值取 MAX 亦符合业务语义(取最严重的一次观测, 如最大掉线数、最高干扰)。
  3. HTHP 的 ACCOUNTNUMBER 是 base64, 必须 from_base64 解码后才等于 USER_NAME。
  4. 画像表无表头, join key 是 column005 (hgu_wb_account); column000 是设备ID, 不可用。
  5. 主表三表 INNER JOIN (保证 26 个主表特征都有真实值), 画像 LEFT JOIN (缺失填 0)。
  6. 画像数据质量硬校验: 任一画像特征列全为 0(上游采集故障) 即判为不可用,
     直接失败退出。不做历史回填 —— 用旧数据补当期会掩盖上游问题, 且产出的
     名单混用不同日期的特征, 无法追溯。宁可预测失败, 也不产出静默劣化的结果。
     若确认某列长期无效需强制放行, 用 --allow-dead-profile-cols 显式声明。

退出码: 0 成功 / 2 参数错误 / 3 数据质量不合格 (供调度系统判断)

用法:
  python p1_ingest.py \
    --sdev    /path/A_FT_RE_ST_HGU_IGW_SDEV_UR_D_20260728.csv \
    --igw     /path/A_FT_SE_ST_FB_IGW_BASE_UR_D_20260728.csv \
    --hthp    /path/D_RE_BA_NRE_TRAN_HTHP_USER_D_20260728.csv \
    --profile /path/dwd_hgu_profile_d_20260728.csv \
    --out     /path/wide_20260728.parquet \
    --spec    /path/feature.json
  # 画像某列全为 0 时脚本会失败退出。若确认该列长期无效需放行:
  #   --allow-dead-profile-cols column114
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

EXIT_OK, EXIT_ARG, EXIT_DATA = 0, 2, 3


def log(msg: str = "") -> None:
    print(msg, flush=True)


def die(code: int, msg: str) -> None:
    print(f"[ERROR] {msg}", file=sys.stderr, flush=True)
    sys.exit(code)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="阶段1: 原始 CSV 汇聚为宽表 parquet",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--sdev", required=True, help="HGU网络设备数据 CSV")
    p.add_argument("--igw", required=True, help="IGW基础数据 CSV")
    p.add_argument("--hthp", required=True, help="用户感知数据 CSV")
    p.add_argument("--profile", required=True, help="用户画像数据 CSV(pipe分隔无表头)")
    p.add_argument("--out", required=True, help="输出 parquet 路径")
    p.add_argument("--spec", default=str(Path(__file__).parent / "feature.json"),
                   help="特征来源定义 feature.json")
    p.add_argument("--allow-dead-profile-cols", default="",
                   help="允许全为 0 的画像列(逗号分隔)。默认任一画像列全为 0 即失败退出 —— "
                        "该列上游采集故障, 继续预测会静默劣化结果。仅在确认该列长期无效"
                        "且已评估影响后使用")
    p.add_argument("--min-profile-hit", type=float, default=0.5,
                   help="画像命中率下限, 低于此值失败退出, 默认 0.5")
    p.add_argument("--temp-dir", default="/root/duckdb_spill", help="DuckDB 溢写目录")
    p.add_argument("--threads", type=int, default=0, help="DuckDB 线程数, 0=自动")
    p.add_argument("--limit", type=int, default=0, help="限制输出行数(仅调试)")
    return p


def main() -> int:
    args = build_parser().parse_args()
    t_start = time.time()

    try:
        import duckdb
    except ImportError:
        die(EXIT_ARG, "缺少依赖 duckdb")

    src = {"SDEV": Path(args.sdev), "IGW": Path(args.igw),
           "HTHP": Path(args.hthp), "PROFILE": Path(args.profile)}
    for k, fp in src.items():
        if not fp.is_file():
            die(EXIT_ARG, f"{k} 文件不存在: {fp}")
    spec_fp = Path(args.spec)
    if not spec_fp.is_file():
        die(EXIT_ARG, f"feature.json 不存在: {spec_fp}")

    allow_dead = {c.strip() for c in args.allow_dead_profile_cols.split(",")
                  if c.strip()}
    if not 0 <= args.min_profile_hit <= 1:
        die(EXIT_ARG, f"--min-profile-hit 须在 [0,1], 当前 {args.min_profile_hit}")

    spec = json.loads(spec_fp.read_text(encoding="utf-8"))
    tb = spec["tables"]
    order = spec["feature_order"]
    CAT, NUM, PROF = (order["categorical_cols"], order["numeric_cols"],
                      order["profile_flag_cols"])
    main_feats = CAT + NUM
    pkey = spec["join_key"]["PROFILE"]

    # 前置校验: feature.json 的分配必须无重复无遗漏
    alloc: dict[str, str] = {}
    for name in ("SDEV", "IGW", "HTHP"):
        for f in tb[name]["features"]:
            if f in alloc:
                die(EXIT_ARG, f"feature.json 冲突: {f} 同时属于 {alloc[f]} 和 {name}")
            alloc[f] = name
    if set(alloc) != set(main_feats):
        miss = set(main_feats) - set(alloc)
        extra = set(alloc) - set(main_feats)
        die(EXIT_ARG, f"feature.json 与 feature_order 不一致 缺={miss} 多={extra}")

    log("=" * 68)
    log("阶段1  原始 CSV 汇聚 -> 宽表 parquet")
    log("=" * 68)
    for k, fp in src.items():
        log(f"  {k:8s} {fp}")
        log(f"           {fp.stat().st_size / 1e6:,.1f} MB")
    log(f"  {'输出':8s} {args.out}")
    if allow_dead:
        log(f"  {'放行':8s} 允许全为 0 的画像列: {sorted(allow_dead)}")
    log(f"\n特征分配 (每个特征只属于一张表, 从根上避免重名冲突):")
    for name in ("SDEV", "IGW", "HTHP", "PROFILE"):
        fs = tb[name]["features"]
        log(f"  {name:8s} {len(fs):2d} 个: {', '.join(fs)}")
    log(f"  {'合计':8s} {len(main_feats) + len(PROF):2d} 个")

    con = duckdb.connect()
    con.execute(f"PRAGMA temp_directory='{args.temp_dir}'")
    con.execute("PRAGMA preserve_insertion_order=false")
    if args.threads > 0:
        con.execute(f"PRAGMA threads={args.threads}")

    def rd(path: Path, headerless: bool = False) -> str:
        if headerless:
            return (f"read_csv('{path}', delim='|', header=false, all_varchar=true, "
                    f"sample_size=200000, ignore_errors=true)")
        return f"read_csv_auto('{path}', all_varchar=true, ignore_errors=true)"

    # ---------- 各表分别提取 ----------
    log(f"\n--- 各表提取 ---")
    stages = [
        ("s_sdev", "SDEV", "trim(USER_NAME)"),
        ("s_igw", "IGW", "trim(USER_NAME)"),
        # HTHP 的账号是 base64 编码
        ("s_hthp", "HTHP", "trim(from_base64(ACCOUNTNUMBER)::VARCHAR)"),
    ]
    counts = {}
    # 确定性聚合: 数值列取 MAX(最严重观测), 非数值列取 MIN(字典序最小)。
    # 不用 ANY_VALUE —— 它对多行账号的取值不确定, 破坏预测可复现性。
    numeric_set = set(NUM)

    def agg(col: str) -> str:
        if col in numeric_set:
            # 全表按字符串读入, 故先 TRY_CAST 再取 MAX, 最后转回字符串保持列类型一致
            return (f"CAST(MAX(TRY_CAST({col} AS DOUBLE)) AS VARCHAR) AS {col}")
        return f"MIN({col}) AS {col}"

    for view, name, keyexpr in stages:
        fs = tb[name]["features"]
        t0 = time.time()
        try:
            con.execute(f"""CREATE TABLE {view} AS
                SELECT k AS USER_NAME, {', '.join(agg(c) for c in fs)}
                FROM (SELECT {keyexpr} AS k, {', '.join(fs)} FROM {rd(src[name])})
                WHERE k IS NOT NULL AND k <> ''
                GROUP BY k""")
        except Exception as e:
            die(EXIT_DATA, f"{name} 提取失败: {e}")
        n = con.execute(f"SELECT COUNT(*) FROM {view}").fetchone()[0]
        counts[name] = n
        log(f"  {name:8s} {len(fs):2d} 特征  {n:>11,} 账号  {time.time()-t0:6.1f}s")
        if n == 0:
            die(EXIT_DATA, f"{name} 提取到 0 个账号, 请检查文件内容与表结构")

    # ---------- 画像 ----------
    raw_prof = [c.replace("prof_", "") for c in PROF]
    bad_allow = sorted(allow_dead - set(raw_prof))
    if bad_allow:
        die(EXIT_ARG, f"--allow-dead-profile-cols 含非画像特征列: {bad_allow}\n"
                      f"  可用画像列: {raw_prof}")
    t0 = time.time()
    flag = "MAX(CASE WHEN TRY_CAST({c} AS DOUBLE) > 0 THEN 1 ELSE 0 END)"

    # 质量门禁: 先检查各画像列在当期数据里是否有非零值。
    # 全为 0 说明上游采集故障 —— 该列对模型无任何区分度, 且我们无法判断
    # "真的所有用户都正常" 还是 "根本没采到"。此时预测结果会静默劣化,
    # 故直接失败退出, 由数据方修复后重跑。
    log(f"\n--- 画像数据质量门禁 ---")
    sums = con.execute(f"""SELECT {', '.join(
        f'SUM(TRY_CAST({c} AS DOUBLE))' for c in raw_prof)}
        FROM {rd(src['PROFILE'], True)}""").fetchone()
    dead, ok = [], []
    for c, s in zip(raw_prof, sums):
        nz = 0 if s is None else int(s)
        if nz > 0:
            ok.append((c, nz))
            log(f"  {c:16s} 非零 {nz:>10,}   正常")
        else:
            dead.append(c)
            tag = "已放行" if c in allow_dead else "不合格"
            log(f"  {c:16s} 非零 {0:>10,}   {tag}  <- 整列为 0")
    blockers = [c for c in dead if c not in allow_dead]
    if blockers:
        die(EXIT_DATA,
            f"画像数据不合格, 终止预测。\n"
            f"  以下 {len(blockers)} 个画像特征在当期数据中整列为 0(上游采集故障): "
            f"{blockers}\n"
            f"  这些特征对模型无区分度, 继续预测会产出静默劣化的名单。\n"
            f"  处理方式:\n"
            f"    1) 联系数据提供方修复采集后重跑 (推荐)\n"
            f"    2) 若确认该列长期无效且已评估影响, 显式放行:\n"
            f"       --allow-dead-profile-cols {','.join(blockers)}")
    if allow_dead & set(dead):
        log(f"  [警告] 已放行的全零列 {sorted(allow_dead & set(dead))} "
            f"对预测无贡献, 模型实际可用特征减少")

    con.execute(f"""CREATE TABLE s_prof AS
            SELECT trim({pkey}) AS USER_NAME,
                   {', '.join(flag.format(c=c) + f' AS prof_{c}' for c in raw_prof)}
            FROM {rd(src['PROFILE'], True)}
            WHERE trim({pkey}) <> '' GROUP BY 1""")
    n = con.execute("SELECT COUNT(*) FROM s_prof").fetchone()[0]
    log(f"\n  PROFILE  {len(PROF):2d} 标志  {n:>11,} 账号  {time.time()-t0:6.1f}s  "
        f"key={pkey}")
    if n == 0:
        die(EXIT_DATA, f"画像用 {pkey} 匹配到 0 个账号, join key 可能不正确")

    # ---------- join ----------
    log(f"\n--- join (SDEV ∩ IGW ∩ HTHP, 画像 LEFT) ---")
    t0 = time.time()
    lim = f"LIMIT {args.limit}" if args.limit > 0 else ""
    con.execute(f"""CREATE TABLE wide AS
        SELECT t0.USER_NAME,
               {', '.join(main_feats)},
               {', '.join(f'coalesce({c}, 0) AS {c}' for c in PROF)},
               CASE WHEN t3.USER_NAME IS NULL THEN 0 ELSE 1 END AS profile_hit
        FROM s_sdev t0
        INNER JOIN s_igw  t1 USING (USER_NAME)
        INNER JOIN s_hthp t2 USING (USER_NAME)
        LEFT  JOIN s_prof t3 USING (USER_NAME)
        {lim}""")
    N = con.execute("SELECT COUNT(*) FROM wide").fetchone()[0]
    log(f"  三表交集 {N:,} 行  {time.time()-t0:.1f}s")
    if N == 0:
        die(EXIT_DATA, "join 结果为空, 请检查三张主表的账号是否可对应")

    out_fp = Path(args.out)
    out_fp.parent.mkdir(parents=True, exist_ok=True)
    con.execute(f"COPY wide TO '{out_fp}' (FORMAT PARQUET, COMPRESSION ZSTD)")

    # ---------- 校验 ----------
    log(f"\n--- 校验 ---")
    con.execute(f"CREATE VIEW chk AS SELECT * FROM read_parquet('{out_fp}')")
    cols = [r[0] for r in con.execute("DESCRIBE chk").fetchall()]
    expect = ["USER_NAME"] + main_feats + PROF + ["profile_hit"]
    if cols != expect:
        die(EXIT_DATA, f"列结构不符\n  实际({len(cols)}): {cols}\n  预期({len(expect)}): {expect}")
    log(f"  列数 {len(cols)} = 1 键 + {len(main_feats)} 主表特征 + "
        f"{len(PROF)} 画像标志 + 1 命中标记, 顺序正确")
    dup = [c for c in cols if c.endswith(("_1", "_2"))]
    if dup:
        die(EXIT_DATA, f"出现重名后缀列(join 串列): {dup}")
    log(f"  无 _1/_2 后缀列")
    r = con.execute("""SELECT COUNT(*), COUNT(DISTINCT USER_NAME),
        SUM(profile_hit) FROM chk""").fetchone()
    if r[0] != r[1]:
        die(EXIT_DATA, f"账号不唯一: {r[0]:,} 行 / {r[1]:,} 账号")
    log(f"  {r[0]:,} 行, 账号唯一")
    hit_rate = r[2] / r[0]
    log(f"  画像命中 {r[2]:,} ({hit_rate:.2%})")
    if hit_rate < args.min_profile_hit:
        die(EXIT_DATA,
            f"画像命中率 {hit_rate:.2%} 低于下限 {args.min_profile_hit:.2%}, 终止预测。\n"
            f"  画像缺失的用户其 {len(PROF)} 个画像特征全部填 0, 而画像特征在模型中\n"
            f"  权重合计超过 20%, 大面积缺失会显著劣化名单质量。\n"
            f"  请检查画像文件是否完整、join key({pkey}) 是否正确。\n"
            f"  如需放宽: --min-profile-hit <更低的值>")

    log(f"\n--- 各特征非空率 ---")
    for f in main_feats:
        k = con.execute(f'SELECT COUNT("{f}") FROM chk').fetchone()[0]
        w = "  <- 全空" if k == 0 else ""
        log(f"  {f:26s} {alloc[f]:5s} {k:>11,} ({k/r[0]:>6.1%}){w}")
    log(f"  ---- 画像标志位触发数 ----")
    for c in PROF:
        k = int(con.execute(f'SELECT SUM("{c}") FROM chk').fetchone()[0] or 0)
        w = "  <- 全为 0" if k == 0 else ""
        log(f"  {c:26s} {'PROF':5s} {k:>11,} ({k/r[0]:>6.2%}){w}")

    log(f"\n阶段1 完成  {out_fp}  "
        f"{out_fp.stat().st_size / 1e6:,.1f} MB  总耗时 {time.time()-t_start:.1f}s")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
