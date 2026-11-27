"""all_scores 全量打分结果表 ORM。

对应预测流水线产出的 all_scores_{date_time_str}.parquet, 每次跑批一份全量快照,
因此表内以 data_date 区分批次。

parquet 列名 -> 表字段映射:
    USER_NAME -> user_name
    probability -> probability
    rank -> rank
    城市 -> city
    区县 -> district (存在少量 null)
    percentile -> percentile
    质差用户 -> poor_quality_user
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    DateTime,
    Float,
    Index,
    SmallInteger,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from database.schema.base import Base


class AllScores(Base):
    """全量用户打分结果。"""

    __tablename__ = "all_scores"
    __table_args__ = (
        # 同一批次内用户唯一, 防止重复导入
        UniqueConstraint("data_date", "user_name", name="uq_all_scores_date_user"),
        # 按 batch 取 Top-K / 排名查询
        Index("ix_all_scores_date_rank", "data_date", "rank"),
        # 按地市拆分查询
        Index("ix_all_scores_date_city_rank", "data_date", "city", "rank"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    data_date: Mapped[str] = mapped_column(
        String(16), comment="批次日期, 取自文件名中的 date_time_str"
    )
    user_name: Mapped[str] = mapped_column(String(64), comment="用户标识")
    probability: Mapped[float] = mapped_column(Float, comment="模型预测概率")
    rank: Mapped[int] = mapped_column(comment="按 probability 降序的全局排名")
    city: Mapped[str] = mapped_column(String(32), comment="城市")
    district: Mapped[str | None] = mapped_column(
        String(32), nullable=True, comment="区县, 少量缺失"
    )
    percentile: Mapped[float] = mapped_column(Float, comment="累计百分位 rank/N")
    poor_quality_user: Mapped[int] = mapped_column(
        SmallInteger, comment="质差用户标记 0/1, top-K 阈值内为 1"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), comment="入库时间"
    )
