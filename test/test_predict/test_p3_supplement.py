#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
p3_make_top_1k 保底补充逻辑集成测试(本地可跑, 无需 /data 等生产目录)。

用临时目录构造假的 joined_wide Top 名单 + 未来工单 CSV + 历史 real_top_1k,
monkeypatch config 路径后调用真实 run(), 校验:
  1. 70/30 基数 >= 150  -> 补 300~400, 总数 = 命中 + 补足 + 保底
  2. 70/30 基数 <  150  -> 补 200~300
  3. 边界: 基数恰 150   -> 走 300~400 档
  4. 保底池不足          -> 全取(可能为 0), 不报错
  5. 同批次日期重跑      -> 输出完全一致(种子可复现)
  6. predict_cnt        = 历史 [T-30,T-1] 出现次数 + 1
运行: .venv/bin/python test/test_predict/test_p3_supplement.py
"""

import shutil
import sys
import tempfile
from pathlib import Path

import pandas as pd

SOURCE_DIR = Path(__file__).resolve().parents[2] / "source"
sys.path.insert(0, str(SOURCE_DIR))

from config import database_settings, predict_settings  # noqa: E402
from insertdb.p3_make_top_1k import (  # noqa: E402
    SUPPLEMENT_RANGE_LARGE,
    SUPPLEMENT_RANGE_SMALL,
    SUPPLEMENT_THRESHOLD,
    Step3MakeTop1kArgs,
    run,
)

DATE = "20260728"  # 批次日 T; 工单窗口 T+1~T+7 = 0729~0804


def build_env(tmp: Path, n_top: int, n_hit: int, hist_users: list[str] | None = None):
    """在临时目录搭齐 run() 需要的三类输入, 并 patch 配置路径。"""
    res_dir = tmp / "predict_res" / DATE
    res_dir.mkdir(parents=True)
    data_dir = tmp / "data"
    data_dir.mkdir()
    db_root = tmp / "database"
    db_root.mkdir()

    # 1. joined_wide Top 名单: n_top 个用户, rank 1..n_top
    users = [f"u{i:05d}" for i in range(n_top)]
    pd.DataFrame(
        {
            "user_name": users,
            "rank": range(1, n_top + 1),
            "city": "杭州市",
            "district": "富阳区",
            "probability": [round(0.999 - i * 1e-6, 6) for i in range(n_top)],
        }
    ).to_parquet(res_dir / f"joined_wide_{DATE}.parquet", index=False)

    # 2. 未来工单 CSV(T+2 落盘): 前 n_hit 个用户产生网络质差工单
    lines = ["CUSTOMERACCOUNT,CREATETIME,TITLE"]
    lines += [
        f'"u{i:05d}","2026-07-30 10:00:00","主动服务->网络质差整治->频繁中断整治"'
        for i in range(n_hit)
    ]
    (data_dir / "D_OM_BA_WR_ORDER_INFO_MONTH_H_20260730.csv").write_text(
        "\n".join(lines), encoding="utf-8"
    )

    # 3. 历史 real_top_1k(20260701, 在 [T-30, T-1] 窗口内) 供 predict_cnt 用
    hist_users = hist_users or []
    hist_dir = db_root / "20260701"
    hist_dir.mkdir()
    pd.DataFrame({"user_name": hist_users}).to_parquet(
        hist_dir / "real_top_1k_20260701.parquet", index=False
    )

    predict_settings.PREDICT_RESULT_DIR = str(tmp / "predict_res")
    predict_settings.DATA_DIR = str(data_dir)
    database_settings.DATABASE_ROOT_DIR = str(db_root)
    predict_settings.DUCKDB_CACHE_DIR = str(tmp / "duckcache")
    return users, db_root


def read_out(db_root: Path, date: str = DATE) -> pd.DataFrame:
    return pd.read_parquet(db_root / date / f"real_top_1k_{date}.parquet")


def expect_fill(n_hit: int) -> int:
    return round(n_hit * 3 / 7)


def case(tmp: Path, tag: str, n_top: int, n_hit: int, hist_users=None):
    users, db_root = build_env(tmp, n_top, n_hit, hist_users or [])
    run(Step3MakeTop1kArgs(date_time_str=DATE))
    out = read_out(db_root)

    n_fill = min(expect_fill(n_hit), n_top - n_hit)
    base = n_hit + n_fill
    lo, hi = (
        SUPPLEMENT_RANGE_SMALL if base < SUPPLEMENT_THRESHOLD else SUPPLEMENT_RANGE_LARGE
    )
    n_sup = len(out) - base
    hit_out = set(out[out["is_work_order_hit"] == 1]["user_name"])

    assert lo <= n_sup <= hi or n_top - base < lo, (
        f"{tag}: 保底 {n_sup} 不在 [{lo},{hi}] 且非池不足"
    )
    assert hit_out == set(users[:n_hit]), f"{tag}: 命中用户应全部保留"
    assert out["user_name"].is_unique, f"{tag}: 名单内有重复用户"
    assert int(out["is_work_order_hit"].sum()) == n_hit, f"{tag}: 命中标记数错误"
    assert len(out) == n_hit + n_fill + n_sup, f"{tag}: 总数不符"
    print(
        f"  {tag:<28} 命中={n_hit:>4} 补足={n_fill:>3} 基数={base:>4}"
        f"({'<' if base < SUPPLEMENT_THRESHOLD else '>='}{SUPPLEMENT_THRESHOLD})"
        f" 保底={n_sup:>3} (随机区间{lo}~{hi}) 总数={len(out):>4}"
    )
    return out, users, db_root


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="p3_test_"))
    try:
        print("场景:")
        # A: 基数 >= 150 -> 补 300~400 (历史名单前 10 人, 验证 predict_cnt)
        out_a, users_a, _ = case(
            tmp / "a", "A 基数286>=150", 3000, 200, hist_users=[f"u{i:05d}" for i in range(10)]
        )
        pc = out_a.set_index("user_name")["predict_cnt"]
        assert pc["u00000"] == 2, "历史出现过的用户 predict_cnt 应为 2"
        assert pc["u00100"] == 1, "历史未出现的用户 predict_cnt 应为 1"

        # B: 基数 < 150 -> 补 200~300
        case(tmp / "b", "B 基数71<150", 3000, 50)

        # C: 边界 基数恰 150 -> 走 300~400 档
        case(tmp / "c", "C 边界基数=150", 3000, 105)  # fill=45, base=150

        # D: 保底池不足(全量 Top=100, 70/30 后无剩余) -> 补 0, 不报错
        out_d, _, _ = case(tmp / "d", "D 池不足全取0", 100, 70)
        assert len(out_d) == 100, "池不足时应只剩 70/30 基数"

        # E: 同日期重跑输出完全一致(种子可复现)
        tmp_e = tmp / "e1"
        build_env(tmp_e, 3000, 200)
        run(Step3MakeTop1kArgs(date_time_str=DATE))
        first = read_out(tmp_e / "database")
        tmp_e2 = tmp / "e2"
        build_env(tmp_e2, 3000, 200)
        run(Step3MakeTop1kArgs(date_time_str=DATE))
        second = read_out(tmp_e2 / "database")
        assert first["user_name"].tolist() == second["user_name"].tolist(), (
            "同批次日期重跑名单应一致"
        )
        print("  E 同日期重跑一致            ✓ (名单逐行相同)")

        print("全部断言通过 ✓")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
