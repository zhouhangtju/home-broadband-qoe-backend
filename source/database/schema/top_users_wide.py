"""top_users_wide 质差用户明细宽表 ORM。

数据来源: p3_wide_{date}.parquet (Top-K 用户 + 设备/网络指标)
         INNER JOIN p4_wide_{date}.parquet (故障归因) ON p3.USER_NAME = p4.宽带账号
两表按用户 1:1 对齐, join 后每批一份, 以 data_date 区分批次。

p3_wide 列名映射:
    USER_NAME -> user_name          MANUFACTURER -> manufacturer
    MODEL -> model                  SUBDEVICEWLANRADIOTYPE -> wlan_radio_type
    SSIDENABLE -> ssid_enable       SUBDEVICELENGTH -> subdevice_length
    SUBDEVICEMAXTXRATE -> subdevice_max_tx_rate
    SUBDEVICEMAXRXRATE -> subdevice_max_rx_rate
    LANNEGBITRATE -> lan_neg_bitrate    RUNINGTIME -> running_time
    CPURATE -> cpu_rate             RAMRATE -> ram_rate
    PONTXPOWER -> pon_tx_power      PONRXPOWER -> pon_rx_power
    INTERFERENCEPERCENT_35 -> interference_percent_35
    INTERFERENCEPERCENT_CNT -> interference_percent_cnt
    USOFF_UR_CNT -> usoff_ur_cnt    WEAKWIFI_RATE -> weakwifi_rate
    OLT_UP_PEAK_BW_UTIL -> olt_up_peak_bw_util
    OLT_PON_PEAK_BW_UTIL -> olt_pon_peak_bw_util
    DISCONN_CNT -> disconn_cnt      DISCONN_MORE_CNT -> disconn_more_cnt
    TCP_GT300_RATE -> tcp_gt300_rate    LOSTPCK_RATE -> lostpck_rate
    VD_WIFISIGNALSTRENGTH -> vd_wifi_signal_strength
    prof_column* -> 原名保留        城市 -> city    区县 -> district

p4_wide 列名映射:
    宽带账号 -> user_name(join 键)   名单排名 -> rank(与 p3 rank 完全一致, 去重)
    模型分数 -> model_score          主要故障类型 -> main_fault_type
    置信等级 -> confidence_level     置信依据 -> confidence_basis
    有效证据数 -> valid_evidence_count    归因证据链 -> evidence_chain
    弱光标记 -> weak_light_flag          路由器低速率标记 -> router_low_rate_flag
    组网低协商标记 -> mesh_low_protocol_flag
    路由器弱覆盖标记 -> router_weak_coverage_flag

p4 丢弃列(与 p3 侧字段一致, 已由 p3 侧字段承载):
    城市/区县、名单排名(=rank)、掉线次数(=disconn_cnt)、丢包率(=lostpck_rate)、
    模型SHAP依据(=top5_factors)、模型分数(与 probability 仅差 5e-7 量级浮点噪声)、
    光接收功率dBm(与 pon_rx_power 仅差 <1e-9 量级浮点噪声)

注意: 弱光标记等归因标记是 p4 重新判定的结果, 与 prof_column* 画像列语义不同, 两套均保留。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    DateTime,
    Float,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from database.schema.base import Base


class TopUsersWide(Base):
    """质差用户(Top-K)明细宽表: 打分 + 设备网络指标 + 故障归因。"""

    __tablename__ = "top_users_wide"
    __table_args__ = (
        UniqueConstraint("data_date", "user_name", name="uq_top_users_wide_date_user"),
        Index("ix_top_users_wide_date_rank", "data_date", "rank"),
        Index("ix_top_users_wide_date_city_rank", "data_date", "city", "rank"),
        Index("ix_top_users_wide_date_fault", "data_date", "main_fault_type"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    data_date: Mapped[str] = mapped_column(
        String(16), comment="批次日期, 取自文件名中的 date_time_str"
    )

    # ---- 打分信息 (p3) ----
    user_name: Mapped[str] = mapped_column(String(64), comment="用户标识/宽带账号")
    probability: Mapped[float] = mapped_column(Float, comment="模型预测概率")
    rank: Mapped[int] = mapped_column(comment="名单内排名, 即 p4 名单排名")
    percentile: Mapped[float] = mapped_column(Float, comment="累计百分位")
    city: Mapped[str] = mapped_column(String(32), comment="城市")
    district: Mapped[str | None] = mapped_column(String(32), nullable=True, comment="区县")

    # ---- 设备信息 (p3, 源数据为字符串, 入库时转为数值) ----
    manufacturer: Mapped[str | None] = mapped_column(
        String(16), comment="厂商编码", nullable=True
    )
    model: Mapped[str | None] = mapped_column(String(64), comment="设备型号", nullable=True)
    wlan_radio_type: Mapped[str | None] = mapped_column(
        String(32), comment="WIFI 制式, 如 2.4G / 5G,2.4G", nullable=True
    )
    ssid_enable: Mapped[str | None] = mapped_column(
        String(8), comment="SSID 开启状态", nullable=True
    )
    subdevice_length: Mapped[float | None] = mapped_column(
        Float, comment="子设备数量/长度", nullable=True
    )
    subdevice_max_tx_rate: Mapped[float | None] = mapped_column(
        Float, comment="子设备最大发送速率", nullable=True
    )
    subdevice_max_rx_rate: Mapped[float | None] = mapped_column(
        Float, comment="子设备最大接收速率", nullable=True
    )
    lan_neg_bitrate: Mapped[float | None] = mapped_column(
        Float, comment="WAN/LAN 口协商速率", nullable=True
    )
    running_time: Mapped[float | None] = mapped_column(
        Float, comment="运行时长", nullable=True
    )

    # ---- 网络指标 (p3) ----
    cpu_rate: Mapped[float | None] = mapped_column(Float, comment="CPU 占用率", nullable=True)
    ram_rate: Mapped[float | None] = mapped_column(Float, comment="内存占用率", nullable=True)
    pon_tx_power: Mapped[float | None] = mapped_column(
        Float, comment="光发送功率 dBm", nullable=True
    )
    pon_rx_power: Mapped[float | None] = mapped_column(
        Float, comment="光接收功率 dBm", nullable=True
    )
    interference_percent_35: Mapped[float | None] = mapped_column(
        Float, comment="干扰占比(35)", nullable=True
    )
    interference_percent_cnt: Mapped[int | None] = mapped_column(
        Integer, comment="干扰次数", nullable=True
    )
    usoff_ur_cnt: Mapped[int | None] = mapped_column(
        Integer, comment="异常上网记录次数", nullable=True
    )
    weakwifi_rate: Mapped[float | None] = mapped_column(
        Float, comment="弱 WIFI 占比", nullable=True
    )
    olt_up_peak_bw_util: Mapped[float | None] = mapped_column(
        Float, comment="OLT 上联峰值带宽利用率", nullable=True
    )
    olt_pon_peak_bw_util: Mapped[float | None] = mapped_column(
        Float, comment="OLT PON 口峰值带宽利用率", nullable=True
    )
    disconn_cnt: Mapped[int | None] = mapped_column(Integer, comment="掉线次数", nullable=True)
    disconn_more_cnt: Mapped[int | None] = mapped_column(
        Integer, comment="多次掉线计数(-1 为缺失哨兵值)", nullable=True
    )
    tcp_gt300_rate: Mapped[float | None] = mapped_column(
        Float, comment="TCP 时延>300ms 占比", nullable=True
    )
    lostpck_rate: Mapped[float | None] = mapped_column(Float, comment="丢包率", nullable=True)
    vd_wifi_signal_strength: Mapped[float | None] = mapped_column(
        Float, comment="视频业务 WIFI 信号强度", nullable=True
    )

    # ---- 画像标记 (p3, 0/1), 业务含义见 data/feature.json ----
    prof_column008: Mapped[int | None] = mapped_column(Integer, comment="hgu_is_rg 弱光", nullable=True)
    prof_column007: Mapped[int | None] = mapped_column(Integer, comment="hgu_is_qg 强光", nullable=True)
    prof_column082: Mapped[int | None] = mapped_column(Integer, comment="router_is_low_rxrate 路由器低接收速率", nullable=True)
    prof_column120: Mapped[int | None] = mapped_column(Integer, comment="zwroute_lowrxrate 组网路由器WAN口低协商", nullable=True)
    prof_column016: Mapped[int | None] = mapped_column(Integer, comment="hgu_wifi_rfg WIFI射频干扰", nullable=True)
    prof_column086: Mapped[int | None] = mapped_column(Integer, comment="router_is_weak_cover 路由器弱覆盖", nullable=True)

    # ---- SHAP 归因 (p3, 与 p4 模型SHAP依据完全一致) ----
    top5_factors: Mapped[str | None] = mapped_column(
        Text, comment="Top5 SHAP 归因因子", nullable=True
    )

    # ---- 故障归因 (p4) ----
    main_fault_type: Mapped[str] = mapped_column(
        String(16), comment="主要故障类型: 光路衰减/端口协商降速/光路+端口"
    )
    confidence_level: Mapped[str] = mapped_column(String(8), comment="置信等级: 高/中")
    confidence_basis: Mapped[str] = mapped_column(String(255), comment="置信依据摘要")
    valid_evidence_count: Mapped[int] = mapped_column(Integer, comment="有效证据数")
    evidence_chain: Mapped[str] = mapped_column(Text, comment="归因证据链详情")
    weak_light_flag: Mapped[int] = mapped_column(SmallInteger, comment="弱光标记 0/1")
    router_low_rate_flag: Mapped[int] = mapped_column(SmallInteger, comment="路由器低速率标记 0/1")
    mesh_low_protocol_flag: Mapped[int] = mapped_column(SmallInteger, comment="组网低协商标记 0/1")
    router_weak_coverage_flag: Mapped[int] = mapped_column(
        SmallInteger, comment="路由器弱覆盖标记 0/1"
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), comment="入库时间"
    )
