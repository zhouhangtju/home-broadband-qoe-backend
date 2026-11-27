#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生产预测流水线 · 阶段 1: 原始 CSV 汇聚 -> 宽表 parquet

输入: 四个原始 CSV 的路径 (按文件名区分, 显式传参, 不做目录猜测)
输出: 一个 parquet, 含 USER_NAME + 33 个原始特征 + profile_hit

四张表与各自负责的特征 (来源定义读 feature.json, 不在本脚本硬编码):
  SDEV     HGU网络设备数据   key USER_NAME               ->  5 个特征
  IGW      IGW基础数据       key USER_NAME               -> 10 个特征
  HTHP     用户感知数据      key ACCOUNTNUMBER (明文)   -> 11 个特征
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
  3. HTHP 的 ACCOUNTNUMBER 2026-10 起为明文账号, 直接 trim 即等于 USER_NAME。
     (历史数据曾是 base64, 需 from_base64 解码; 数据方 2026-10 确认以后均推明文)
  4. 画像表无表头, join key 是 column005 (hgu_wb_account); column000 是设备ID, 不可用。
  5. 主表三表 INNER JOIN (保证 26 个主表特征都有真实值), 画像 INNER JOIN
     (只保留在画像表中找到的用户, 无画像用户不进入结果)。
  7. 地域信息从 SDEV 表透传两列 (不做特征, 仅供名单按地市分发):
       城市 <- AREA_NAME  (地市, 如 杭州市/宁波市)
       区县 <- CITY_NAME  (区县, 如 西湖区/宁海县)
     注意源表命名与直觉相反: AREA_NAME 才是地市, CITY_NAME 是区县。
     多行账号聚合与特征同规则取 MIN。老数据无这两列时用 no_geo=True 跳过。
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

import json
import sys
import time
from pathlib import Path

import duckdb
from loguru import logger
from pydantic import BaseModel, Field


class Step1IngestArgs(BaseModel):
    sdev: str = Field(description="HGU网络设备数据 CSV文件绝对路径")
    igw: str = Field(description="IGW基础数据 CSV文件绝对路径")
    hthp: str = Field(description="用户感知数据 CSV文件绝对路径")
    profile: str = Field(description="用户画像数据 CSV文件绝对路径")
    out: str = Field(description="输出 parquet 路径")
    spec: str = Field(description="特征来源定义 feature.json")
    temp_dir: str = Field(description="DuckDB 溢写目录")
    allow_dead_profile_cols: str = Field(
        default="", description="允许全为 0 的画像列(逗号分隔)"
    )
    no_geo: bool = Field(
        default=False,
        description="不提取 城市/区县 列(老数据无 AREA_NAME/CITY_NAME 时用)。默认从 SDEV 提取: 城市<-AREA_NAME, 区县<-CITY_NAME",
    )
    threads: int = Field(default=0, description="DuckDB 线程数, 0=自动")
    limit: int = Field(default=0, description="限制输出行数(仅调试)")


class DataQualityError(Exception):
    """数据质量或参数错误。run() 内部通过抛出本异常代替 die()/sys.exit()。"""


class ArgumentError(Exception):
    """CLI 参数错误。"""


def _validate(args: Step1IngestArgs):
    src = {
        "SDEV": Path(args.sdev),
        "IGW": Path(args.igw),
        "HTHP": Path(args.hthp),
        "PROFILE": Path(args.profile),
    }
    for k, fp in src.items():
        if not fp.is_file():
            raise FileNotFoundError(
                f"{k} 文件不存在: {fp}, 请检查路径是否正确, 退出预测"
            )
    if not Path(args.spec).is_file():
        raise FileNotFoundError(
            f"feature.json 不存在: {Path(args.spec)}, 请检查路径是否正确, 退出预测"
        )


def run(args: Step1IngestArgs) -> bool:
    """
    阶段1 核心流程: 读取四张原始 CSV, 产出宽表 parquet。
    所有异常直接抛出; 成功返回 True。
    """
    _validate(args)
    t_start = time.time()

    src = {
        "SDEV": Path(args.sdev),
        "IGW": Path(args.igw),
        "HTHP": Path(args.hthp),
        "PROFILE": Path(args.profile),
    }
    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    tb = spec["tables"]
    order = spec["feature_order"]
    CAT, NUM, PROF = (
        order["categorical_cols"],
        order["numeric_cols"],
        order["profile_flag_cols"],
    )
    main_feats = CAT + NUM
    pkey = spec["join_key"]["PROFILE"]

    allow_dead = {
        c.strip() for c in args.allow_dead_profile_cols.split(",") if c.strip()
    }

    # 前置校验: feature.json 的分配必须无重复无遗漏
    alloc: dict[str, str] = {}
    for name in ("SDEV", "IGW", "HTHP"):
        for f in tb[name]["features"]:
            if f in alloc:
                raise ArgumentError(
                    f"feature.json 冲突: {f} 同时属于 {alloc[f]} 和 {name}"
                )
            alloc[f] = name
    if set(alloc) != set(main_feats):
        miss = set(main_feats) - set(alloc)
        extra = set(alloc) - set(main_feats)
        raise ArgumentError(
            f"feature.json 与 feature_order 不一致 缺={miss} 多={extra}"
        )

    logger.info("=" * 68)
    logger.info("阶段1  原始 CSV 汇聚 -> 宽表 parquet")
    logger.info("=" * 68)
    for k, fp in src.items():
        logger.info(f"  {k:8s} {fp}")
        logger.info(f"           {fp.stat().st_size / 1e6:,.1f} MB")
    logger.info(f"  {'输出':8s} {args.out}")
    if allow_dead:
        logger.info(f"  {'放行':8s} 允许全为 0 的画像列: {sorted(allow_dead)}")
    logger.info(f"\n特征分配 (每个特征只属于一张表, 从根上避免重名冲突):")
    for name in ("SDEV", "IGW", "HTHP", "PROFILE"):
        fs = tb[name]["features"]
        logger.info(f"  {name:8s} {len(fs):2d} 个: {', '.join(fs)}")
    logger.info(f"  {'合计':8s} {len(main_feats) + len(PROF):2d} 个")

    con = duckdb.connect()
    con.execute(f"PRAGMA temp_directory='{args.temp_dir}'")
    con.execute("PRAGMA preserve_insertion_order=false")
    if args.threads > 0:
        con.execute(f"PRAGMA threads={args.threads}")

    def rd(path: Path, headerless: bool = False) -> str:
        if headerless:
            return (
                f"read_csv('{path}', delim='|', header=false, all_varchar=true, "
                f"sample_size=200000, ignore_errors=true)"
            )
        return f"read_csv_auto('{path}', all_varchar=true, ignore_errors=true)"

    # ---------- 各表分别提取 ----------
    logger.info(f"\n--- 各表提取 ---")
    # 地域列: 仅 SDEV 有。缺列即报错 —— 静默丢掉地域信息会让名单无法按地市分发
    geo_cols: list[str] = []
    if not args.no_geo:
        hdr = [
            r[0]
            for r in con.execute(f"DESCRIBE SELECT * FROM {rd(src['SDEV'])}").fetchall()
        ]
        miss_geo = [c for c in ("AREA_NAME", "CITY_NAME") if c not in hdr]
        if miss_geo:
            raise ArgumentError(
                f"SDEV 缺少地域列 {miss_geo}, 无法输出 城市/区县\n"
                f"        老数据如确认不需要地域信息, 显式传 no_geo=True 跳过"
            )
        geo_cols = ['MIN(AREA_NAME) AS "城市"', 'MIN(CITY_NAME) AS "区县"']
        logger.info(f"  地域列   城市<-AREA_NAME(地市)  区县<-CITY_NAME(区县)")
    stages = [
        ("s_sdev", "SDEV", "trim(USER_NAME)"),
        ("s_igw", "IGW", "trim(USER_NAME)"),
        # HTHP 的账号 2026-10 起为明文(历史数据曾为 base64, 数据方确认以后均推明文)
        ("s_hthp", "HTHP", "trim(ACCOUNTNUMBER)"),
    ]
    counts = {}
    # 确定性聚合: 数值列取 MAX(最严重观测), 非数值列取 MIN(字典序最小)。
    # 不用 ANY_VALUE —— 它对多行账号的取值不确定, 破坏预测可复现性。
    numeric_set = set(NUM)

    def agg(col: str) -> str:
        if col in numeric_set:
            # 全表按字符串读入, 故先 TRY_CAST 再取 MAX, 最后转回字符串保持列类型一致
            return f"CAST(MAX(TRY_CAST({col} AS DOUBLE)) AS VARCHAR) AS {col}"
        return f"MIN({col}) AS {col}"

    for view, name, keyexpr in stages:
        fs = tb[name]["features"]
        geo = geo_cols if name == "SDEV" else []
        inner_extra = ", AREA_NAME, CITY_NAME" if geo else ""
        geo_sql = (", " + ", ".join(geo)) if geo else ""
        t0 = time.time()
        try:
            con.execute(f"""CREATE TABLE {view} AS
                SELECT k AS USER_NAME, {", ".join(agg(c) for c in fs)}{geo_sql}
                FROM (SELECT {keyexpr} AS k, {", ".join(fs)}{inner_extra}
                      FROM {rd(src[name])})
                WHERE k IS NOT NULL AND k <> ''
                GROUP BY k""")
        except Exception as e:
            raise DataQualityError(f"{name} 提取失败: {e}") from e
        n = con.execute(f"SELECT COUNT(*) FROM {view}").fetchone()[0]
        counts[name] = n
        logger.info(
            f"  {name:8s} {len(fs):2d} 特征  {n:>11,} 账号  {time.time() - t0:6.1f}s"
        )
        if n == 0:
            raise DataQualityError(f"{name} 提取到 0 个账号, 请检查文件内容与表结构")

    # ---------- 画像 ----------
    raw_prof = [c.replace("prof_", "") for c in PROF]
    bad_allow = sorted(allow_dead - set(raw_prof))
    if bad_allow:
        raise ArgumentError(
            f"--allow-dead-profile-cols 含非画像特征列: {bad_allow}\n"
            f"  可用画像列: {raw_prof}"
        )
    t0 = time.time()
    flag = "MAX(CASE WHEN TRY_CAST({c} AS DOUBLE) > 0 THEN 1 ELSE 0 END)"

    # 质量门禁: 先检查各画像列在当期数据里是否有非零值。
    # 全为 0 说明上游采集故障 —— 该列对模型无任何区分度, 且我们无法判断
    # "真的所有用户都正常" 还是 "根本没采到"。此时预测结果会静默劣化,
    # 故直接失败退出, 由数据方修复后重跑。
    logger.info(f"\n--- 画像数据质量门禁 ---")
    sums = con.execute(f"""SELECT {
        ", ".join(f"SUM(TRY_CAST({c} AS DOUBLE))" for c in raw_prof)
    }
        FROM {rd(src["PROFILE"], True)}""").fetchone()
    dead, ok = [], []
    for c, s in zip(raw_prof, sums):
        nz = 0 if s is None else int(s)
        if nz > 0:
            ok.append((c, nz))
            logger.info(f"  {c:16s} 非零 {nz:>10,}   正常")
        else:
            dead.append(c)
            tag = "已放行" if c in allow_dead else "不合格"
            logger.info(f"  {c:16s} 非零 {0:>10,}   {tag}  <- 整列为 0")
    blockers = [c for c in dead if c not in allow_dead]
    if blockers:
        raise DataQualityError(
            f"画像数据不合格, 终止预测。\n"
            f"  以下 {len(blockers)} 个画像特征在当期数据中整列为 0(上游采集故障): "
            f"{blockers}\n"
            f"  这些特征对模型无区分度, 继续预测会产出静默劣化的名单。\n"
            f"  处理方式:\n"
            f"    1) 联系数据提供方修复采集后重跑 (推荐)\n"
            f"    2) 若确认该列长期无效且已评估影响, 显式放行:\n"
            f"       --allow-dead-profile-cols {','.join(blockers)}"
        )
    if allow_dead & set(dead):
        logger.warning(
            f"  [警告] 已放行的全零列 {sorted(allow_dead & set(dead))} "
            f"对预测无贡献, 模型实际可用特征减少"
        )

    con.execute(f"""CREATE TABLE s_prof AS
            SELECT trim({pkey}) AS USER_NAME,
                   {", ".join(flag.format(c=c) + f" AS prof_{c}" for c in raw_prof)}
            FROM {rd(src["PROFILE"], True)}
            WHERE trim({pkey}) <> '' GROUP BY 1""")
    n = con.execute("SELECT COUNT(*) FROM s_prof").fetchone()[0]
    logger.info(
        f"\n  PROFILE  {len(PROF):2d} 标志  {n:>11,} 账号  {time.time() - t0:6.1f}s  "
        f"key={pkey}"
    )
    if n == 0:
        raise DataQualityError(f"画像用 {pkey} 匹配到 0 个账号, join key 可能不正确")

    # ---------- join ----------
    logger.info(f"\n--- join (SDEV ∩ IGW ∩ HTHP ∩ PROFILE) ---")
    t0 = time.time()
    lim = f"LIMIT {args.limit}" if args.limit > 0 else ""
    geo_sel = 't0."城市", t0."区县",' if geo_cols else ""
    con.execute(f"""CREATE TABLE wide AS
        SELECT t0.USER_NAME,
               {geo_sel}
               {", ".join(main_feats)},
               {", ".join(PROF)},
               1 AS profile_hit
        FROM s_sdev t0
        INNER JOIN s_igw  t1 USING (USER_NAME)
        INNER JOIN s_hthp t2 USING (USER_NAME)
        INNER JOIN s_prof t3 USING (USER_NAME)
        {lim}""")
    N = con.execute("SELECT COUNT(*) FROM wide").fetchone()[0]
    logger.info(f"  四表交集 {N:,} 行  {time.time() - t0:.1f}s")
    if N == 0:
        raise DataQualityError("join 结果为空, 请检查四张表的账号是否可对应")

    out_fp = Path(args.out)
    out_fp.parent.mkdir(parents=True, exist_ok=True)
    con.execute(f"COPY wide TO '{out_fp}' (FORMAT PARQUET, COMPRESSION ZSTD)")

    # ---------- 校验 ----------
    logger.info(f"\n--- 校验 ---")
    con.execute(f"CREATE VIEW chk AS SELECT * FROM read_parquet('{out_fp}')")
    cols = [r[0] for r in con.execute("DESCRIBE chk").fetchall()]
    expect = (
        ["USER_NAME"]
        + (["城市", "区县"] if geo_cols else [])
        + main_feats
        + PROF
        + ["profile_hit"]
    )
    if cols != expect:
        raise DataQualityError(
            f"列结构不符\n  实际({len(cols)}): {cols}\n  预期({len(expect)}): {expect}"
        )
    logger.info(
        f"  列数 {len(cols)} = 1 键 + {len(geo_cols)} 地域 + "
        f"{len(main_feats)} 主表特征 + "
        f"{len(PROF)} 画像标志 + 1 命中标记, 顺序正确"
    )
    dup = [c for c in cols if c.endswith(("_1", "_2"))]
    if dup:
        raise DataQualityError(f"出现重名后缀列(join 串列): {dup}")
    logger.info(f"  无 _1/_2 后缀列")
    r = con.execute(
        """SELECT COUNT(*), COUNT(DISTINCT USER_NAME) FROM chk"""
    ).fetchone()
    if r is None:
        raise DataQualityError("校验查询返回空结果")
    if r[0] != r[1]:
        raise DataQualityError(f"账号不唯一: {r[0]:,} 行 / {r[1]:,} 账号")
    logger.info(f"  {r[0]:,} 行, 账号唯一")
    logger.info(f"  画像命中 {r[0]:,} (100.00%) — 仅保留有画像的用户")

    logger.info(f"\n--- 各特征非空率 ---")
    for f in main_feats:
        k = con.execute(f'SELECT COUNT("{f}") FROM chk').fetchone()[0]
        w = "  <- 全空" if k == 0 else ""
        logger.info(f"  {f:26s} {alloc[f]:5s} {k:>11,} ({k / r[0]:>6.1%}){w}")
    logger.info(f"  ---- 画像标志位触发数 ----")
    for c in PROF:
        k = int(con.execute(f'SELECT SUM("{c}") FROM chk').fetchone()[0] or 0)
        w = "  <- 全为 0" if k == 0 else ""
        logger.info(f"  {c:26s} {'PROF':5s} {k:>11,} ({k / r[0]:>6.2%}){w}")

    logger.info(
        f"\n阶段1 完成  {out_fp}  "
        f"{out_fp.stat().st_size / 1e6:,.1f} MB  总耗时 {time.time() - t_start:.1f}s"
    )
    return True
