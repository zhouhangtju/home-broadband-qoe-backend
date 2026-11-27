#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
一次性迁移脚本: 剥离存量 joined_wide 库 evidence_chain 中的统计后缀。

背景:
    p4_attribute.py 已改为证据链不拼接 "[历史命中率 x%, y yyx]" 后缀,
    但该文案在跑批时写死进 joined_wide_{date}.db 的 evidence_chain 列。
    本脚本把历史库中的旧文本就地更新为新格式, 使详情页无需重跑 p4。

规则:
    扫描 DATABASE_ROOT_DIR/*/joined_wide_*.db, 对 top_users_wide 表的
    evidence_chain 执行正则替换: 去掉所有 "[历史命中率 ...]" 段。
    更新前后文本相同的行不写回; 全程无 DDL, 可重复执行。

用法:
    .venv/bin/python migrate_strip_evidence_suffix.py [--dry-run]
"""

import argparse
import re
import sqlite3
import time
from pathlib import Path

from config.database_settings import DATABASE_ROOT_DIR  # noqa: E402
from loguru import logger

# 旧统计后缀: [历史命中率 79.8%, 7.98x] (中/英文括号内容均不跨段)
SUFFIX_RE = re.compile(r"\s*\[历史命中率 [^\]]*\]")


def _strip(text: str) -> tuple[str, bool]:
    """返回 (新文本, 是否有变化)。"""
    new = SUFFIX_RE.sub("", text)
    return new, new != text


def run(dry_run: bool = False) -> bool:
    t0 = time.time()
    root = Path(DATABASE_ROOT_DIR)
    dbs = sorted(root.glob("*/joined_wide_*.db"))
    if not dbs:
        raise FileNotFoundError(f"{root} 下没有任何 joined_wide_*.db")
    logger.info(f"共 {len(dbs)} 个 joined_wide 库, dry_run={dry_run}")

    for db_fp in dbs:
        with sqlite3.connect(db_fp) as conn:
            tables = [
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            ]
            for table in tables:
                cols = {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')}
                if "evidence_chain" not in cols:
                    continue
                rows = conn.execute(
                    f'SELECT rowid, evidence_chain FROM "{table}"'
                    f" WHERE evidence_chain LIKE '%[历史命中率%'"
                ).fetchall()
                if dry_run:
                    logger.info(f"  [dry-run] {db_fp.name}/{table}: 将更新 {len(rows)} 行")
                    continue
                updates = [
                    (_strip(text)[0], rowid)
                    for rowid, text in rows
                    if _strip(text)[1]
                ]
                conn.executemany(
                    f'UPDATE "{table}" SET evidence_chain = ? WHERE rowid = ?',
                    updates,
                )
                logger.info(
                    f"  {db_fp.name}/{table}: 剥离后缀 {len(updates)}/{len(rows)} 行"
                )

    logger.info(f"完成  总耗时 {time.time() - t0:.1f}s")
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="剥离 evidence_chain 统计后缀(幂等)")
    parser.add_argument(
        "--dry-run", action="store_true", help="只统计将更新的行数, 不写库"
    )
    run(parser.parse_args().dry_run)
