# script 目录说明

本目录存放一次性数据迁移脚本，用于就地修正 `DATABASE_ROOT_DIR` 下已有的跑批产物，避免为了文案/字段变更而整体重跑流水线。

共同特点：

- 均不在服务启动链路上，需要手动执行。
- 均支持 `--dry-run`：只打印将要变更的内容，不写任何文件/库。
- 均幂等：重复执行无副作用，已处理过的数据会被跳过。
- 均通过 `from config.database_settings import DATABASE_ROOT_DIR` 读取数据根目录，因此**需要在 `source` 目录下运行**（保证 `config` 可被导入）。

```bash
cd source
python -m script.migrate_backfill_predict_cnt --dry-run
python -m script.migrate_strip_evidence_suffix --dry-run
```

---

## migrate_backfill_predict_cnt.py

**作用**：给历史数据回填 `predict_cnt` 列，也就是「满意度TOP1000」页面表格里「近30天预测次数」那一列（导出 CSV 同名列）。

**背景**：`insertdb/p3_make_top_1k.py` 从某批次起在生产 `real_top_1k` 名单时附带 `predict_cnt`，更早的历史产物没有这一列，导致页面该列取不到值（接口返回 `null`，单元格为空白）。本脚本把该列补进历史数据。

**处理对象与规则**：

1. `DATABASE_ROOT_DIR/{日期}/real_top_1k_{日期}.parquet`
   按日期升序逐个处理，出现次数 = 该日期前 30 天窗口内各名单包含该用户的天数，最终 `predict_cnt = 出现次数 + 1`（加 1 代表当天这一次）。窗口计数只看名单是否包含用户，与名单里是否已有该列无关。
2. `DATABASE_ROOT_DIR/top1k.db` 各统计周期表
   按 `user_name` 从对应日期的 parquet 映射 `predict_cnt`（top1k 表是同日名单的子集）；对应 parquet 缺失时该行保持 `NULL`。

**跳过条件**：parquet 已有 `predict_cnt` 列 → 不重写（但仍参与后续日期的窗口计数）；`top1k.db` 的表已有该列 → 整表跳过。

> 注意：脚本第 40 行实际窗口常量为 `WINDOW_DAYS = 7`，与文件注释及文档中写的 30 天不一致，回填出来的历史值会系统性偏小（上限 8，而在线上线口径上限 31）。该脚本为幂等设计，已回填过的数据需先删除 `predict_cnt` 列或清表才能按新常量重算。

---

## migrate_strip_evidence_suffix.py

**作用**：剥离存量证据链 `evidence_chain` 文本中的历史统计后缀，使详情页无需重跑 p4 即可展示新文案。

**背景**：`insertdb/p4_attribute.py` 已改为证据链不再拼接 `[历史命中率 x%, y yyx]` 这类统计后缀，但旧文案在跑批时已写死进 `joined_wide_{date}.db` 的 `evidence_chain` 列。

**处理对象与规则**：

- 扫描 `DATABASE_ROOT_DIR/*/joined_wide_*.db`，对每张含 `evidence_chain` 列的表，执行正则 `\s*\[历史命中率 [^\]]*\]` 替换为空串，即去掉所有 `[历史命中率 ...]` 段。
- 仅处理 `evidence_chain LIKE '%[历史命中率%'` 的行；替换前后文本相同的行不写回。
- 全程只有 `UPDATE`，无 DDL 变更。
