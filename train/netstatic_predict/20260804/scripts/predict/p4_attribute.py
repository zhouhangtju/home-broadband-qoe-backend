#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生产归因流水线 · 阶段 4: 逐用户归因

上游: predict_pipeline/p3_predict.py  (Top-K 名单)
输入: p3 输出的名单 parquet/csv + 训练数据 parquet(用于标定命中率)
输出: 逐用户归因 CSV/parquet, 每行一户, 含可现场核查的证据链

────────────────────────────────────────────────────────────────────────
归因的 7 条规则 (由业务指定, 不增不减)

  规则            条件                    历史命中率  提升   判定
  光功率<-24      PONRXPOWER < -24         21.67%   2.17x  有效
  弱光标记        prof_column008 > 0       73.11%   7.31x  有效
  掉线>0          DISCONN_CNT > 0          69.00%   6.90x  有效
  路由器低速率    prof_column082 > 0       46.51%   4.65x  有效
  组网低协商      prof_column120 > 0       42.44%   4.24x  有效
  丢包>1%         LOSTPCK_RATE > 0.01       9.66%   0.97x  无区分度
  路由器弱覆盖    prof_column086 > 0        9.48%   0.95x  无区分度

命中率 = 训练数据中满足该条件的用户里, 真实为"不满意"的比例。
提升 = 命中率 / 基线正类率(10.00%)。

最后两条经 Wilson 95% 置信区间检验, 区间跨越基线(丢包 [9.26%,10.08%],
弱覆盖 [8.26%,10.84%]), 与随机不可区分。业务要求保留输出, 故本脚本:
  - 仍然计算并输出这两条
  - 但标注 参考性=参考, 不计入"有效证据数", 不参与故障类型判定与置信分级
  - 证据文案中明示"该指标在历史数据中无区分度, 仅供参考"
这样既满足业务要求, 又不会让装维把它当派单依据。

────────────────────────────────────────────────────────────────────────
设计原则 —— 归因必须可被现场证伪

  1. 每条证据 = 客观实测值 + 判定阈值 + 该阈值的历史命中率
  2. 不用模型分数当证据(循环论证), 模型分数只用于排序
  3. 置信等级由"该用户命中的证据组合"在训练数据中的实测命中率决定,
     不是主观判断, 也不是规则权重的加总
  4. 每户写明"若现场核查不符, 说明什么" —— 可证伪才可信

阈值依据分三档, 输出中逐条标注:
  设备事实  千兆口应协商 1000Mbps, 协商 100 即为降速 —— 无需统计即成立
  行业标准  PON 接收灵敏度告警线 -27dBm; -24dBm 为劣化预警线
  数据标定  由训练数据实测命中率支撑

────────────────────────────────────────────────────────────────────────
退出码: 0 成功 / 2 参数或文件错误 / 3 数据质量不达标

用法:
  python p4_attribute.py \
    --in    /path/top0.1pct_20260728.parquet \
    --train /path/train_data/train_features.parquet \
    --out   /path/逐用户归因_20260728.csv

  # 跳过命中率标定(不推荐, 置信等级将全部为"待核")
  python p4_attribute.py --in ... --out ... --no-calibrate
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

EXIT_OK, EXIT_ARG, EXIT_DATA = 0, 2, 3

# 名单中必须存在的列 —— 缺任何一个都无法归因
REQUIRED = [
    "USER_NAME", "probability", "rank",
    "PONRXPOWER", "DISCONN_CNT", "LOSTPCK_RATE",
    "prof_column008", "prof_column082", "prof_column120", "prof_column086",
]

# 光功率阈值 (dBm)
PON_ALARM = -27.0      # PON 接收灵敏度告警线(行业标准)
PON_WARN = -24.0       # 劣化预警线(业务指定的归因阈值)

# 丢包阈值
LOSS_THR = 0.01

# 置信等级的命中率分界 —— 由训练数据实测的组合命中率决定
LVL_HIGH = 0.50        # 组合命中率 >= 50% -> 高
LVL_MID = 0.25         # >= 25% -> 中, 否则 低


def log(m: str = "") -> None:
    print(m, flush=True)


def die(code: int, msg: str) -> None:
    print(f"[ERROR] {msg}", file=sys.stderr, flush=True)
    sys.exit(code)


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson 得分区间 —— 小样本比例的置信区间, 优于正态近似。"""
    import numpy as np
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    c = z * z / n
    ctr = (p + c / 2) / (1 + c)
    half = z * ((p * (1 - p) / n + c / (4 * n)) ** 0.5) / (1 + c)
    return max(0.0, ctr - half), min(1.0, ctr + half)


# ────────────────────────── 规则定义 ──────────────────────────
# effective=False 的规则仍输出, 但不计入有效证据数/故障分类/置信分级
def build_rules():
    return [
        dict(
            key="弱光标记", col="prof_column008", group="光路",
            effective=True, basis="数据标定",
            cond=lambda D: D["p008"] > 0,
            ev=lambda r: "画像弱光标记=1（上游系统已判定光信号弱）",
            chk="用光功率计测 ONU 接收光功率",
            nc="实测光功率正常（高于 -24dBm）则该画像标记为误报",
        ),
        dict(
            key="掉线", col="DISCONN_CNT", group="稳定性",
            effective=True, basis="数据标定",
            cond=lambda D: D["dis"] > 0,
            ev=lambda r: f"记录掉线 {r['dis']:.0f} 次（正常应为 0 次）",
            chk="查设备日志掉线记录",
            nc="设备日志无掉线记录则采集数据有误",
        ),
        dict(
            key="路由器低速率", col="prof_column082", group="端口",
            effective=True, basis="数据标定",
            cond=lambda D: D["p082"] > 0,
            ev=lambda r: "画像标记：路由器接收速率偏低",
            chk="查路由器实际协商速率与吞吐",
            nc="速率正常则该画像标记为误报",
        ),
        dict(
            key="组网低协商", col="prof_column120", group="端口",
            effective=True, basis="数据标定",
            cond=lambda D: D["p120"] > 0,
            ev=lambda r: "画像标记：组网路由器 WAN 口协商速率偏低",
            chk="查看组网路由器 WAN 口协商速率",
            nc="协商为 1000Mbps 则该画像标记为误报",
        ),
        dict(
            key="光功率劣化", col="PONRXPOWER", group="光路",
            effective=True, basis="行业标准",
            cond=lambda D: D["rx"] < PON_WARN,
            ev=lambda r: _pon_text(r["rx"]),
            chk="用光功率计测 ONU 接收光功率",
            nc=f"实测高于 {PON_WARN:.0f}dBm 则采集数据有误",
            # 该规则跨两个量级不同的档位, 命中率差异大(告警线内外相差 3 倍以上),
            # 用统一命中率会低估严重劣化户。按实测值动态选择对应档位的标定值。
            sub_bands=[
                ("光功率劣化·跌破告警线", lambda D: D["rx"] < PON_ALARM),
                ("光功率劣化·预警区间",
                 lambda D: (D["rx"] >= PON_ALARM) & (D["rx"] < PON_WARN)),
            ],
            band_of=lambda r: ("光功率劣化·跌破告警线" if r["rx"] < PON_ALARM
                               else "光功率劣化·预警区间"),
        ),
        # ↓↓↓ 以下两条历史无区分度, 仅作参考输出 ↓↓↓
        dict(
            key="丢包偏高", col="LOSTPCK_RATE", group="稳定性",
            effective=False, basis="经验阈值",
            cond=lambda D: D["lost"] > LOSS_THR,
            ev=lambda r: f"丢包率 {r['lost']:.2%}，超出 {LOSS_THR:.0%} 经验阈值"
                         f"（注：该指标在历史数据中无区分度，仅供参考）",
            chk="现场 ping 测试丢包率",
            nc="实测丢包正常则问题可能已自愈",
        ),
        dict(
            key="路由器弱覆盖", col="prof_column086", group="无线",
            effective=False, basis="上游标记",
            cond=lambda D: D["p086"] > 0,
            ev=lambda r: "画像标记：路由器无线覆盖弱"
                         "（注：该指标在历史数据中无区分度，仅供参考）",
            chk="分房间测 WiFi 信号强度",
            nc="各房间信号良好则该画像标记为误报",
        ),
    ]


def _pon_text(rx: float) -> str:
    """光功率证据文案。

    分两档: 跌破告警线 -27 是硬故障; -27~-24 是劣化预警。
    不用"较正常值 -18 低 X dB"的说法 —— 实测满意用户中位数 -18.4、
    不满意 -18.5, 中位数附近无区分度, 该表述看似量化实则无诊断价值。
    改用"低于 99% 的满意用户"(满意用户 p1 = -24.9dBm) 作为参照。
    """
    if rx < PON_ALARM:
        return (f"光接收功率 {rx:.1f} dBm，已跌破 PON 告警线 "
                f"{PON_ALARM:.0f} dBm（低于 99% 的满意用户）")
    return (f"光接收功率 {rx:.1f} dBm，低于劣化预警线 {PON_WARN:.0f} dBm"
            f"（满意用户中仅 1% 低于 -24.9 dBm）")


# 故障类型: 只由有效证据的 group 决定
DISPOSE = {
    "光路衰减": "检查入户光纤有无弯折/挤压，清洁光纤接头与法兰盘，必要时重做熔接",
    "端口协商降速": "检查网线规格（需 Cat5e 及以上）与水晶头，更换网线或重新压接；"
                    "核对端口协商模式",
    "链路不稳定": "排查光路与线路接头，检查 OLT 侧端口状态，必要时更换光猫",
    "光路+端口": "先测光功率确认光路，再查网线与端口协商；两项均需处理",
    "无有效证据": "本户无历史验证有效的客观异常，建议先远程核查再决定是否上门",
}


def classify(groups: set) -> str:
    optical, port, stab = "光路" in groups, "端口" in groups, "稳定性" in groups
    if optical and port:
        return "光路+端口"
    if optical:
        return "光路衰减"
    if port:
        return "端口协商降速"
    if stab:
        return "链路不稳定"
    return "无有效证据"


def main() -> int:
    ap = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="逐用户归因: 为 Top-K 名单生成可现场核查的证据链")
    ap.add_argument("--in", dest="src", required=True,
                    help="上游 p3_predict.py 输出的名单 (parquet 或 csv)")
    ap.add_argument("--train", default="",
                    help="训练数据 parquet, 用于标定历史命中率。"
                         "必须是**未标准化**的原始值(train_labeled.parquet), "
                         "不能用 train_features.parquet。不传则等同 --no-calibrate")
    ap.add_argument("--out", required=True, help="输出路径 (.csv 或 .parquet)")
    ap.add_argument("--no-calibrate", action="store_true",
                    help="跳过命中率标定, 置信等级全部为'待核'(不推荐)")
    ap.add_argument("--min-combo-n", type=int, default=30,
                    help="证据组合的最小样本数, 低于此值不用于置信分级, 默认 30")
    ap.add_argument("--also-parquet", action="store_true",
                    help="输出 csv 的同时另存一份 parquet")
    args = ap.parse_args()
    t0 = time.time()

    try:
        import numpy as np
        import pandas as pd
    except ImportError as e:
        die(EXIT_ARG, f"缺少依赖: {e}")

    src_fp, out_fp = Path(args.src), Path(args.out)
    if not src_fp.is_file():
        die(EXIT_ARG, f"输入名单不存在: {src_fp}")

    # ---------- 读名单 ----------
    try:
        t = (pd.read_parquet(src_fp) if src_fp.suffix == ".parquet"
             else pd.read_csv(src_fp))
    except Exception as e:
        die(EXIT_ARG, f"读取名单失败: {e}")
    n = len(t)
    if n == 0:
        die(EXIT_DATA, "名单为空")
    log(f"名单 {n:,} 户  <- {src_fp.name}")

    miss = [c for c in REQUIRED if c not in t.columns]
    if miss:
        die(EXIT_ARG,
            f"名单缺少必需列: {miss}\n"
            f"        本脚本的上游是 predict_pipeline/p3_predict.py, "
            f"需其输出含原始业务值\n"
            f"        (即 p2_features.py 不能加 --no-raw)")

    num = lambda c: pd.to_numeric(t[c], errors="coerce")
    # 哨兵处理: 逐字段判断, 不能一律 -1 -> NaN。
    # 实测 PONRXPOWER 取值域 [-36.99, -5.23] 全为负, 无 -1 哨兵,
    # 若盲目把 -1 转 NaN 会误伤真实测量值; LOSTPCK_RATE 则确有 -1 哨兵。
    rx = num("PONRXPOWER")
    lost = num("LOSTPCK_RATE").mask(lambda s: s < 0)     # 负值=未采集
    dis = num("DISCONN_CNT").mask(lambda s: s < 0)
    D = pd.DataFrame({
        "rx": rx, "lost": lost, "dis": dis.fillna(0),
        "p008": num("prof_column008").fillna(0),
        "p082": num("prof_column082").fillna(0),
        "p120": num("prof_column120").fillna(0),
        "p086": num("prof_column086").fillna(0),
    })
    n_rx_na = int(D.rx.isna().sum())
    if n_rx_na:
        log(f"  [注意] {n_rx_na:,} 户光功率缺失, 该项证据对其不适用")

    RULES = build_rules()
    # 逐规则求命中掩码 (向量化, 6 千~百万行都能跑)
    hit = {}
    for ru in RULES:
        m = ru["cond"](D)
        hit[ru["key"]] = np.asarray(
            m.fillna(False) if hasattr(m, "fillna") else m, dtype=bool)

    log(f"\n--- 规则命中 (名单内) ---")
    for ru in RULES:
        k = int(hit[ru["key"]].sum())
        tag = "" if ru["effective"] else "  [参考, 不计入有效证据]"
        log(f"  {ru['key']:12s} {k:>7,} 户 ({k/n:>6.2%}){tag}")

    # ---------- 历史命中率标定 ----------
    calib: dict = {}
    combo_rate: dict = {}
    base_rate = None
    do_cal = not args.no_calibrate and args.train
    if do_cal:
        tr_fp = Path(args.train)
        if not tr_fp.is_file():
            die(EXIT_ARG, f"训练数据不存在: {tr_fp}")
        try:
            d = pd.read_parquet(tr_fp)
        except Exception as e:
            die(EXIT_ARG, f"读取训练数据失败: {e}")
        if "label" not in d.columns:
            die(EXIT_ARG, f"{tr_fp.name} 无 label 列, 无法标定命中率")

        # 必须是未标准化的原始值。标准化后 PONRXPOWER 落在 [-2.4, 2.4],
        # -24dBm 这类阈值在其上永远不触发, 会静默得出"命中 0 户"的错误标定,
        # 进而让所有用户的置信等级失去依据 —— 必须硬失败而非降级。
        rx_tr = pd.to_numeric(d["PONRXPOWER"], errors="coerce")
        if rx_tr.min() > -5:
            die(EXIT_ARG,
                f"{tr_fp.name} 的 PONRXPOWER 取值域 "
                f"[{rx_tr.min():.2f}, {rx_tr.max():.2f}] 不像 dBm 原始值\n"
                f"        本脚本的阈值(如 {PON_WARN:.0f}dBm)基于原始业务值, "
                f"标准化后的数据无法标定\n"
                f"        请改用未标准化的 train_labeled.parquet "
                f"(02_add_label.py 的输出)")

        y = d["label"].to_numpy()
        base_rate = float(y.mean())
        log(f"\n--- 历史命中率标定 (训练数据 {len(d):,} 行, "
            f"基线正类率 {base_rate:.2%}) ---")

        tn = lambda c: pd.to_numeric(d[c], errors="coerce")
        Dt = pd.DataFrame({
            "rx": tn("PONRXPOWER"),
            "lost": tn("LOSTPCK_RATE").mask(lambda s: s < 0),
            "dis": tn("DISCONN_CNT").mask(lambda s: s < 0).fillna(0),
            "p008": tn("prof_column008").fillna(0),
            "p082": tn("prof_column082").fillna(0),
            "p120": tn("prof_column120").fillna(0),
            "p086": tn("prof_column086").fillna(0),
        })
        log(f"  {'规则':12s} {'命中':>8s} {'命中率':>8s} "
            f"{'Wilson95%CI':>18s} {'提升':>6s}  判定")
        tr_hit = {}
        for ru in RULES:
            m = ru["cond"](Dt)
            m = np.asarray(m.fillna(False) if hasattr(m, "fillna") else m,
                           dtype=bool)
            tr_hit[ru["key"]] = m
            nn, kk = int(m.sum()), int(y[m].sum())
            if nn == 0:
                log(f"  {ru['key']:12s} {'0':>8s}  训练数据中无命中, 跳过")
                continue
            r = kk / nn
            lo, hi = wilson(kk, nn)
            sig = ("有效" if lo > base_rate else
                   ("负向" if hi < base_rate else "CI跨基线, 无区分度"))
            calib[ru["key"]] = dict(rate=r, n=nn, k=kk, lo=lo, hi=hi,
                                    lift=r / base_rate, verdict=sig)
            log(f"  {ru['key']:12s} {nn:>8,} {r:>8.2%} "
                f"[{lo:>6.2%},{hi:>6.2%}] {r/base_rate:>5.2f}x  {sig}")

            # 分档标定 —— 同一规则内部命中率差异大时, 按档位单独给出
            for bname, bcond in ru.get("sub_bands", []):
                bm = bcond(Dt)
                bm = np.asarray(bm.fillna(False) if hasattr(bm, "fillna")
                                else bm, dtype=bool)
                bn, bk = int(bm.sum()), int(y[bm].sum())
                if bn == 0:
                    continue
                br = bk / bn
                blo, bhi = wilson(bk, bn)
                calib[bname] = dict(rate=br, n=bn, k=bk, lo=blo, hi=bhi,
                                    lift=br / base_rate,
                                    verdict=("有效" if blo > base_rate
                                             else "CI跨基线"))
                log(f"    └ {bname:20s} {bn:>6,} {br:>8.2%} "
                    f"[{blo:>6.2%},{bhi:>6.2%}] {br/base_rate:>5.2f}x")

        # 证据组合的命中率 —— 置信等级的依据
        # 只用有效规则组合, 参考规则不参与
        eff_keys = [ru["key"] for ru in RULES if ru["effective"]]
        def combo_label(H, idx_len):
            return np.array(["|".join(k for k in eff_keys if H[k][i]) or "无"
                             for i in range(idx_len)])
        lab_tr = combo_label(tr_hit, len(d))
        vc = pd.Series(lab_tr).value_counts()
        log(f"\n  证据组合命中率 (>= {args.min_combo_n} 户的组合):")
        log(f"  {'组合':38s} {'户数':>7s} {'命中率':>8s} {'CI下界':>8s} {'等级':>5s}")
        for name, cnt in vc.items():
            if cnt < args.min_combo_n:
                continue
            m = lab_tr == name
            kk = int(y[m].sum())
            r = kk / cnt
            lo, _ = wilson(kk, int(cnt))
            lvl = ("高" if r >= LVL_HIGH else
                   ("中" if r >= LVL_MID else "低"))
            combo_rate[name] = dict(rate=r, n=int(cnt), lo=lo, lvl=lvl)
            log(f"  {name[:38]:38s} {cnt:>7,} {r:>8.2%} {lo:>8.2%} {lvl:>5s}")
    else:
        log(f"\n--- 跳过命中率标定 (置信等级将全部为'待核') ---")

    # ---------- 逐户生成 ----------
    log(f"\n--- 逐户归因 ---")
    eff_keys = [ru["key"] for ru in RULES if ru["effective"]]
    rules_by_key = {ru["key"]: ru for ru in RULES}
    rows = []
    for i in range(n):
        r = D.iloc[i]
        # 有效证据与参考证据分开
        eff = [ru for ru in RULES if ru["effective"] and hit[ru["key"]][i]]
        ref = [ru for ru in RULES if not ru["effective"] and hit[ru["key"]][i]]
        def cal_of(ru):
            """取该规则对本户适用的标定值 —— 有分档则用对应档位。"""
            if "band_of" in ru:
                b = calib.get(ru["band_of"](r))
                if b:
                    return b
            return calib.get(ru["key"])

        # 有效证据按对本户适用的历史命中率降序 —— 而非人为权重
        eff.sort(key=lambda ru: -(cal_of(ru) or {}).get("rate", 0))
        groups = {ru["group"] for ru in eff}
        ftype = classify(groups)

        # 置信等级: 查该用户的证据组合在训练数据中的实测命中率
        cl = "|".join(k for k in eff_keys if hit[k][i]) or "无"
        if cl in combo_rate:
            c = combo_rate[cl]
            lvl = c["lvl"]
            basis = (f"历史同组合 {c['n']:,} 户实测 {c['rate']:.1%}"
                     f"（95%CI下界 {c['lo']:.1%}）")
        elif eff and cal_of(eff[0]):
            c = cal_of(eff[0])
            lvl = ("高" if c["rate"] >= LVL_HIGH else
                   ("中" if c["rate"] >= LVL_MID else "低"))
            basis = (f"该组合历史样本不足 {args.min_combo_n} 户，"
                     f"按主证据「{eff[0]['key']}」历史 {c['n']:,} 户实测 "
                     f"{c['rate']:.1%}")
        else:
            lvl, basis = "待核", "无同类历史样本"

        def fmt(ru, j):
            # 证据链只保留现象描述, 不再拼接 [历史命中率 x, y x] 统计后缀
            return f"{j}) {ru['ev'](r)}"

        ev_eff = "；".join(fmt(ru, j + 1) for j, ru in enumerate(eff))
        ev_ref = "；".join(ru["ev"](r) for ru in ref)
        chk = "；".join(dict.fromkeys(ru["chk"] for ru in eff)) or \
              "；".join(dict.fromkeys(ru["chk"] for ru in ref))
        nc = eff[0]["nc"] if eff else (
            "本户无历史验证有效的客观异常，归因不成立，建议远程核查")

        rows.append({
            "宽带账号": t.USER_NAME.iloc[i],
            "名单排名": int(t["rank"].iloc[i]),
            "模型分数": round(float(t.probability.iloc[i]), 6),
            "主要故障类型": ftype,
            "置信等级": lvl,
            "置信依据": basis,
            "有效证据数": len(eff),
            "归因证据链": ev_eff or "无有效证据",
            "参考项": ev_ref or "",
            "现场核查项": chk,
            "若核查不符说明": nc,
            "处置建议": DISPOSE.get(ftype, DISPOSE["无有效证据"]),
            # 原始指标供技术复核
            "光接收功率dBm": r["rx"],
            "掉线次数": int(r["dis"]),
            "丢包率": r["lost"],
            "弱光标记": int(r["p008"]),
            "路由器低速率标记": int(r["p082"]),
            "组网低协商标记": int(r["p120"]),
            "路由器弱覆盖标记": int(r["p086"]),
        })
        if (i + 1) % 200_000 == 0:
            log(f"  已处理 {i+1:,} / {n:,}")

    out = pd.DataFrame(rows)
    # 排序: 置信等级 -> 有效证据数 -> 名单排名
    out["_o"] = out.置信等级.map({"高": 0, "中": 1, "低": 2, "待核": 3}).fillna(9)
    out = out.sort_values(["_o", "有效证据数", "名单排名"],
                          ascending=[True, False, True]).drop(columns="_o")

    # SHAP 依据若上游提供则附上(仅供技术复核, 不作为业务证据)
    for c in ("top5_factors", "预测依据_top5"):
        if c in t.columns:
            m = dict(zip(t.USER_NAME, t[c]))
            out["模型SHAP依据"] = out.宽带账号.map(m)
            break

    # ---------- 校验 ----------
    if len(out) != n:
        die(EXIT_DATA, f"输出行数 {len(out):,} != 输入 {n:,}")
    if out.宽带账号.duplicated().any():
        die(EXIT_DATA, "输出账号不唯一")

    out_fp.parent.mkdir(parents=True, exist_ok=True)
    if out_fp.suffix == ".parquet":
        out.to_parquet(out_fp, index=False, compression="zstd")
    else:
        out.to_csv(out_fp, index=False)
    if args.also_parquet and out_fp.suffix != ".parquet":
        out.to_parquet(out_fp.with_suffix(".parquet"), index=False,
                       compression="zstd")

    # ---------- 报告 ----------
    log(f"\n=== 归因结果 ===")
    log(f"  {len(out):,} 户 x {out.shape[1]} 列 -> {out_fp}")
    log(f"\n故障类型分布:")
    for k, v in out.主要故障类型.value_counts().items():
        log(f"  {k:12s} {v:>7,} ({v/n:>6.2%})")
    log(f"\n置信等级分布:")
    for k in ("高", "中", "低", "待核"):
        v = int((out.置信等级 == k).sum())
        if v:
            log(f"  {k:4s} {v:>7,} ({v/n:>6.2%})")
    log(f"\n有效证据数分布:")
    for k, v in out.有效证据数.value_counts().sort_index().items():
        log(f"  {k} 项 {v:>7,} ({v/n:>6.2%})")
    z = int((out.有效证据数 == 0).sum())
    if z:
        log(f"\n  [重要] {z:,} 户 ({z/n:.2%}) 无有效证据 —— 这些户的入选"
            f"仅由模型排序决定,")
        log(f"         无法给出可现场核查的理由, 已标注'无有效证据'。"
            f"建议先远程核查。")
    else:
        log(f"\n  全部 {n:,} 户均有至少 1 项历史验证有效的客观证据。")

    log(f"\n耗时 {time.time()-t0:.1f}s")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
