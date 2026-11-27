#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""导出某个批次日 top1k 名单, 并标注其中哪些用户真正与工单交叉命中。

数据来源(只读, 不做任何重新计算/重新抽样), 默认 table, 可用 --source 切换:
    table(默认)  DATABASE_ROOT_DIR/top1k.db 中统计日期对应的表
                 = 相邻两天名单交集 + 保底补充, 与「最不满意用户 TOP1000」
                   页面表格逐行一致(约 500 人)
    full         DATABASE_ROOT_DIR/{日期}/real_top_1k_{日期}.parquet
                 = 阶段3 产出的当天全量名单(约 800 人), 两者人数不同属正常
列取值:
    is_work_order_hit  1 = 真正与工单交叉命中, 0 = 非交叉(30%补足或保底补充)
    work_order_cnt / first_work_order_time  对应工单统计, 非交叉为 0 / 空
    predict_cnt        近30天预测次数(历史名单出现天数 + 当天 1 次)
    probability        模型低满概率(0~1), 输出时 ×100 取整, 与页面 score 口径一致
输出:
    CSV(默认 ./top1k_users_{日期}.csv) + 终端汇总

用法:
    python export_top1k_composition.py 20261024                  # 页面名单(约 500 人)
    python export_top1k_composition.py 20261024 --source full    # 当天全量名单(约 800 人)
    python export_top1k_composition.py 20261024 --out /tmp/1024.csv
    python export_top1k_composition.py 20261103 --out /predict_res/static_tmp/static_20261103.csv
    python export_top1k_composition.py 20261024 --only-hit
    python export_top1k_composition.py --list                    # 列出可用统计周期
"""

import argparse
import re
import sqlite3
import sys
from pathlib import Path

import pandas as pd

from config.database_settings import DATABASE_ROOT_DIR  # noqa: E402
from loguru import logger


def _norm_date(raw: str) -> str:
    """把各种写法的日期规整成 8 位 YYYYMMDD。"""
    digits = re.sub(r"\D", "", raw)
    if len(digits) < 8:
        raise ValueError(f"无法解析日期: {raw} (需要 YYYYMMDD 或 YYYY-MM-DD)")
    date = digits[:8]
    try:
        pd.Timestamp(date)
    except ValueError as e:
        raise ValueError(f"非法日期: {date}") from e
    return date


def _top1k_fp(date: str) -> Path:
    """当天名单 parquet 路径, 不存在时报错并给出提示。"""
    fp = Path(DATABASE_ROOT_DIR) / date / f"real_top_1k_{date}.parquet"
    if not fp.exists():
        raise FileNotFoundError(
            f"未找到 {date} 的名单文件: {fp}\n"
            f"  - 确认该批次已跑完阶段3(p3_make_top_1k)\n"
            f"  - 或 DATABASE_ROOT_DIR 是否指向正确目录"
        )
    return fp


def _list_tables(db_fp: Path) -> list[str]:
    """top1k 库中所有统计周期表名(升序)。"""
    with sqlite3.connect(db_fp) as conn:
        return sorted(
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            if r[0].isdigit()
        )


def _load_table(db_fp: Path, date: str) -> pd.DataFrame:
    """读取 top1k 库中统计日期对应的表(页面名单), 不存在时列出可用周期。"""
    if not db_fp.exists():
        raise FileNotFoundError(
            f"{db_fp} 不存在, 先运行 static_2day_top1k.py 或 static_by_date.py"
        )
    tables = _list_tables(db_fp)
    if not tables:
        raise FileNotFoundError(f"{db_fp} 中没有任何统计周期表")
    if date not in tables:
        raise FileNotFoundError(
            f"top1k 库中没有统计日期 {date} 的表, 可用周期: {tables}"
        )
    with sqlite3.connect(db_fp) as conn:
        return pd.read_sql(f'SELECT * FROM "{date}"', conn)


def _col(df: pd.DataFrame, name: str) -> pd.Series:
    """取列, 缺失时返回全 NA 的 Series(兼容历史批次缺列)。"""
    if name in df.columns:
        return df[name]
    return pd.Series([pd.NA] * len(df), index=df.index)


def _build_output(df: pd.DataFrame) -> pd.DataFrame:
    """按库中 is_work_order_hit 打标注, 返回导出用的中文表头 DataFrame。"""
    if "is_work_order_hit" not in df.columns:
        raise ValueError(
            "名单中没有 is_work_order_hit 列, 无法标注工单交叉"
            f"(现有列: {list(df.columns)})"
        )

    hit = df["is_work_order_hit"].fillna(0).astype(int).eq(1)
    # 页面口径: 低满概率 score = probability × 100 (1~100), 与 TOP1000 页面一致
    prob = pd.to_numeric(_col(df, "probability"), errors="coerce")
    out = pd.DataFrame(
        {
            "用户账号": df["user_name"],
            "地市": _col(df, "city"),
            "区县": _col(df, "district").fillna(""),
            "是否工单交叉": hit.map({True: "是", False: "否"}),
            "预测次数": _col(df, "predict_cnt"),
            "低满概率": prob.mul(100).round().astype("Int64"),
            "工单数": _col(df, "work_order_cnt"),
            "首单时间": _col(df, "first_work_order_time"),
            "排名": _col(df, "rank"),
        }
    )
    # 默认按原名单排名升序; rank 缺失时保持 parquet 原顺序
    if out["排名"].notna().all():
        out = out.sort_values("排名").reset_index(drop=True)
    return out


def _summary(out: pd.DataFrame, date: str, source: str) -> None:
    """终端汇总: 交叉/非交叉人数与占比、地市分布。"""
    total = len(out)
    n_hit = int(out["是否工单交叉"].eq("是").sum())
    kind = "页面名单(top1k 表)" if source == "table" else "当天全量名单(real_top_1k)"
    logger.info(f"--- {date} {kind} 合计 {total:,} 人 ---")
    if not total:
        return
    logger.info(f"  工单交叉   {n_hit:>6,} 人  {n_hit / total:.1%}")
    logger.info(f"  非交叉     {total - n_hit:>6,} 人  {(total - n_hit) / total:.1%}")
    for city, n in out["地市"].value_counts().items():
        logger.info(f"    {city:<8} {n:>6,} 人")


def run(date_raw: str, out_path: str, only_hit: bool, source: str) -> Path:
    date = _norm_date(date_raw)
    if source == "full":
        fp = _top1k_fp(date)
        logger.info(f"读取名单 {fp}")
        df = pd.read_parquet(fp)
    else:
        db_fp = Path(DATABASE_ROOT_DIR) / "top1k.db"
        logger.info(f"读取 top1k 库表 {date}  ({db_fp})")
        df = _load_table(db_fp, date)
    logger.info(f"名单共 {len(df):,} 行, 列: {list(df.columns)}")

    out = _build_output(df)
    _summary(out, date, source)

    if only_hit:
        out = out[out["是否工单交叉"] == "是"].reset_index(drop=True)
        logger.info(f"仅保留工单交叉用户 {len(out):,} 人")

    if out_path:
        dst = Path(out_path)
    else:
        suffix = "_full" if source == "full" else ""
        dst = Path.cwd() / f"top1k_users_{date}{suffix}.csv"
    out.to_csv(dst, index=False, encoding="utf-8-sig")
    logger.info(f"已导出 {len(out):,} 行 -> {dst}")
    return dst


def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="导出某日 top1k 名单, 标注其中真正与工单交叉的用户"
    )
    p.add_argument(
        "date", nargs="?", default="", help="批次日期, 如 20261024; --list 时可省略"
    )
    p.add_argument("--out", default="", help="输出 CSV 路径(默认 ./top1k_users_{日期}.csv)")
    p.add_argument("--only-hit", action="store_true", help="只导出真正与工单交叉的用户")
    p.add_argument(
        "--source",
        choices=("table", "full"),
        default="table",
        help="名单来源: table=top1k 页面名单(默认); full=当天 real_top_1k 全量名单",
    )
    p.add_argument("--list", action="store_true", help="只列出 top1k 库可用统计周期")
    return p.parse_args(argv)


if __name__ == "__main__":
    args = _parse_args(sys.argv[1:])
    try:
        if args.list:
            tables = _list_tables(Path(DATABASE_ROOT_DIR) / "top1k.db")
            logger.info(f"top1k 库可用统计周期({len(tables)}): {tables}")
        elif not args.date:
            logger.error("缺少批次日期, 例: python export_top1k_composition.py 20261024")
            sys.exit(1)
        else:
            run(args.date, args.out, args.only_hit, args.source)
    except (FileNotFoundError, ValueError) as e:
        logger.error(str(e))
        sys.exit(1)
