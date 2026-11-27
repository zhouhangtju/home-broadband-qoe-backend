# 训练流水线脚本使用说明

宽带上网满意度预测模型的**训练侧**流水线。分两段：

1. **标签侧（00 阶段）** `labels/good_lable_exctract/` —— 负样本的生成与扩量
2. **建模侧（01~06）** 本目录 —— 取特征 → 打标 → 特征工程 → 训练 → 评估

> 生产预测侧是另一套脚本，见 [predict_pipeline/README.md](../predict_pipeline/README.md)。
> 本目录的 `08_predict.py` 只用于训练期的离线试算，不要用于生产。

---

## 目录

- [快速开始](#快速开始)
- [数据流总览](#数据流总览)
- [运行环境](#运行环境)
- [00 阶段：负样本的生成与扩量](#00-阶段负样本的生成与扩量)
- [01_join_features.py](#01_join_featurespy--四表取特征后按用户-join)
- [02_add_label.py](#02_add_labelpy--打标签)
- [03_feature_engineering.py](#03_feature_engineeringpy--特征工程)
- [04_train_model.py](#04_train_modelpy--训练与交叉验证)
- [05_evaluate_topk.py](#05_evaluate_topkpy--留出集-top-k-评估全部正样本口径)
- [06_evaluate_lowsat.py](#06_evaluate_lowsatpy--低满用户专项评估)
- [两份 JSON 千万不要搞混](#两份-json-千万不要搞混)
- [常见错误与排查](#常见错误与排查)

---

## 快速开始

标签已就绪时（`labels/` 下的 CSV 不动），复现当前最优模型（AUC 0.6805）：

```bash
cd /workspace/20260804/train_data_build

uv run python 01_join_features.py --labeled-only
uv run python 02_add_label.py
uv run python 03_feature_engineering.py
uv run python 04_train_model.py --seeds 3 --permute
```

评估（不改变模型，只做度量）：

```bash
uv run python 05_evaluate_topk.py   --k 0.01 --seeds 5
uv run python 06_evaluate_lowsat.py --k 0.01 --seeds 5
```

全部使用默认参数即可，无需传任何路径 —— 每个脚本的默认输入正是上一步的默认输出。

**要调整负样本数量或正负比，见 [00 阶段](#00-阶段负样本的生成与扩量)**，那之后必须从 01 重跑。

---

## 数据流总览

```
                        ┌─ labels/bad/  5 个文件  手工口径, 见 bad_lable_exctract/
                        │                        名单 17,704 人 → 可关联特征 6,437 人
   00 阶段 ─────────────┤
   负样本生成与扩量      └─ labels/good/ 1 个文件
                             build_good_labels_sampled.py   扩量到 1:9 × 1.15
                                        ↓
                             screen_negative_samples.py     PU 筛掉 10% 像不满意的
                                        ↓                   → 57,933 人
                                        │
原始 CSV (4 类)                          │
   01_HGU网络设备数据    5 个特征         │
   02_IGW基础数据       10 个特征         │
   03_用户感知数据      11 个特征         │
   04_用户画像数据       7 个标志位        │
        │                               │
        ▼ 01_join_features.py           │
   features_joined.parquet  64,370 × 35 │
        │                               │
        ▼ 02_add_label.py  ◄────────────┘
   train_labeled.parquet          64,370 × 37   (+label, +label_source)
        │
        ▼ 03_feature_engineering.py
   train_features.parquet         64,370 × 37   (34 个建模特征)
   feature_pipeline.json                        (编码表 + 归一化参数)
        │
        ▼ 04_train_model.py
   model/xgb_model.json  metrics.json  oof_prob.npy
        │
        ├──► 05_evaluate_topk.py     全部正样本口径的漏报/误报
        └──► 06_evaluate_lowsat.py   低满用户专项口径
```

各阶段规模（当前实际值）：

| 阶段 | 行 | 列 | 正样本 | 负样本 | 正负比 |
|---|---|---|---|---|---|
| 01 join 后 | 64,370 | 35 | — | — | — |
| 02 打标后 | 64,370 | 37 | 6,437 | 57,933 | 1 : 9.0 |
| 03 特征工程后 | 64,370 | 37 | 6,437 | 57,933 | 1 : 9.0 |

**为什么 01 的行数就等于 02 的行数？** 因为 01 加了 `--labeled-only`，只提取有标签的账号，所以打标时没有行被丢弃。不加这个参数会拉全量（约 640 万行），02 会把无标签的丢掉，最终行数一样，但 01 要多跑十几分钟。

---

## 运行环境

标准做法（项目已配 uv）：

```bash
uv run python 01_join_features.py --labeled-only
```

如果 `uv run` 在当前目录没有可用工程，可直接用 `final_ver` 的虚拟环境：

```bash
/workspace/final_ver/.venv/bin/python 01_join_features.py --labeled-only
```

依赖：`duckdb`、`pandas`、`numpy`、`scikit-learn`、`xgboost`。

DuckDB 的临时溢出目录写死在各脚本的 `SPILL = "/root/duckdb_spill"`。跑全量（不加 `--labeled-only`）时这里会写几 GB，磁盘不够就改这个常量。

---

## 00 阶段：负样本的生成与扩量

**负样本的数量和正负比不在 01~06 里控制，在这一层。** 01~06 只是消费 `labels/good/` 下已有的结果。

脚本位置：`/workspace/20260804/labels/good_lable_exctract/`

| 脚本 | 作用 | 状态 |
|---|---|---|
| `build_good_labels.py` | 只出 verified（回访 8-10 分） | **已弃用** —— 量只有约 1 万，撑不起 1:9 |
| `build_good_labels_sampled.py` | **扩量** —— verified + 采样补足到目标比例 | 在用 |
| `screen_negative_samples.py` | **提质** —— PU 筛掉像不满意的 | 在用 |

正样本侧的脚本在 `labels/bad_lable_exctract/`（4 个），口径由业务确定，不参与"扩量"，这里不展开。

### 当前的两步流程

```bash
cd /workspace/20260804/labels/good_lable_exctract

# 第一步: 扩量 —— 输出 满意用户_负样本_按账号去重.csv (中间产物)
uv run python build_good_labels_sampled.py --ratio 9.0 --oversample 1.15

# 第二步: 提质 —— 输出 满意用户_负样本_筛选_按账号去重.csv (01~06 实际用的)
uv run python screen_negative_samples.py --drop-pct 0.10 --ratio 9.0 --validate
```

最终 `labels/good/` 里**只应该留筛选后那一个文件**。当前实际内容：

| neg_confidence | 人数 | 含义 |
|---|---|---|
| `verified` | 3,594 | 回访 8-10 分，已证实满意 |
| `screened` | 54,339 | 采样后经 PU 筛选保留的 |
| **合计** | **57,933** | 对 6,437 正样本 = **1 : 9.0** |

> `02_add_label.py` 用 glob `good/*_按账号去重.csv` 自动发现文件，**两个文件同时存在会把负样本翻倍**。跑完筛选记得把中间产物移出去（当前目录已是干净状态）。

### `build_good_labels_sampled.py` — 扩量

两层负样本，用 `neg_confidence` 区分：

| 层 | 来源 | 量 | 性质 |
|---|---|---|---|
| `verified` | 用户回访 `NET_SATIS` 8-10 分，来源限"地市个性化外呼" | 约 3,594（三表交集内） | 置信度高，唯一有真实主观打分 |
| `sampled` | 三表交集中无任何 bad 标签的账号，`hash` 确定性采样补足 | 不受限（可用池 6,458,855） | **"未被投诉/未被探测" ≠ "已证实满意"** |

| 参数 | 默认 | 说明 |
|---|---|---|
| `--ratio` | 9.0 | 负:正 比例。**这就是控制负样本数量的主旋钮** |
| `--oversample` | 1.0 | 候选池放大倍数，供后续筛选剔除后仍能满足比例 |
| `--seed` | 42 | 采样种子（影响 hash 偏移） |

采样用 `ORDER BY hash(u || seed)` 确定性抽取，同 seed 可复现。

#### 坑 1：定量基数必须是"能关联到特征的正样本数"

bad 并集 17,704 人，但只有 **36.5%（6,437）**在三表交集内 —— SDEV 覆盖率限制。

早期按 17,704 × 9 采样，join 之后实际比例变成 **1:24.6** 而不是 1:9。脚本现在先算 `n_bad_pool`：

```python
n_bad_pool = con.execute("""SELECT COUNT(*) FROM bad b
    JOIN sdev s ON b.a = s.u JOIN igw i ON b.a = i.u
    JOIN hthp h ON b.a = h.u""").fetchone()[0]
target = int(round(n_bad_pool * args.ratio))
```

#### 坑 2：装维随访不能当满意用户

27,256 行全是 10 分，那是**流程填充值不是用户评分**，证据：

- 11 个地市，每一个的最低分都是 10，无一例外
- 1,256 个装维人员各自的"不同分值数"全部 = 1
- 22 个账号装维随访记 10 分，但外呼时打了 <5 分
- 155 个重叠账号的外呼分 74% 落在 5-6 分，仅 14% 在 8-10

用它会混进约 1,400 个真实不满意用户被错标为满意，**污染率约 12%**；而随机采样的污染率只有 **0.27%**（bad 17,704 / 三表交集 6,465,292）。所以宁可用"未被投诉"的弱假设，也不用这批假高分。

另两个来源同样不可用：低满修复 64 行全 10 分且是修复后复评（有偏）；集团上网质量用后即评 1,497/1,510 是 10 分（接近饱和）。四个来源里只有"地市个性化外呼"的 `NET_SATIS` 有真实方差（1-10 完整分布，低分 939 条）。

> 这份四来源方差对比的原始证据在**已弃用**的 `build_good_labels.py` 里，所以那个脚本保留不删 —— 删了就说不清负样本口径为什么这么定。

### `screen_negative_samples.py` — 提质

**这是整个项目最大的单点收益：+0.052，比调参（0）和特征工程（+0.004）大一个数量级。**

同样 3,594 个负样本、同样正负比下实测：

| 负样本类型 | CV AUC |
|---|---|
| verified（回访 8-10 分，已证实满意） | **0.6416** |
| sampled（三表交集随机采样） | 0.5894 |

差 0.052。原因：随机采样只保证"未被投诉/未被派单"，646 万交集里必然有大量真实不满意但从未进入任何工单系统的用户，被错标成满意。

筛选思路（PU learning 的 reliable-negative）：

1. 用 **verified 满意用户 + 全部正样本**训练判别器（标签干净）
2. 用它给候选池打分 —— 分数高 = 像不满意用户
3. 只保留分数低的那部分作为负样本

| 参数 | 默认 | 说明 |
|---|---|---|
| `--mode` | `quantile` | `quantile` 剔除得分最高的 X%；`threshold` 保留低于 verified pX 分位的；`hybrid` 取交集（最严格） |
| `--drop-pct` | 0.10 | quantile 模式剔除比例 |
| `--verified-pctile` | 0.90 | threshold 模式的分位 |
| `--ratio` | 9.0 | 目标比例，筛选后按此截断 |
| `--validate` | 关 | **务必加上**，理由见下 |

#### 坑 3：`--oversample` 必须与 `--drop-pct` 配套

```
oversample ≥ 1 / (1 − drop_pct)
```

剔 10% 就得放大到 ≥ 1.12，当前用 **1.15** 留了余量。

不配套时筛选后数量不够 `need`，脚本会打印警告并**牺牲比例输出**（而不是退回"取全池最低 need 个" —— 当 `need == 池大小`时那等于完全没筛），并提示正确的 `--oversample` 值。

#### 坑 4：筛选带来的 AUC 提升有一部分是自我实现的循环

用模型删掉它自己判错的样本，剩下的当然更好分 —— 剔 10% 后 CV AUC 能到 0.6695，但这个数字本身**不能作为增益证据**。

所以 `--validate` 是必加的：它在**没有参与筛选决策**的 verified 集上评估筛选前 vs 筛选后。实测结果：

| | verified 集上 AUC |
|---|---|
| 筛选前（全部候选） | 0.6033 |
| 筛选后 | **0.6411** |

**+0.038，这才是真增益。** 如果这里持平或更低，说明提升全是循环，筛选应当回退。

### 调整负样本后的重跑范围

改了 `--ratio`、`--oversample`、`--drop-pct` 任何一个，都要：

```bash
# 00 阶段两个脚本重跑, 确认 labels/good/ 只有筛选后那一个文件
# 然后从 01 重跑 (--labeled-only 的过滤集变了)
uv run python 01_join_features.py --labeled-only
uv run python 02_add_label.py
uv run python 03_feature_engineering.py
uv run python 04_train_model.py
```

**注意 03 也必须重跑**，不能沿用旧的 `feature_pipeline.json` —— 负样本换了，目标编码表和标准化参数全都变了。当初 `prof_column008`（弱光）被意外剔除就是这么发生的：筛选改变了它的分布，最大类占比从阈值下方涨到 99.5899%，触发近零方差剔除。

---

## `01_join_features.py` — 四表取特征后按用户 join

### 做什么

四个原始 CSV 数据源，**每个只取自己那几个特征**，各自按账号聚合去重，然后按 `USER_NAME` join。

```
SDEV     01_HGU网络设备数据    5 个特征    key: USER_NAME
IGW      02_IGW基础数据       10 个特征    key: USER_NAME
HTHP     03_用户感知数据      11 个特征    key: ACCOUNTNUMBER (base64，需 from_base64 解码)
PROFILE  04_用户画像数据       7 个标志位   key: column005 (无表头)
                             ───────
                             33 个特征
```

join 方式：`SDEV ⋂ IGW ⋂ HTHP`（INNER，保证 26 个主表特征都有真实值）`+ PROFILE`（LEFT，缺失时 7 个标志位填 0，并记 `profile_hit=0`）。

### 为什么要"每个文件只取自己的特征"

这是本脚本设计的核心。SDEV / IGW / HTHP 三张表**存在重名列且取值不同**：

| 字段 | 归属 | 也存在于 | 两边差异 |
|---|---|---|---|
| `SUBDEVICELENGTH` | **SDEV** | HTHP | SDEV 均值 13.83，HTHP 恒为 14.0 |
| `RUNINGTIME` | **IGW** | HTHP | IGW 是秒（均值 1,584,190），HTHP 均值 440.05 |

如果先 join 再选列，DuckDB 会产生 `_1` / `_2` 后缀，取到哪一个变成运气问题，模型特征语义会漂移。所以：**先按 `feature.json` 的分配各自投影，再 join。这样 join 时根本不存在重名。**

脚本会在开跑前硬校验这件事，任一不满足直接退出：

- 同一特征被分配给两张表 → 报错
- `tables[*].features` 的并集与 `feature_order` 不一致 → 报错
- 特征总数 ≠ 33 → 报错
- 输出列里出现 `_1` / `_2` 后缀 → 报错
- 画像表匹配到 0 个账号 → 报错

### 用法

```bash
# 推荐：只提取有标签的账号，几分钟跑完
uv run python 01_join_features.py --labeled-only

# 全量（约 640 万账号），十几分钟 + 数 GB 溢出
uv run python 01_join_features.py

# 抽样调试
uv run python 01_join_features.py --labeled-only --limit 50000
```

| 参数 | 默认 | 说明 |
|---|---|---|
| `--labeled-only` | 关 | 只提取出现在 `labels/*/*_按账号去重.csv` 里的账号。**训练时一定要加**，能把每张表的扫描量提前收窄一个数量级 |
| `--limit N` | 0（不限） | 对 join 结果截断，仅供调试。注意是截断 join 结果，不是抽样，会破坏正负比 |
| `--out` | `features_joined.parquet` | 输出路径 |

### 输出

`features_joined.parquet` — 64,370 × 35 = `USER_NAME` + 33 特征 + `profile_hit`
列顺序严格等于 `feature_order` 里的 `categorical_cols + numeric_cols + profile_flag_cols`。

### 要看的输出内容

```
=== 特征来源分配 (每个特征只属于一个文件) ===   ← 确认 5/10/11/7 = 33
=== step1: 各文件单独提取 ===                 ← 各表账号数
=== step2: 按 USER_NAME join ===              ← 交集行数
=== 33 个特征的非空率 ===                     ← 有列突然掉到 0% 说明上游数据出问题
  画像标志位触发数                            ← 出现 "<- 全为 0" 要警惕
=== 与标签的可关联性 ===                      ← 末尾的正负比应接近 1:9
```

**画像命中率当前是 63,967 / 64,370 = 99.4%。如果这个数掉到 50% 以下，说明画像表的 join key 或数据日期不对，不要继续往下跑。**

### 已知的坑

`join_key.PROFILE` 必须是 **`column005`**（`hgu_wb_account` 宽带账号），不是 `column000`。`column000` 是设备 ID（形如 `1784660508474`），和 `USER_NAME` 完全对不上 —— 用错会匹配到 0 个账号，7 个画像标志位全为 0，而模型仍能训练出来，只是白丢了 7 个特征。脚本已加断言，0 匹配会直接退出。

---

## `02_add_label.py` — 打标签

### 做什么

给 01 的结果每行末尾追加两列：

- `label` — 1 = 不满意，0 = 满意
- `label_source` — 命中了哪些标签来源（多个用 `+` 连接），供后续按来源做消融和分组评估

两边都没命中的账号**丢弃**（无标签，不能用于监督训练）。

### 标签口径（当前实际人数）

**正样本 `label=1`（`labels/bad/`，命中任一即为 1）**

| 来源 | 名单人数 | 能关联到特征 | 性质 |
|---|---|---|---|
| 工单_网络质差整治 | 8,305 | 3,183 | 客观：系统探测派单 |
| 工单_满意度修复_上网质量低满 | 7,703 | 2,663 | 客观：依据满意度调查派单 |
| 用户回访_网络满意度lt5分 | 918 | 308 | **主观：用户自己打 1-4 分** |
| 工单_投诉网络质量差 | 760 | 263 | **主观：用户主动投诉** |
| 外呼_上网质量lt5分 | 18 | 4 | **主观：外呼低分** |

**负样本 `label=0`（`labels/good/`）**

| 来源 | 人数 | 说明 |
|---|---|---|
| 满意用户_负样本_筛选 | 57,933 | 8-10 分，且经过 PU 可靠负样本筛选 |

去重后 6,437 正 / 57,933 负 = **1 : 9.0**。

`label_source` 的实际分布里有 16 个账号同时命中两个来源（如"用户回访+满意度修复"），`label` 取 `MAX` 等价于"命中任一 bad 即为 1"。

### 用法

```bash
uv run python 02_add_label.py
uv run python 02_add_label.py --in xxx.parquet --out yyy.parquet
```

| 参数 | 默认 |
|---|---|
| `--in` | `features_joined.parquet` |
| `--out` | `train_labeled.parquet` |

标签目录写死为 `/workspace/20260804/labels`，通过 glob `*/*_按账号去重.csv` 自动发现文件 —— **往 `bad/` 或 `good/` 放一个新 CSV 就会自动被纳入，不需要改代码**，但文件名必须以 `_按账号去重.csv` 结尾，且含 `宽带账号` 列。

### 校验（任一失败即退出）

- **正负样本互斥**：同一账号不能同时在 `bad/` 和 `good/`。冲突会打印前 10 个账号及其来源
- 输出列 = 输入列 + `label` + `label_source`
- 账号唯一
- `label` 无 NULL 且仅取 0 / 1

### 要看的输出内容

```
=== 标签来源 ===                      ← 每个文件的命中率
[校验] 正负样本无冲突  OK
=== 结果 ===                          ← 正负比，应为 1:9.0
=== label_source 构成 ===
=== 正负样本的特征差异抽查 (均值) ===   ← 光功率/掉线/丢包等在两组间应有可见差异
```

如果"正负样本的特征差异抽查"里两列数值几乎一样，说明标签和特征之间没有信号，往下训练也是白跑。

### 改标签口径后必须重跑

`labels/` 下任何文件变动，都要从 02 重跑到 04（如果加了新账号，还得从 01 重跑，因为 `--labeled-only` 的过滤集变了）。

---

## `03_feature_engineering.py` — 特征工程

### 做什么

33 个原始特征 → **34 个建模特征**。三部分处理：

#### 一、类别特征（4 个）

| 特征 | 编码后类别数 | 处理 |
|---|---|---|
| `MODEL` | 145（含 `__RARE__`/`__NA__`） | **目标编码**（K 折 out-of-fold + 平滑 k=20） |
| `MANUFACTURER` | 13 | **目标编码** |
| `SUBDEVICEWLANRADIOTYPE` | 5 | 标签编码，缺失编为独立类 `__NA__` |
| `SSIDENABLE` | 3 | 取值混乱（TRUE/FALSE/1/0），先归一为 `1`/`0` 再标签编码 |

**为什么不用 one-hot**：`MODEL` 有一百多个取值，one-hot 会把 33 维炸到 180 维。XGBoost 是树模型，不需要。

**为什么 MODEL/MANUFACTURER 用目标编码**：标签编码给出的整数序号对树模型没有意义（"型号 7"和"型号 8"不存在大小关系）。改成"该型号的历史正类率"后 AUC 0.6142 → 0.6183。

**目标编码必须 out-of-fold**：直接用全量统计的话，每行的目标值会进入自己的特征，造成泄漏 —— CV AUC 会虚高而线上失效。脚本用 `StratifiedKFold` 折外计算训练值，另外用全量拟合一份映射表存进 `feature_pipeline.json` 供预测阶段查表（预测时没有 y，只能查表）。

`MODEL` 出现 ≤ 5 次的稀有类别归入 `__RARE__`。预测时遇到没见过的取值 → `-1`。

#### 二、数值特征（22 个 → 保留 20 个）

按顺序执行：

1. **哨兵值 `-1` → NaN**
   `-1` 是"未采集"，不是真实测量值。当数值参与归一化会污染整个分布（把 0~100 的区间硬拽出一个 -1 的尾巴）。

2. **剔除零方差 / 近零方差**（有效值最大类占比 ≥ 99.5%）
   当前实际剔除 3 个：

   | 特征 | 剔除理由 |
   |---|---|
   | `PORT_SPEED` | 恒为 1，零信息 |
   | `WIFI_DISTRUB` | 全部为哨兵 `-1`，转 NaN 后全缺失 |
   | `prof_column114` | 恒为 0（HGU LAN 口低接收速率，本批数据无触发） |

3. **长尾裁剪** p1 / p99
   `SUBDEVICEMAXTXRATE` 的 p50 = 945 但 max = 8,746,412（跨 4 个数量级），`RUNINGTIME` max = 50,274,788。

4. **log1p** 压量纲，作用于 5 个特征：
   `SUBDEVICEMAXTXRATE`、`SUBDEVICEMAXRXRATE`、`RUNINGTIME`、`SUBDEVICELENGTH`、`USOFF_UR_CNT`

5. **StandardScaler 标准化**
   树模型不需要，但保留是为了随时能换 LR / NN 做对照。

6. **中位数填充**，并为缺失率 > 5% 的特征加 `_isna` 指示列
   当前生成 4 个：`LANNEGBITRATE_isna`、`INTERFERENCEPERCENT_35_isna`、`INTERFERENCEPERCENT_CNT_isna`、`DISCONN_MORE_CNT_isna`

#### 三、画像标志位（7 个 → 保留 6 个）

已是 0/1，只剔除零方差的 `prof_column114`。保留下来的 6 个：

| 列 | 语义 |
|---|---|
| `prof_column008` | 弱光 `hgu_is_rg` |
| `prof_column007` | 强光 `hgu_is_qg` |
| `prof_column082` | 路由器低接收速率 `router_is_low_rxrate` |
| `prof_column120` | 组网路由器 WAN 口低协商速率 |
| `prof_column016` | WIFI 射频干扰 `hgu_wifi_rfg` |
| `prof_column086` | 路由器弱覆盖 `router_is_weak_cover` |

### 方差剔除白名单 —— 重要

`NZV_WHITELIST` 里的特征即使触发率极低、统计上属于"近零方差"，也**强制保留**，因为它们有明确业务含义（业务判断优先于统计阈值）：

```python
NZV_WHITELIST = [
    "prof_column008",   # 弱光 hgu_is_rg
    "prof_column007",   # 强光 hgu_is_qg
    "prof_column082",   # 路由器低接收速率
    "prof_column016",   # WIFI 射频干扰
    "prof_column114",   # HGU LAN 口低接收速率
    "PORT_SPEED", "WIFI_DISTRUB", "DISCONN_CNT", "DISCONN_MORE_CNT",
]
```

以 `prof_column008`（弱光）为例：负样本筛选后它的最大类占比变成 99.5899%，刚过 99.5% 阈值，会被自动剔除。但它正样本触发 3.00% vs 负样本 0.12%（**24.5 倍**），把它加回白名单后 Top1% 精确率 73.49% → **79.22%**。

**白名单只豁免"近零方差"，不豁免真正的零方差。** 全为同一个值的列对任何模型都是 0 信息，保留只会占位。所以 `PORT_SPEED`（恒为 1）、`WIFI_DISTRUB`（全为哨兵）、`prof_column114`（恒为 0）虽然在白名单里，仍会被剔除，输出中明确标注「零信息, 白名单不豁免」。

被豁免保留的特征会打印一行 `保留 xxx 最大类占比 99.5899% 超阈值, 白名单豁免 (正 3.000% vs 负 0.122%, 24.5x)`。

### 用法

```bash
uv run python 03_feature_engineering.py

# 纯树模型，跳过标准化
uv run python 03_feature_engineering.py --no-scale

# MODEL/MANUFACTURER 退回标签编码（做 A/B 对照）
uv run python 03_feature_engineering.py --no-target-encode
```

| 参数 | 默认 | 说明 |
|---|---|---|
| `--in` | `train_labeled.parquet` | |
| `--out` | `train_features.parquet` | |
| `--pipeline` | `feature_pipeline.json` | **预测时必须复用这份参数** |
| `--no-scale` | 关 | 跳过标准化 |
| `--no-target-encode` | 关 | 退回标签编码 |
| `--te-folds` | 5 | 目标编码折数 |
| `--te-smooth` | 20.0 | 目标编码平滑系数。越大越保守（越靠近全局均值），小样本类别越不容易过拟合 |

### 输出

- `train_features.parquet` — 64,370 × 37 = `USER_NAME` + 34 特征 + `label` + `label_source`
- `feature_pipeline.json` — 编码表 + 归一化参数 + 剔除清单。**生产预测必须读这一份**

34 个特征 = 类别 4 + 数值 20 + 画像 6 + 缺失指示 4。

### 校验

- 处理后无 NaN
- 数值特征无 inf
- 账号唯一

### 要看的输出内容

末尾会打印**处理后单变量 AUC 前 12** 以及 `AUC>0.53 的特征数`。这是判断"特征有没有区分度"最快的一眼 —— 如果 AUC>0.53 的特征只有一两个，模型上限就已经定死了。

---

## `04_train_model.py` — 训练与交叉验证

### 做什么

XGBoost 分层 K 折交叉验证 + 置换检验 + 分来源 AUC + Top-K 命中率 + 特征重要性。

**标签口径由业务确定，本脚本不质疑口径，只如实测量模型能力。**

### 模型参数（写死在脚本里）

```python
n_estimators=400, max_depth=4, learning_rate=0.05,
subsample=0.8, colsample_bytree=0.8,
min_child_weight=5, reg_lambda=2.0,
scale_pos_weight=n_neg/n_pos,        # = 9.0，抵消类别不平衡
objective="binary:logistic", eval_metric="auc",
tree_method="hist"
```

调参做过，收益为 0（这套参数已在网格搜索的平台区）。真正有效的杠杆按贡献排序：**负样本质量 +0.052 ≫ 特征工程 +0.004 ≫ 调参 0**。

### 五项评估

1. **分层 K 折 CV × 多种子** → AUC 均值 ± 标准差
2. **置换检验**（`--permute`）：打乱 label 重训，AUC 应回落到 ~0.5。真实 AUC 高出 2 个标准差以上才判"信号真实存在"
3. **按 `label_source` 分组 AUC**（每个来源 vs 全部负样本）
   五个正样本来源性质不同 —— 用户回访/外呼是主观打分，工单投诉是主动投诉，网络质差整治是系统派单。分组看能定位信号来自哪部分，而不是被平均值掩盖
4. **Top-K% 命中率**：业务实际按名单使用，K% 比阈值有意义
5. **特征重要性（gain）**

### 用法

```bash
uv run python 04_train_model.py                      # 3 种子 5 折
uv run python 04_train_model.py --seeds 5 --permute  # 更稳 + 置换检验
```

| 参数 | 默认 | 说明 |
|---|---|---|
| `--in` | `train_features.parquet` | |
| `--pipeline` | `feature_pipeline.json` | 从中读 `final_features` |
| `--seeds` | 3 | 随机种子个数 |
| `--folds` | 5 | CV 折数 |
| `--permute` | 关 | 做置换检验。耗时翻倍，但是"AUC 是不是真的"唯一的直接证据 |
| `--subj-weight` | **1.0** | 主观来源（回访/外呼/投诉）正样本的权重 |
| `--out-dir` | `model/` | |

### 关于 `--subj-weight`

主观正样本 585 人 vs 客观 5,852 人，约 1:10。不加权时模型被客观来源主导，"用户回访低分"的分组 AUC 只有 0.4922（随机水平）。

**但实测加权无收益，当前定为 1.0（不加权）。** 保留这个参数是为了随时能复现该对照实验。

### 输出

| 文件 | 内容 |
|---|---|
| `model/xgb_model.json` | 全量数据重训的模型（生产用这个） |
| `model/metrics.json` | AUC / PR-AUC / 每折 AUC / 参数 / gain 重要性 / 特征清单 |
| `model/oof_prob.npy` | 多种子平均的 out-of-fold 概率，供后续分析复用 |

### 当前实测结果

| 指标 | 值 |
|---|---|
| CV AUC | **0.6805 ± 0.0064** |
| OOF AUC | 0.6835 |
| PR-AUC | 0.3066（随机基线 = 正类占比 0.10） |
| 样本 | 64,370（正 6,437 / 负 57,933） |
| 特征 | 34 |

模型演进：0.5683 → 0.6396（加入主动服务工单）→ 0.6184（调到 1:9）→ 0.6760（负样本筛选 + 目标编码）→ 0.6783（保留弱光）→ **0.6805**。

### 已知的坑

**特征重要性必须用 DataFrame 训练。** 如果传 numpy array，booster 里存的是 `f0`/`f1`/… 内部名，按原始特征名去 `get_score()` 会全部匹配不上，gain 全显示为 0。脚本第 187 行专门用 `Xdf = df[FEATS].astype("float32")` 而不是 `X`，`get_score` 返回空会直接退出。

---

## `05_evaluate_topk.py` — 留出集 Top-K 评估（全部正样本口径）

### 做什么

与 04 的 CV 不同，这里做**分层留出 20%**，模型完全没见过测试集，然后按"前 K% 判为不满意"的决策规则报完整混淆矩阵。

正类 = **全部 5 个来源的正样本**（合并口径）。

### 三个"误报率"，别混

| 指标 | 公式 | 含义 |
|---|---|---|
| 漏报率 FNR | `FN/(TP+FN)` | 真实不满意但没被抓到的比例 —— 漏掉的坏用户 |
| 误报率 FPR | `FP/(FP+TN)` | 真实满意但被误判的比例 —— 打扰到的好用户 |
| **名单误报率 FDR** | `FP/(TP+FP)` | **名单里白打扰的占比 —— 业务上最关心这个** |

给业务方看结论时用 **FDR**：它直接回答"我拿到这份名单，上门 100 户里有几户是白跑"。FPR 的分母是全部满意用户，Top-K 决策下这个数必然很小，容易给人虚假的安心感。

### 容量约束 —— 看漏报率之前必须先看这个

Top-K% 是"固定名单容量"的决策方式，与阈值判定完全不同：

```
名单容量 = 总数 × K%
正类占比 = p
→ 召回率上界 = K/p
→ 漏报率下界 = 1 − K/p
```

K=1%、p=10% 时，名单最多只能覆盖 `1%/10% = 10%` 的正类，**漏报率的数学下界就是 90%**。完美模型也不可能更低。

脚本会同时打印`实际召回 / 理论上界 = xx% 的理论最优`。**这才是模型能力的度量**，直接看漏报率 90% 会得出完全错误的结论。

### 用法

```bash
uv run python 05_evaluate_topk.py                    # Top 1%，5 个种子
uv run python 05_evaluate_topk.py --k 0.005          # Top 0.5%
uv run python 05_evaluate_topk.py --k 0.001 --seeds 10
```

| 参数 | 默认 | 说明 |
|---|---|---|
| `--in` | `train_features.parquet` | |
| `--pipeline` | `feature_pipeline.json` | |
| `--k` | 0.01 | Top-K 比例 |
| `--test-size` | 0.2 | 留出比例 |
| `--seeds` | 5 | 重复次数 |
| `--subj-weight` | 1.0 | **必须与 04 训练时一致**，否则评的不是同一个模型 |

### 输出内容

1. 每个种子一行明细
2. **平均混淆矩阵** + 核心指标（均值 ± 标准差）
3. **容量约束说明** + 理论最优达成率
4. **不同 K 值对照表**（0.5% / 1% / 2% / 3% / 5% / 10% / 20%）—— 用来选运营容量
5. **对照：常规 0.5 阈值**（不限名单容量），说明为什么不用阈值决策
6. **Top-K 名单对各正样本来源的覆盖** —— 看名单偏向哪类正样本

第 4 项的对照表是这个脚本最有用的产出：给定运营能上门的户数，直接查表决定 K。

---

## `06_evaluate_lowsat.py` — 低满用户专项评估

### 做什么

05 评的是"全部正样本"。但业务方真正关心的是**"低满用户"**这个子集，而低满在本项目数据里有多个口径，本脚本分别评估。

**模型训练不变（仍用全部正样本），只改变评估时的正类定义。** 这与线上一致：线上模型只输出一个分数，业务方关心的是"名单里有多少是低满用户"。

### 三个口径

| 口径 | 包含的正样本来源 | 含义 |
|---|---|---|
| 口径 1 主观低满（严格） | 用户回访lt5分 + 外呼lt5分 | 用户自己打的 1-4 分，"上网满意度低"最直接的证据 |
| 口径 2 工单低满 | 工单_满意度修复_上网质量低满 | 运营商依据满意度调查派单，业务上称"低满" |
| **口径 3 合并低满** | 口径 1 + 口径 2 | **当前的正式口径** |

### 两个场景

每个口径下，测试集里"其他类型正样本"（网络质差整治 / 投诉）的归属有两种处理，两种都报，因为回答的是不同问题：

| 场景 | 处理 | 回答的问题 |
|---|---|---|
| **场景 A** 排除其他正样本 | 只保留 低满 vs 满意 | "模型能否把低满从满意用户里挑出来" —— 纯净度量，无歧义样本干扰 |
| **场景 B** 其他正样本算负 | 低满为正，其余全部为负 | "如果只关心低满，名单的实际误报率是多少" —— **贴近实际使用** |

对外汇报用**场景 B**（实际使用时那些用户确实在名单里占了位置）；判断模型能力用场景 A。

### 用法

```bash
uv run python 06_evaluate_lowsat.py                     # Top 1%
uv run python 06_evaluate_lowsat.py --k 0.001 --seeds 5 # Top 0.1%
```

| 参数 | 默认 |
|---|---|
| `--in` | `train_features.parquet` |
| `--pipeline` | `feature_pipeline.json` |
| `--k` | 0.01 |
| `--test-size` | 0.2 |
| `--seeds` | 5 |

口径定义在脚本顶部的 `SCOPES` 字典里（正则匹配 `label_source`），要加新口径就在这里加一条。

### 输出内容

每个口径 × 每个场景输出一个 ASCII 混淆矩阵框，含 FNR / FPR / FDR / 精确率 / 召回率 / F1 / 提升度 / 特异度 / NPV / 准确率 + 容量约束，最后一张汇总表。

### 读结果时注意

低满在全量里的占比远低于 10%，所以**容量约束在这里比 05 更严苛**。Top 0.1% 时召回上界可能只有个位数百分比 —— 汇报低满口径的漏报率时，必须同时给出容量下界，否则数字会被误读成模型无效。

模型在低满口径上表现明显弱于合并口径，原因分析见 [report/低满预测效果差的原因_特征区分度分析.md](report/低满预测效果差的原因_特征区分度分析.md)：核心是特征之间缺乏区分度，不是样本量问题，也不是换模型能解决的（实测换 LR 反而掉 0.037）。

---

## 两份 JSON 千万不要搞混

这是最容易踩的坑，两个文件名很像，作用完全不同：

| 文件 | 谁产生 | 内容 | 谁读 |
|---|---|---|---|
| **`feature.json`** | **手写维护** | 33 个特征的**来源映射**：哪张表取哪几个特征、join key、重名列归属、画像语义 | 01、03 |
| **`feature_pipeline.json`** | **03 自动生成** | **拟合出来的参数**：类别编码表、目标编码映射、裁剪/log1p/标准化参数、剔除清单、`final_features`(34) | 03、04、05、06、生产预测 |

- `feature.json` 是**单一事实来源**，改特征分配只改这里，01 会硬校验一致性
- `feature_pipeline.json` 每次跑 03 都会被覆盖，**必须与 `model/xgb_model.json` 配对使用** —— 换了一个不换另一个，特征语义就错位了，模型照样能出分，但分数没有意义

生产脚本 `p2_features.py` / `p3_predict.py` 要的是 **`feature_pipeline.json`**。传错成 `feature.json` 会以 exit 2 退出并提示这两个文件容易混淆（早期版本是裸 `KeyError`）。

---

## 常见错误与排查

| 现象 | 原因 | 处理 |
|---|---|---|
| `[错误] 画像表用 column005 匹配到 0 个账号` | join key 或画像数据日期不对 | 检查 `feature.json` → `join_key.PROFILE`，确认是 `column005` 不是 `column000` |
| 画像命中率骤降到 50% 以下 | 画像 CSV 日期与训练数据不匹配 | 别继续往下跑，先核对 `tables.PROFILE.path` |
| `[错误] xxx 同时被分配给 SDEV 和 HTHP` | `feature.json` 的特征分配有重复 | 按 `duplicate_columns` 的归属修正 |
| `[错误] 出现重名后缀列: ['xxx_1']` | 用了 `SELECT *` 或 `t0.*` | 必须逐列显式 `AS` 别名投影 |
| `[错误] N 个账号同时是正负样本` | `labels/bad/` 与 `good/` 有交集 | 修 `labels/` 下的标签文件，或重跑 `build_good_labels_sampled.py` |
| `[错误] 找不到 xxx.parquet` | 上一步没跑 | 按 01→02→03→04 顺序执行 |
| gain 重要性全为 0 | 用 numpy array 训练，booster 存的是 `f0/f1/...` | 已修：04 用 DataFrame 训练。若自行改代码注意别改回去 |
| 某特征被意外剔除 | 负样本筛选改变了分布，触发 99.5% 近零方差阈值 | 有业务价值就加进 `NZV_WHITELIST`（真零方差加了也无效） |
| 预测结果不可复现 | 聚合用了 `ANY_VALUE` | 多行账号（IGW 11.89% 有多行）导致不确定。生产已改为数值 `MAX` / 字符串 `MIN` |
| DuckDB 磁盘写满 | 跑全量时溢出到 `/root/duckdb_spill` | 加 `--labeled-only`，或改各脚本的 `SPILL` 常量 |
| 负样本数量意外翻倍 | `labels/good/` 同时留了扩量的中间产物和筛选后的文件 | 只保留 `满意用户_负样本_筛选_按账号去重.csv`，02 用 glob 会把两个都算上 |
| `[警告] 筛选后 xxx < 目标 yyy` | `--oversample` 与 `--drop-pct` 不配套 | 满足 `oversample ≥ 1/(1−drop_pct)`，剔 10% 就用 1.15 |
| 筛选后 CV AUC 涨了但线上没用 | 自我实现的循环（模型删掉自己判错的样本） | 必须加 `--validate`，看 verified 集上是否也涨 |

### 重跑范围速查

| 改了什么 | 从哪一步重跑 |
|---|---|
| 负样本策略（`--ratio` / `--oversample` / `--drop-pct`） | **00 两个脚本 → 01** |
| `labels/` 下新增/删除账号 | **01**（`--labeled-only` 的过滤集变了） |
| `labels/` 下只改标签归属，账号集合不变 | 02 |
| `feature.json` 的特征分配 | **01** |
| `03` 的白名单 / log1p / 编码方式 | 03 |
| `04` 的模型参数 / 种子数 | 04 |
| 只想换个 K 值看评估 | 05 或 06（不用重训） |
