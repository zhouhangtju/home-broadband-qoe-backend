# 满意度后端服务 · 接口文档

> 服务入口: `source/main_app.py`，启动: `cd source && uvicorn main_app:app --host 0.0.0.0 --port 8000`
> 交互式文档: `http://<host>:8000/docs` (Swagger)
> 文中样例均为真实数据(批次 20260727 / 20260728)的实际响应。

## 通用约定

**响应信封**(全部接口一致):

```json
{ "code": 200, "msg": "ok", "data": ... }
```

**日期参数**: 除大屏模块(GET)外, 接口均显式传日期(`datetime_str` 或 `datetime`),
格式 `YYYYMMDD`(如 `20260727`)。**精确匹配日期目录, 查不到直接 404, 不回退其他日期**。

**数据前置**(按跑批链路顺序):

```
预测管道(p1_run_netsatisfaction_predict_pipeline.py) → temp/predict_res/{日期}/
入库管道(p2_run_insert_db.py)                        → temp/{日期}/ (城市库/joined_wide/real_top_1k/ts_predict)
static_2day_top1k.py                                 → temp/top1k.db
static_screen_stats.py                               → temp/screen_stats.db
```

**错误响应**(FastAPI 标准格式, 非 200 时无 code/msg 信封):

| HTTP | 触发条件 | 样例 |
| --- | --- | --- |
| 400 | 业务规则违反(如按用户查询未指定城市) | `{"detail":"按用户查询时必须指定城市"}` |
| 404 | 日期目录/库文件/表不存在, 用户不在名单 | `{"detail":"日期 20991231 没有数据 (目录 temp/20991231 不存在)"}` |
| 422 | 请求体缺必填字段/类型错误(pydantic 校验) | `{"detail":[{"type":"missing","loc":["body","city"],...}]}` |
| 500 | 服务内部异常 | `{"detail":"获取xx失败: ..."}` |

**curl 注意**: GET 接口带中文参数必须编码, 用 `curl -G --data-urlencode "district=富阳区"`,
直接写在 URL 里会被服务端拒绝(`Invalid HTTP request received.`)。

---

## 1. 公共接口 `/api/common`

### 1.1 城市列表 `POST /api/common/getCity`

按日期返回有数据的城市(取自城市库文件名)。

**入参**:

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| datetime_str | string | 是 | 查询日期 YYYYMMDD |

```json
{"datetime_str": "20260727"}
```

**出参**: `data[].name/value` 同为城市名, 供前端级联组件使用。

```json
{
  "code": 200, "msg": "ok",
  "data": [
    {"name": "丽水市", "value": "丽水市"},
    {"name": "台州市", "value": "台州市"},
    {"name": "杭州市", "value": "杭州市"}
    // ...共 11 个地市
  ]
}
```

### 1.2 区县列表 `POST /api/common/getAllDistrict`

按日期+城市返回区县列表(城市库 distinct district, 不含 null)。

**入参**:

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| datetime_str | string | 是 | 查询日期 |
| city | string | 是 | 城市名称 |

```json
{"datetime_str": "20260727", "city": "杭州市"}
```

**出参**:

```json
{
  "code": 200, "msg": "ok",
  "data": ["上城区", "临安区", "临平区", "余杭区", "富阳区", "建德市",
           "拱墅区", "桐庐县", "淳安县", "滨江区", "萧山区", "西湖区", "钱塘区"],
  "total": 13
}
```

城市不存在时 `data: [], total: 0`。

---

## 2. 满意度 `/api/satisfaction`

### 2.1 地市满意度计数 `POST /api/satisfaction/getCitySatisfaction`

返回指定城市各区县的质差/非质差用户计数。
口径: **不满意 = poor_quality_user 1**, 满意 = 0; 区县为 null 的行不计入。

**入参**:

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| datetime_str | string | 是 | 查询日期 |
| city | string | 是 | 城市名称(必填) |

```json
{"datetime_str": "20260727", "city": "杭州市"}
```

**出参**:

| 字段 | 说明 |
| --- | --- |
| data[].city / district | 城市 / 区县 |
| data[].badCount | 不满意(质差)用户数 |
| data[].goodCount | 满意(非质差)用户数 |
| data[].totalCount | 合计 |

```json
{
  "code": 200, "msg": "ok",
  "data": [
    {"city": "杭州市", "district": "上城区", "badCount": 60,  "goodCount": 110048, "totalCount": 110108},
    {"city": "杭州市", "district": "临安区", "badCount": 11,  "goodCount": 58987,  "totalCount": 58998},
    {"city": "杭州市", "district": "临平区", "badCount": 36,  "goodCount": 97239,  "totalCount": 97275}
    // ...共 13 个区县
  ]
}
```

### 2.2 用户表格 `POST /api/satisfaction/getListTableData`

全量用户分页(640 万级), 低满概率降序(rank 升序), 数据源 all_scores 城市库。

**入参**:

| 字段 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| datetime_str | string | 是 | - | 查询日期 |
| city | string | 否 | null | 城市, 空=全省(11 库归并) |
| userId | string | 否 | null | 用户精确查询, **指定时必须同时指定 city** |
| pageIndex | int | 否 | 1 | 页码 ≥1 |
| pageRowSize | int | 否 | 10 | 每页 1~100 |
| beginScore | float | 否 | 1 | 低满概率起始(1~100) |
| endScore | float | 否 | 100 | 低满概率结束(1~100) |

```json
{"datetime_str": "20260727", "city": "杭州市", "pageIndex": 1, "pageRowSize": 3}
```

**出参**: `score = probability × 100` 取整。

```json
{
  "code": 200, "msg": "ok",
  "data": {
    "list": [
      {"username": "hzqta89815898", "city": "杭州市", "district": "钱塘区", "score": 99},
      {"username": "hzfya88743351", "city": "杭州市", "district": "富阳区", "score": 99},
      {"username": "hzgsa01999365", "city": "杭州市", "district": "临平区", "score": 99}
    ],
    "pageIndex": 1, "total": 1001608
  }
}
```

**指定用户查询**(返回单条):

```json
// 入参: {"datetime_str": "20260727", "city": "杭州市", "userId": "hzfya88743351"}
{"code": 200, "msg": "ok",
 "data": {"list": [{"username": "hzfya88743351", "city": "杭州市", "district": "富阳区", "score": 99}],
          "pageIndex": 1, "total": 1}}
```

---

## 3. 网络质量预测 `/api/networkQualityPredict`

数据源: `temp/{日期}/real_top_1k_{日期}.parquet`(233 人名单) 与 `ts_predict_{日期}.parquet`。

### 3.1 预测用户名单 `POST /api/networkQualityPredict/getPredicedUserInfo`

**入参**(注意本模块日期字段名为 `datetime`):

| 字段 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| datetime | string | 是 | - | 批次日期 |
| city / district | string | 否 | null | 城市 / 区县过滤 |
| userId | string | 否 | null | 用户精确匹配 |
| pageIndex / pageRowSize | int | 否 | 1 / 10 | 分页 |

```json
{"datetime": "20260727", "city": "杭州市", "pageIndex": 1, "pageRowSize": 3}
```

**出参**(按名单排名升序):

```json
{
  "code": 200, "msg": "ok",
  "data": {
    "list": [
      {"username": "hzfya88743351", "city": "杭州市", "district": "富阳区", "score": 99},
      {"username": "hzxsa05815208", "city": "杭州市", "district": "萧山区", "score": 99},
      {"username": "hzlpa77876337", "city": "杭州市", "district": "临平区", "score": 99}
    ],
    "pageIndex": 1, "total": 31
  }
}
```

### 3.2 用户后两天网络质量 `POST /api/networkQualityPredict/getPredicedUserNetworkQuality`

单用户 29 个特征: 当前日值 + T+1 / T+2 时序预测值(递推)。
类别数据(厂商/型号等)为原值透传, 不做预测。

**入参**:

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| datetime | string | 是 | 批次日期 |
| userId | string | 是 | 用户ID, 须在预测名单内(否则 404) |

```json
{"datetime": "20260727", "userId": "hzfya88743351"}
```

**出参**:

| 字段 | 说明 |
| --- | --- |
| data.manufacturer / model / wlanRadioType / ssidEnable | 设备信息原值(可为 null) |
| data.features[].name | 指标中文名(29 项, 顺序与模型特征清单一致) |
| data.features[].current / predD1 / predD2 | 当前值 / T+1 / T+2 预测值 |

```json
{
  "code": 200, "msg": "ok",
  "data": {
    "username": "hzfya88743351", "city": "杭州市", "district": "富阳区",
    "manufacturer": "12", "model": "SK-D847", "wlanRadioType": null, "ssidEnable": "TRUE",
    "features": [
      {"name": "子设备数量",     "current": 1.0,     "predD1": 1.122,  "predD2": 1.525},
      {"name": "端口协商速率",   "current": 100.0,   "predD1": 535.94, "predD2": 443.72},
      {"name": "CPU占用率",      "current": 8.04,    "predD1": 8.40,   "predD2": 8.12},
      {"name": "光接收功率",     "current": -28.97,  "predD1": -24.62, "predD2": -19.39}
      // ...共 29 项; PORT_SPEED/WIFI_DISTRUB 等训练恒定列为常数占位
    ]
  }
}
```

---

## 4. 网络质量统计 `/api/network_quality_statistics`

### 4.1 区块统计 `POST /api/network_quality_statistics/getBlockList`

无入参。**当前为占位演示数据**(总体网络质量/同比/环比三块), 待定真实口径。

```json
{"code": 200, "msg": "ok",
 "data": [
   {"name": "总体网络质量", "value": "05", "compareValue": "0",
    "compareIndexName": "较上月",   "compareChangeType": "up"},
   {"name": "同比增长",     "value": "0",  "compareValue": "0",
    "compareIndexName": "较去年同期", "compareChangeType": "up"},
   {"name": "环比增长",     "value": "0",  "compareValue": "0",
    "compareIndexName": "较上月",   "compareChangeType": "up"}
 ]}
```

### 4.2 用户表格 `POST /api/network_quality_statistics/getListTableData`

与满意度表格(2.2)同源同口径, 行内用户字段名为 `userId`。

**入参**: 同 2.2(`datetime_str / city / userId / pageIndex / pageRowSize / beginScore / endScore`)。

```json
{"datetime_str": "20260727", "city": "杭州市", "pageIndex": 1, "pageRowSize": 3}
```

**出参**:

```json
{"code": 200, "msg": "ok",
 "data": {"list": [
   {"userId": "hzqta89815898", "city": "杭州市", "district": "钱塘区", "score": 99},
   {"userId": "hzfya88743351", "city": "杭州市", "district": "富阳区", "score": 99},
   {"userId": "hzgsa01999365", "city": "杭州市", "district": "临平区", "score": 99}],
   "pageIndex": 1, "total": 1001608}}
```

### 4.3 用户网络质量详情 `POST /api/network_quality_statistics/getSatisfactionListTableData`

点击详情: 质差用户返回性能指标+归因(单元素列表); **非质差用户返回空列表**(无需传 city,
joined_wide 单库含全部城市)。

**入参**:

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| datetime_str | string | 是 | 查询日期 |
| userId | string | 是 | 用户ID |

```json
{"datetime_str": "20260727", "userId": "hzqta89815898"}
```

**出参**:

| 字段 | 说明 |
| --- | --- |
| data[0].metrics[] | 26 项性能指标 `{name 中文名, value 当前值(可 null)}` |
| data[0].attribution.mainFaultType / confidenceLevel | 质差类型 / 置信等级(高/中) |
| data[0].attribution.confidenceBasis / evidenceChain | 置信依据 / 归因证据链 |
| data[0].attribution.weakLightFlag 等 4 个标记 | 弱光/路由器低速率/组网低协商/弱覆盖 0/1 |

```json
{
  "code": 200, "msg": "ok",
  "data": [
    {
      "username": "hzqta89815898", "city": "杭州市", "district": "钱塘区", "score": 99,
      "metrics": [
        {"name": "子设备数量",       "value": 1.0},
        {"name": "端口协商速率",     "value": 10.0},
        {"name": "光接收功率",       "value": -29.888},
        {"name": "掉线次数",         "value": 799.0},
        {"name": "丢包率",           "value": 0.015385}
        // ...共 26 项, 缺失为 null(如该用户的干扰占比)
      ],
      "attribution": {
        "mainFaultType": "光路衰减", "confidenceLevel": "高",
        "confidenceBasis": "光功率 -29.9 < -27 dBm；弱光标记=1；掉线 799 次 > 0",
        "validEvidenceCount": 3,
        "evidenceChain": "1) 光接收功率 -29.9 dBm，已跌破 PON 告警线...(完整证据链文本)",
        "weakLightFlag": 1, "routerLowRateFlag": 0,
        "meshLowProtocolFlag": 0, "routerWeakCoverageFlag": 0
      }
    }
  ]
}
```

**非质差用户**(不在质差名单):

```json
// 入参: {"datetime_str": "20260727", "userId": "hzlpa58278032"}
{"code": 200, "msg": "ok", "data": []}
```

---

## 5. top1k 名单(连续两天质差用户) `/api/top_1k_bad_user`

数据源: `temp/top1k.db`, **表名 = 统计日期**(由 `static_2day_top1k.py` 产出,
最近相邻两天 real_top_1k 名单的交集)。

### 5.1 名单分页 `POST /api/top_1k_bad_user`

**入参**:

| 字段 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| datetime_str | string | 是 | - | **统计日期**(top1k 表名) |
| pageIndex / pageRowSize | int | 否 | 1 / 10 | 分页 |
| city / district | string | 否 | null | 城市 / 区县过滤 |

```json
{"datetime_str": "20260728", "city": "杭州市", "pageIndex": 1, "pageRowSize": 3}
```

**出参**(按名单排名升序):

```json
{"code": 200, "msg": "ok",
 "data": {"list": [
   {"username": "hzfya88743351", "city": "杭州市", "district": "富阳区", "score": 99},
   {"username": "hzxsa05815208", "city": "杭州市", "district": "萧山区", "score": 99},
   {"username": "hzlpa77876337", "city": "杭州市", "district": "临平区", "score": 99}],
   "pageIndex": 1, "total": 31}}
```

统计日期无表时 404: `{"detail":"top1k 库中没有统计日期 20260101 的表, 现有表: ['20260728']"}`。

### 5.2 名单导出 CSV `POST /api/top_1k_bad_user/export`

与 5.1 同源同过滤, 导出**全部匹配行**(不分页), 返回 CSV 文件流。

**入参**: `datetime_str`(必填), `city / district`(可选)。

```json
{"datetime_str": "20260728", "city": "杭州市"}
```

**响应头**:

```
Content-Disposition: attachment; filename="top_1k_20260728.csv"
Content-Type: text/csv; charset=utf-8
```

**CSV 内容**(utf-8-sig 带 BOM, Excel 直接打开不乱码):

```csv
用户ID,城市,区县,低满概率,置信等级
hzfya88743351,杭州市,富阳区,0.9937803149223328,高
hzxsa05815208,杭州市,萧山区,0.9903420209884644,高
```

保存到文件: `curl -s -X POST .../export -d '{...}' -o top_1k_20260728.csv`

---

## 6. 满意度大屏 `/api/user-static` (全部 GET, 无日期参数, 展示最新统计)

**数据机制**: 所有指标由 `static_screen_stats.py` 每日跑批**预统计**写入
`temp/screen_stats.db` 七张表, 接口只读表、不实时计算:

| 表 | 内容 | 刷新方式 |
| --- | --- | --- |
| trend | 每个统计周期(top1k 表)的超低满人数 | 跟随 top1k.db 各日期表, 历史累积 |
| period | 每个统计周期(两天交集)的人数 | 跟随 top1k.db 各日期表, 历史累积 |
| change_stat | 最新两个周期名单 diff | 只刷最新统计日期 |
| distribution | 最新周期按地市分布 | 只刷最新统计日期 |
| detail | 最新周期全名单明细 | 只刷最新统计日期 |
| ratio | 质差人数 / 全量人数 | 只刷最新统计日期 |
| frequent_top10 | 近 7 天出现次数 Top10 | 只刷最新统计日期 |
| first_appear | 用户首次进入名单日期 | 每次按 top1k 周期全量重建 |

**统计日期** = `top1k.db` 中**最新周期表名**, 与「最不满意用户 TOP1000」页同一份名单、同一日期。
`district` 参数(可选)按**区县**过滤。

> 口径统一说明: 除 `ratio`(全量用户口径, 与名单无关)外, 大屏全部名单指标
> 均取 `top1k.db` 最新周期表(相邻两天 real_top_1k 交集 + 保底补充),
> 因此地图合计 = 明细条数 = 趋势最新点 = 环比当前周期数 = TOP1000 页面 total。

### 6.1 超低满用户趋势 `GET /api/user-static/trend`

**统计口径**: `top1k.db` 中每张周期表(每个统计周期)的**名单总人数**, 一个周期一个点,
因此最新点与「TOP1000」页面未筛选时的 total 相同。

```json
{"code": 200, "msg": "ok",
 "data": [{"date": "2026-07-27", "count": 233}, {"date": "2026-07-28", "count": 246}]}
```

### 6.2 满意度占比 `GET /api/user-static/satisfaction-analysis`

**统计口径**(最新统计日期):
- 不满意人数 = 11 个城市库中 `poor_quality_user = 1` 的用户合计(即模型质差名单, 3,199 量级)
- 满意人数 = 当天全量用户数 − 不满意人数
- percentage = 不满意 ÷ 全量 × 100, 保留 4 位小数

```json
{"code": 200, "msg": "ok",
 "data": [{"satisfaction": "不满意用户占比", "percentage": 0.05},
          {"satisfaction": "满意用户占比",   "percentage": 99.95}]}
```

### 6.3 超低满用户明细 `GET /api/user-static/unsatisfied-users?district=`

**统计口径**:
- 名单 = `top1k.db` **最新周期表的全部用户**(与「最不满意用户 TOP1000」同源同日期)
- `score` = 低满概率 × 100, 保留 2 位小数
- `first_appear_date` = 该用户在**所有历史 top1k 周期表**中**最早出现**的日期

| 字段 | 说明 |
| --- | --- |
| user_id / district | 用户账号 / 区县 |
| score | 低满概率 1~100(2 位小数) |
| first_appear_date | 首次进入 top1k 名单的日期 |

```json
// curl -G .../unsatisfied-users --data-urlencode "district=富阳区"
{"code": 200, "msg": "ok",
 "data": [
   {"user_id": "hzfya88743351", "district": "富阳区", "score": 99.38, "first_appear_date": "2026-07-27"},
   {"user_id": "hzfya77565823", "district": "富阳区", "score": 98.13, "first_appear_date": "2026-07-27"}
   // ...富阳区共 6 人, 不传 district 返回全部 233 人
 ]}
```

### 6.4 地区分布(地图) `GET /api/user-static/district-distribution`

**统计口径**: `top1k.db` 最新周期表的名单按**地市**(city)分组计数, 按人数降序;
各地市合计 = 该周期名单总人数(= 明细条数 = TOP1000 页面 total, `city` 为空者不计入)。

```json
{"code": 200, "msg": "ok",
 "data": [{"district": "台州市", "count": 43}, {"district": "温州市", "count": 39},
          {"district": "宁波市", "count": 37}, {"district": "杭州市", "count": 31}
          // ...共 11 个地市, 合计 233
 ]}
```

### 6.5 用户变化 `GET /api/user-static/user_static_change`

**统计口径**: 取 `top1k.db` 最新两个周期表(prev、curr)的名单做**集合 diff**:

| 指标 | 计算 |
| --- | --- |
| 新增用户 | 当天名单有、前一天没有的人数(curr − prev) |
| 减少用户 | 前一天有、当天没有的人数(prev − curr) |
| 净增用户 | 当天总数 − 前一天总数 |
| percentage | 该项人数 ÷ 前一天总数 × 100, 保留 2 位(净增可为负) |

只有 1 天数据时返回空列表。

```json
{"code": 200, "msg": "ok",
 "data": [{"change_type": "新增用户", "count": 44, "percentage": 17.89},
          {"change_type": "减少用户", "count": 224, "percentage": 91.06},
          {"change_type": "净增用户", "count": -180, "percentage": -73.17}]}
```

### 6.6 频繁超低满 Top10 `GET /api/user-static/frequent-unsatisfied-users?district=`

**统计口径**: 统计日期往前推 **7 天**(含当天)窗口内的全部 `top1k.db` 周期表,
按用户聚合:

- `unsatisfied_count` = 窗口内出现在名单中的**次数**
- `avg_score` = 窗口内各天低满概率的**均值** × 100, 保留 2 位
- 排序: 出现次数降序, 次数相同按均值降序, 取前 10
- 城市/区县取**最新一天**名单中的值

| 字段 | 说明 |
| --- | --- |
| top_users[].unsatisfied_count | 7 天内进入名单次数 |
| top_users[].city | 地市 |
| top_users[].district | 区县(过滤参数 district 作用于此字段) |
| top_users[].avg_score | 平均低满概率 1~100(2 位小数) |

```json
// curl -G .../frequent-unsatisfied-users --data-urlencode "district=乐清市"
{"code": 200, "msg": "ok",
 "data": {"top_users": [
   {"user_id": "wzyqa68703849", "unsatisfied_count": 3, "city": "温州市",
    "district": "乐清市", "avg_score": 98.25}]}}
```

### 6.7 环比对比 `GET /api/user-static/comparison`

**统计口径**: 数据来自 `top1k.db` 的周期表(`static_2day_top1k.py` 产出,
每张表 = **相邻两天 real_top_1k 名单的交集**, 无相邻数据时为单日全量, 两天一周期):

- 上周期超低满用户数 = 倒数第二张周期表的人数
- 当前周期超低满用户数 = 最新一张周期表的人数
- 只有 1 个周期时仅返回当前周期(不猜测上周期)

```json
{"code": 200, "msg": "ok",
 "data": [{"static_type": "上周期超低满用户数", "count": 47},
          {"static_type": "当前周期超低满用户数", "count": 22}]}
```

---

## 附录: 模块 ↔ 数据源对照

| 模块 | 数据源 | 前置脚本 |
| --- | --- | --- |
| common / satisfaction / statistics 表格 | temp/{日期}/all_scores_{城市}_{日期}.db | 入库管道 p2 |
| statistics 详情 | temp/{日期}/joined_wide_{日期}.db | 入库管道 p1 |
| networkQualityPredict | temp/{日期}/real_top_1k / ts_predict parquet | 入库管道 p3/p4 |
| top_1k_bad_user | temp/top1k.db(表名=统计日期) | static_2day_top1k.py |
| user-static 大屏 | temp/screen_stats.db | static_screen_stats.py |
