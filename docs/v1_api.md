# 后端 API 接口文档

> 网络质量分析系统 · 基于代码自动整理
> 更新日期:2026-08-26 · 对应分支:`web`

## 1. 概述

| 项目 | 说明 |
| --- | --- |
| 服务框架 | FastAPI (uvicorn) |
| 默认地址 | `http://localhost:10000` |
| 端口/主机 | 环境变量 `API_PORT`(默认 10000)、`API_HOST`(默认 0.0.0.0) |
| 数据格式 | 请求与响应均为 `application/json; charset=utf-8` |
| 认证方式 | 无需认证 |
| 在线调试 | FastAPI 自带 Swagger:`http://localhost:10000/docs` |

### 1.1 通用响应格式

绝大多数接口使用统一响应体 `SuccessResponse`:

```json
{
  "code": 200,
  "msg": "success",
  "data": "……各接口具体结构见下文……"
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| code | int | 200 表示成功 |
| msg | string | 响应消息,成功时为 `success` |
| data | any | 业务数据,结构随接口变化 |

用户统计模块(`/api/user-static`)的接口同样返回 `code / msg / data` 三段结构。

### 1.2 通用错误响应

服务端异常时返回 HTTP 500,响应体格式:

```json
{
  "code": 500,
  "msg": "获取城市列表失败: database is locked",
  "data": ""
}
```

### 1.3 日期格式约定

| 接口分组 | 日期格式 | 示例 |
| --- | --- | --- |
| 满意度 / 网络统计表格查询 | `YYYY-MM-DD` 或 `YYYY_MM_DD` | `2026-01-29`、`2026_01_29` |
| 城市满意度(`getCitySatisfaction`) | 额外支持 `YYYYMMDD` | `20260129` |
| 网络质量详情(7 日数据) | 返回 `YYYYMMDD` | `20260129` |

### 1.4 接口清单总览

| 模块 | 前缀 | 接口数 |
| --- | --- | --- |
| 通用功能模块 | `/api/common` | 2 |
| 预测功能模块 | `/api/networkQualityPredict` | 2 |
| 统计功能模块 | `/api/networkQualityStatistics` | 3 |
| 满意度功能模块 | `/api/satisfaction` | 2 |
| 1000 名最不满意用户模块 | `/api/top_1k_bad_user` | 2 |
| 用户统计模块 | `/api/user-static` | 7 |

---

## 2. 通用功能模块(`/api/common`)

### 2.1 获取城市列表

- **接口地址**:`POST /api/common/getCity`
- **功能说明**:从 `static_data.db` 的 `area_day` 表中获取所有不重复的地市名称,按名称排序返回。
- **入参**:无(无需请求体,传空 body 即可)。

**响应样例**:

```json
{
  "code": 200,
  "msg": "success",
  "data": [
    { "name": "杭州", "value": "杭州" },
    { "name": "嘉兴", "value": "嘉兴" },
    { "name": "台州", "value": "台州" },
    { "name": "温州", "value": "温州" }
  ]
}
```

**出参说明**(`data` 为数组):

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| name | string | 城市显示名称 |
| value | string | 城市值(与 name 相同) |

---

### 2.2 获取所有区县

- **接口地址**:`POST /api/common/getAllDistrict`
- **功能说明**:获取指定地市下的所有不重复区县名称,按名称排序。

**入参说明**:

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| city | string | 是 | 地市名称;传空字符串时返回全部区县 |

**请求样例**:

```json
{
  "city": "杭州市"
}
```

**响应样例**:

```json
{
  "code": 200,
  "msg": "success",
  "data": {
    "total": 3,
    "data": ["上城区", "西湖区", "余杭区"]
  }
}
```

**出参说明**(`data` 为对象):

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| total | int | 区县数量 |
| data | string[] | 区县名称列表(已排序) |

---

## 3. 预测功能模块(`/api/networkQualityPredict`)

> 数据来源:`/predict_time_data/predictions.json` 文件(内存加载后过滤)。

### 3.1 获取预测的用户(分页)

- **接口地址**:`POST /api/networkQualityPredict/getPredicedUserInfo`
- **功能说明**:按用户 ID / 地市 / 区县筛选预测用户列表。结果按 `user_id` 去重后分页返回。
- **匹配规则**:`userId`、`city`、`district` 均为**精确匹配**,条件之间为"与"关系;不传则不过滤。

**入参说明**:

| 字段 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| userId | string | 否 | `""` | 用户账号,精确匹配 |
| city | string | 否 | `""` | 地市名称(对应数据中的 `area_name`) |
| district | string | 否 | `""` | 区县名称(对应数据中的 `city_name`) |
| pageIndex | int | 否 | 1 | 页码,小于 1 按 1 处理 |
| pageRowSize | int | 否 | 10 | 每页条数,范围 1~100 |

**请求样例**:

```json
{
  "userId": "",
  "city": "温州市",
  "district": "龙湾区",
  "pageIndex": 1,
  "pageRowSize": 10
}
```

**响应样例**:

```json
{
  "code": 200,
  "msg": "success",
  "data": {
    "total": 2,
    "data": [
      { "user_id": "wzlwa12900623", "city": "温州市", "district": "龙湾区" },
      { "user_id": "wzlwb38306836", "city": "温州市", "district": "龙湾区" }
    ],
    "pageIndex": 1,
    "pageRowSize": 10
  }
}
```

**出参说明**(`data` 为对象):

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| total | int | 去重后符合条件的用户总数 |
| data | array | 当前页用户列表 |
| data[].user_id | string | 用户账号 |
| data[].city | string | 地市名称 |
| data[].district | string | 区县名称 |
| pageIndex | int | 当前页码 |
| pageRowSize | int | 每页条数 |

---

### 3.2 获取预测的用户网络质量

- **接口地址**:`POST /api/networkQualityPredict/getPredicedUserNetworkQuality`
- **功能说明**:查询指定用户在网络质量预测结果中的明细数据(即 `predictions.json` 中该用户 `predict_data.data` 列表)。未找到用户时返回空列表。

**入参说明**:

| 字段 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| user_id | string | 否 | `""` | 用户账号,精确匹配;为空直接返回空数据 |

**请求样例**:

```json
{
  "user_id": "hzlpa06862799"
}
```

**响应样例**:

```json
{
  "code": 200,
  "msg": "success",
  "data": {
    "total": 7,
    "data": [
      { "date": "2026-01-23", "score": 8.5 },
      { "date": "2026-01-24", "score": 7.0 }
    ]
  }
}
```

**出参说明**(`data` 为对象):

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| total | int | 明细条数 |
| data | array | 预测明细列表,**内部字段以 `/predict_time_data/predictions.json` 实际内容为准**(上方样例仅为示意) |

---

## 4. 统计功能模块(`/api/networkQualityStatistics`)

### 4.1 获取区块统计数据

- **接口地址**:`POST /api/networkQualityStatistics/getBlockList`
- **功能说明**:返回网络质量概览区块指标。**当前实现为固定演示数据,未接数据库。**
- **入参**:无。

**响应样例**:

```json
{
  "code": 200,
  "msg": "success",
  "data": [
    {
      "name": "总体网络质量",
      "value": "05",
      "compareValue": "0",
      "compareIndexName": "较上月",
      "compareChangeType": "up"
    },
    {
      "name": "同比增长",
      "value": "0",
      "compareValue": "0",
      "compareIndexName": "较去年同期",
      "compareChangeType": "up"
    },
    {
      "name": "环比增长",
      "value": "0",
      "compareValue": "0",
      "compareIndexName": "较上月",
      "compareChangeType": "up"
    }
  ]
}
```

**出参说明**(`data` 为数组,固定 3 项):

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| name | string | 指标名称:总体网络质量 / 同比增长 / 环比增长 |
| value | string | 当前值 |
| compareValue | string | 对比值 |
| compareIndexName | string | 对比说明:较上月 / 较去年同期 |
| compareChangeType | string | 趋势方向:`up` / `down` |

---

### 4.2 获取网络统计分页表格数据

- **接口地址**:`POST /api/networkQualityStatistics/getListTableData`
- **功能说明**:按地市 + 日期范围(或按用户 ID)查询用户网络质量满意度列表,分页返回。内部复用满意度查询结果并加工。

**入参说明**:

| 字段 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| city | string | 条件必填* | null | 地市名称 |
| startDate | string | 条件必填* | null | 开始日期,`YYYY-MM-DD` |
| endDate | string | 条件必填* | null | 结束日期,`YYYY-MM-DD` |
| userId | string | 否 | null | 用户账号;**传入后走用户查询逻辑,忽略 city/日期约束** |
| pageIndex | int | 否 | 1 | 页码,≥1 |
| pageRowSize | int | 否 | 10 | 每页条数,1~100 |
| beginScore | int | 否 | 1 | 满意度分数下限(仅非 userId 查询生效;非法值自动回退为 1) |
| endScore | int | 否 | 10 | 满意度分数上限(仅非 userId 查询生效;非法值自动回退为 10) |

> \* **业务校验**:不传 `userId` 时,`city`、`startDate`、`endDate` 必须提供,且日期区间 ≤ 90 天、开始日期不得晚于结束日期,否则返回 500。

**请求样例(按地市 + 日期)**:

```json
{
  "city": "温州市",
  "startDate": "2026-01-01",
  "endDate": "2026-01-29",
  "pageIndex": 1,
  "pageRowSize": 10,
  "userId": null,
  "beginScore": 1,
  "endScore": 10
}
```

**请求样例(按用户)**:

```json
{
  "city": null,
  "startDate": null,
  "endDate": null,
  "pageIndex": 1,
  "pageRowSize": 10,
  "userId": "wzlwa12900623",
  "beginScore": 1,
  "endScore": 10
}
```

**响应样例**:

```json
{
  "code": 200,
  "msg": "success",
  "data": {
    "list": [
      {
        "customerAccount": "wzlwa12900623",
        "city": "龙湾区",
        "date": "2026-01-29",
        "score": 7.0,
        "id": "wzlwa12900623"
      },
      {
        "customerAccount": "wzlwb38306836",
        "city": "龙湾区",
        "date": "2026-01-29",
        "score": 8.0,
        "id": "wzlwb38306836"
      }
    ],
    "pageIndex": 1,
    "total": 2
  }
}
```

**出参说明**(`data` 为对象):

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| list | array | 表格数据列表 |
| list[].customerAccount | string | 用户账号 |
| list[].city | string | 区县名称(取自数据表 `CITY_NAME` 字段) |
| list[].date | string | 统计日期(非 userId 查询时等于请求的 `endDate`) |
| list[].score | float | 网络质量满意度得分(label1_1,1~10) |
| list[].id | string | 行 ID,同用户账号,可用于详情跳转 |
| pageIndex | int | 当前页码 |
| total | int | 总条数 |

---

### 4.3 获取网络质量详情列表(用户近 7 日指标)

- **接口地址**:`POST /api/networkQualityStatistics/getSatisfactionListTableData`
- **功能说明**:查询指定用户**最近可用 7 天**的网络质量日指标及异常判定结果。数据来源:`/predict_data/merged_wide_table_YYYYMMDD.csv` 文件(8 进程并发检索)。

**入参说明**:

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| record_id | string | 是 | 用户账号(用户名) |

**请求样例**:

```json
{
  "record_id": "wzyja32057968"
}
```

**响应样例**:

```json
{
  "code": 200,
  "msg": "success",
  "data": {
    "list": [
      {
        "date": "20260112",
        "LOSTPCK_RATE": "0.0312",
        "TCP_GT300_RATE": "0.0210",
        "WEBTESTFIRSTRESPONSEDELAY": "350",
        "WEBTESTCONNECTDELAY": "45",
        "WEBTESTDNSPARSEDELAY": "18",
        "CPU_UTILIZATION_MAX": "0.65",
        "MEMORY_UTILIZATION_MAX": "0.78",
        "SUBDEVICEAVERRXRATE": "820",
        "if_abnormal": true,
        "abnormal_feature": "丢包率,网页首包时延"
      },
      {
        "date": "20260113",
        "LOSTPCK_RATE": "0.0050",
        "TCP_GT300_RATE": "0.0100",
        "WEBTESTFIRSTRESPONSEDELAY": "120",
        "WEBTESTCONNECTDELAY": "30",
        "WEBTESTDNSPARSEDELAY": "12",
        "CPU_UTILIZATION_MAX": "0.40",
        "MEMORY_UTILIZATION_MAX": "0.60",
        "SUBDEVICEAVERRXRATE": "1500",
        "if_abnormal": false,
        "abnormal_feature": ""
      }
    ],
    "total": 7
  }
}
```

**出参说明**(`data` 为对象):

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| list | array | 近 7 日数据,按日期升序 |
| list[].date | string | 日期,`YYYYMMDD` 格式 |
| list[].LOSTPCK_RATE | string | 丢包率;当天无数据时为 `""` |
| list[].TCP_GT300_RATE | string | TCP 高延时占比 |
| list[].WEBTESTFIRSTRESPONSEDELAY | string | 网页首包时延(ms) |
| list[].WEBTESTCONNECTDELAY | string | 网页 TCP 连接时延(ms) |
| list[].WEBTESTDNSPARSEDELAY | string | 网页 DNS 解析时延(ms) |
| list[].CPU_UTILIZATION_MAX | string | CPU 峰值利用率 |
| list[].MEMORY_UTILIZATION_MAX | string | 内存峰值使用率 |
| list[].SUBDEVICEAVERRXRATE | string | 子设备平均接收速率 |
| list[].if_abnormal | boolean | 当天是否存在异常指标 |
| list[].abnormal_feature | string | 异常特征中文名,逗号分隔;无异常为 `""`。可能取值:丢包率、TCP高延时占比、网页首包时延、网页TCP连接时延、网页DNS解析时延、CPU峰值利用率、内存峰值使用率、子设备平均接受速率 |
| total | int | 返回条数(最多 7) |

> 说明:指标值均为字符串形式(原样来自 CSV),前端需自行转数值。当天无数据时各指标为空字符串且 `if_abnormal` 为 `false`。

---

## 5. 满意度功能模块(`/api/satisfaction`)

### 5.1 获取满意度分页表格数据

- **接口地址**:`POST /api/satisfaction/getListTableData`
- **功能说明**:按地市 + 日期范围(或按用户 ID)查询用户满意度明细,分页返回。数据按"地市分库 + 日期分表"的 SQLite 存储,支持跨月查询。

**入参说明**(与 4.2 完全一致):

| 字段 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| city | string | 条件必填* | null | 地市名称 |
| startDate | string | 条件必填* | null | 开始日期,`YYYY-MM-DD` 或 `YYYY_MM_DD` |
| endDate | string | 条件必填* | null | 结束日期 |
| userId | string | 否 | null | 用户账号;传入后分页参数被忽略,返回该用户全部记录 |
| pageIndex | int | 否 | 1 | 页码,≥1 |
| pageRowSize | int | 否 | 10 | 每页条数,1~100 |
| beginScore | int | 否 | 1 | 分数下限(仅非 userId 查询生效) |
| endScore | int | 否 | 10 | 分数上限(仅非 userId 查询生效) |

> \* 不传 `userId` 时,`city`、`startDate`、`endDate` 必填,区间 ≤ 90 天;传 `userId` 时日期可省略,默认查询最近 30 天(最多 30 天),且未传 `city` 会自动反查用户所属地市。

**请求样例(按地市 + 日期)**:

```json
{
  "city": "温州市",
  "startDate": "2026-01-29",
  "endDate": "2026-01-29",
  "pageIndex": 1,
  "pageRowSize": 10,
  "userId": null,
  "beginScore": 1,
  "endScore": 10
}
```

**响应样例(非 userId 查询)**:

```json
{
  "code": 200,
  "msg": "success",
  "data": {
    "list": [
      {
        "customerAccount": "wzlwa12900623",
        "city": "龙湾区",
        "network_quality_satisfaction": 7.0,
        "installation_service_satisfaction": 10.0,
        "date": "2026-01-29"
      },
      {
        "customerAccount": "wzlwb38306836",
        "city": "龙湾区",
        "network_quality_satisfaction": 8.0,
        "installation_service_satisfaction": 10.0,
        "date": "2026-01-29"
      }
    ],
    "pageIndex": 1,
    "total": 2
  }
}
```

**请求样例(按用户)**:

```json
{
  "city": null,
  "startDate": null,
  "endDate": null,
  "pageIndex": 1,
  "pageRowSize": 10,
  "userId": "wzlwa12900623",
  "beginScore": 1,
  "endScore": 10
}
```

**响应样例(userId 查询)**:

```json
{
  "code": 200,
  "msg": "success",
  "data": {
    "list": [
      {
        "customerAccount": "wzlwa12900623",
        "city": "龙湾区",
        "areaName": "温州市",
        "network_quality_satisfaction": 7.0,
        "installation_service_satisfaction": 10.0,
        "date": "2026-01-28"
      },
      {
        "customerAccount": "wzlwa12900623",
        "city": "龙湾区",
        "areaName": "温州市",
        "network_quality_satisfaction": 6.5,
        "installation_service_satisfaction": 9.0,
        "date": "2026-01-27"
      }
    ],
    "pageIndex": 1,
    "total": 2,
    "city": "温州市",
    "date_range": {
      "start_date": "2025-12-30",
      "end_date": "2026-01-28",
      "days_queried": 30,
      "months_queried": ["2025_12", "2026_01"]
    }
  }
}
```

**出参说明**(`data` 为对象):

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| list | array | 满意度记录列表,按日期降序 |
| list[].customerAccount | string | 用户账号 |
| list[].city | string | 区县名称(`CITY_NAME`) |
| list[].areaName | string | 地市名称(`AREA_NAME`),**仅 userId 查询时返回** |
| list[].network_quality_satisfaction | float | 网络质量满意度(label1_1,1~10;原值 ≤0 时置为 1) |
| list[].installation_service_satisfaction | float | 装维服务满意度(label1_2,1~10;原值 ≤0 时置为 1) |
| list[].date | string | 记录日期 |
| pageIndex | int | 当前页码 |
| total | int | 总条数 |
| city | string | 实际查询的地市,**仅 userId 查询时返回** |
| date_range | object | 实际查询的日期范围信息,**仅 userId 查询时返回** |
| date_range.start_date / end_date | string | 起止日期 |
| date_range.days_queried | int | 查询天数 |
| date_range.months_queried | string[] | 涉及月份,`YYYY_MM` |
| message | string | 找不到用户所属城市时返回提示,此时 `list` 为空 |

> 注意:非 userId 查询时 `list` 内按账号去重(每页内去重,同账号只保留第一条),`total` 为去重前的符合条件总数;`date` 等于请求的 `startDate`。

---

### 5.2 获取地市满意度数据(按区县汇总)

- **接口地址**:`POST /api/satisfaction/getCitySatisfaction`
- **功能说明**:从 `area_day` 统计表按区县汇总满意度数量与占比,结果按满意度占比降序排列。

**入参说明**:

| 字段 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| city | string | 否 | null | 地市名称,不传则汇总全部 |
| startDate | string | 否 | null | 开始日期,支持 `YYYY-MM-DD` / `YYYY_MM_DD` / `YYYYMMDD` |
| endDate | string | 否 | null | 结束日期,格式同上 |

**请求样例**:

```json
{
  "city": "杭州市",
  "startDate": "2026-01-01",
  "endDate": "2026-01-31"
}
```

**响应样例**:

```json
{
  "code": 200,
  "msg": "success",
  "data": [
    {
      "name": "上城区",
      "satisfied": 1520,
      "unsatisfied": 320,
      "sunsatisfied": 60,
      "total": 1900,
      "percent": 80.0
    },
    {
      "name": "西湖区",
      "satisfied": 2100,
      "unsatisfied": 700,
      "sunsatisfied": 200,
      "total": 3000,
      "percent": 70.0
    }
  ]
}
```

**出参说明**(`data` 为数组):

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| name | string | 区县名称(`CITY_NAME`) |
| satisfied | int | 满意用户数 |
| unsatisfied | int | 不满意用户数 |
| sunsatisfied | int | 超低满用户数 |
| total | int | 总用户数 |
| percent | float | 满意度占比(%),保留 2 位小数;总数为 0 时为 0.0 |

---

## 6. 1000 名最不满意用户模块

### 6.1 获取 1000 名最不满意用户(分页)

- **接口地址**:`POST /api/top_1k_bad_user`
- **功能说明**:从 `top1k_week` 表取**最新批次(batch_id 最大)**的数据,按平均评分升序(分数越低越不满意)取前 1000 名,支持城市/区县过滤与分页。

**入参说明**:

| 字段 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| pageIndex | int | 否 | 1 | 页码,<1 按 1 处理 |
| pageRowSize | int | 否 | 10 | 每页条数,<1 按 10 处理 |
| city | string | 否 | null | 城市名称(`CITY_NAME`) |
| district | string | 否 | null | 区县名称(`AREA_NAME`) |

**请求样例**:

```json
{
  "pageIndex": 1,
  "pageRowSize": 10,
  "city": "温州市",
  "district": "龙湾区"
}
```

**响应样例**:

```json
{
  "code": 200,
  "msg": "success",
  "data": {
    "list": [
      {
        "username": "wzlwa12900623",
        "city": "温州市",
        "district": "龙湾区",
        "score": 1.2,
        "batch_id": 20260129
      },
      {
        "username": "wzlwb38306836",
        "city": "温州市",
        "district": "龙湾区",
        "score": 1.5,
        "batch_id": 20260129
      }
    ],
    "pageIndex": 1,
    "total": 1000
  }
}
```

**出参说明**(`data` 为对象):

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| list | array | 用户列表,按评分升序 |
| list[].username | string | 用户账号(`ACCOUNT`) |
| list[].city | string | 城市(`CITY_NAME`),空值返回 `""` |
| list[].district | string | 区县(`AREA_NAME`),空值返回 `""` |
| list[].score | float | 平均评分(`avg_label1_1`),保留 1 位小数;可能为 null |
| list[].batch_id | int | 数据批次 ID(格式为日期数字,如 `20260129`) |
| pageIndex | int | 当前页码 |
| total | int | 符合条件总数(上限 1000) |

---

### 6.2 导出 1000 名最不满意用户(CSV)

- **接口地址**:`GET /api/top_1k_bad_user/export`
- **功能说明**:导出最新批次的 1000 名最不满意用户为 CSV 文件(UTF-8 with BOM,Excel 可直接打开)。**当前实现固定导出全量数据,忽略 city/district 参数。**
- **入参**:无。

**请求样例**:

```bash
curl -o top_1k_bad_user_20260129.csv "http://localhost:10000/api/top_1k_bad_user/export"
```

**响应**:

- **Content-Type**:`text/csv`
- **Content-Disposition**:`attachment; filename="top_1k_bad_user_20260129.csv"`(文件名中的数字为批次 batch_id)
- **文件内容样例**:

```csv
用户名,城市,区县,评分
wzlwa12900623,温州市,龙湾区,1.2
wzlwb38306836,温州市,龙湾区,1.5
```

---

## 7. 用户统计模块(`/api/user-static`)

> 本模块全部为 **GET** 接口,均支持可选查询参数 `district`(地区筛选,如 `杭州市`;不传则统计全部地区)。
> 数据来源:`area_day`(区域日统计)与 `top1k_week`(周度 TOP1K)两张表;"统计周期"由 `top1k_week` 中最新两个 `batch_id` 决定。
>
> ⚠️ 口径提示:`area_day` 表中 `AREA_NAME` 为地市、`CITY_NAME` 为区县,而 `top1k_week` 表恰好相反。因此 `district` 参数在基于 `area_day` 的接口(trend / satisfaction-analysis / district-distribution)中为地市名称;在直接过滤 `top1k_week` 的接口(unsatisfied-users)中实际作用于 `top1k_week.area_name`(区县口径)。建议联调时用真实数据确认。

**通用请求形式**:

```
GET /api/user-static/{endpoint}?district=杭州市
```

### 7.1 低满意用户趋势(近 30 天)

- **接口地址**:`GET /api/user-static/trend`
- **功能说明**:按天返回近 30 天超低满用户数量(基于 `created_at` 最近 30 个时间戳逐日累计)。

**响应样例**:

```json
{
  "code": 200,
  "msg": "success",
  "data": [
    { "date": "2026-01-01", "count": 320 },
    { "date": "2026-01-02", "count": 335 },
    { "date": "2026-01-03", "count": 310 }
  ]
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| data[].date | string | 日期,`YYYY-MM-DD` |
| data[].count | int | 当天超低满用户数 |

### 7.2 超低满用户明细(Top 20)

- **接口地址**:`GET /api/user-static/unsatisfied-users`
- **功能说明**:取最新批次评分最低的 20 名用户,聚合其历史数据(首次出现日期、平均评分),按评分升序返回。

**响应样例**:

```json
{
  "code": 200,
  "msg": "success",
  "data": [
    {
      "user_id": "wzlwa12900623",
      "district": "温州市",
      "first_appear_date": "2025-12-05",
      "score": 1
    },
    {
      "user_id": "hzyjb11059620",
      "district": "杭州市",
      "first_appear_date": "2025-12-12",
      "score": 1
    }
  ]
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| data[].user_id | string | 用户账号 |
| data[].district | string | 用户所属地区名称(取自 `top1k_week.area_name`) |
| data[].first_appear_date | string | 首次出现日期(首次进入统计表),`YYYY-MM-DD` |
| data[].score | int | 平均评分(取整) |

### 7.3 满意度占比分析

- **接口地址**:`GET /api/user-static/satisfaction-analysis`
- **功能说明**:按最新统计周期汇总三类用户占比。

**响应样例**:

```json
{
  "code": 200,
  "msg": "success",
  "data": [
    { "satisfaction": "超低满用户占比", "percentage": 5.2 },
    { "satisfaction": "低满用户占比", "percentage": 12.8 },
    { "satisfaction": "满意用户占比", "percentage": 82.0 }
  ]
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| data[].satisfaction | string | 分类:超低满用户占比 / 低满用户占比 / 满意用户占比 |
| data[].percentage | float | 占比(数量,非百分比换算) |

### 7.4 地区用户分布(地图)

- **接口地址**:`GET /api/user-static/district-distribution`
- **功能说明**:取 `record_date` 最新一天,按地区汇总超低满用户数。

**响应样例**:

```json
{
  "code": 200,
  "msg": "success",
  "data": [
    { "district": "杭州市", "count": 250 },
    { "district": "宁波市", "count": 180 },
    { "district": "温州市", "count": 160 }
  ]
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| data[].district | string | 地市名称 |
| data[].count | int | 该地区超低满用户数 |

### 7.5 用户变化情况(最新两周期对比)

- **接口地址**:`GET /api/user-static/user_static_change`
- **功能说明**:对比 `top1k_week` 最新两个批次用户名单,统计新增/减少/净增用户数及占比(占比分母为上一周期用户总数)。

**响应样例**:

```json
{
  "code": 200,
  "msg": "success",
  "data": [
    { "change_type": "新增用户", "count": 120, "percentage": 12.0 },
    { "change_type": "减少用户", "count": 95, "percentage": 9.5 },
    { "change_type": "净增用户", "count": 25, "percentage": 2.5 }
  ]
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| data[].change_type | string | 变化类型:新增用户 / 减少用户 / 净增用户 |
| data[].count | int | 用户数 |
| data[].percentage | float | 占上周期用户总数百分比(%),保留 2 位小数 |

### 7.6 频繁低满意用户清单(Top 10)

- **接口地址**:`GET /api/user-static/frequent-unsatisfied-users`
- **功能说明**:统计历史上进入 TOP1K 统计次数 ≥ 2 的用户,按出现次数降序取前 10。

**响应样例**:

```json
{
  "code": 200,
  "msg": "success",
  "data": {
    "top_users": [
      { "user_id": "wzlwa12900623", "unsatisfied_count": 15, "district": "温州市", "avg_score": 1.8 },
      { "user_id": "hzyjb11059620", "unsatisfied_count": 12, "district": "杭州市", "avg_score": 2.1 }
    ]
  }
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| data.top_users | array | Top 10 用户列表 |
| data.top_users[].user_id | string | 用户账号 |
| data.top_users[].unsatisfied_count | int | 进入统计表次数 |
| data.top_users[].district | string | 用户所属地区名称(取自 `top1k_week.area_name`) |
| data.top_users[].avg_score | float | 平均评分,保留 2 位小数 |

### 7.7 用户数量环比对比

- **接口地址**:`GET /api/user-static/comparison`
- **功能说明**:返回最新两个统计批次的超低满用户数量。

**响应样例**:

```json
{
  "code": 200,
  "msg": "success",
  "data": [
    { "static_type": "上周期超低满用户数", "count": 980 },
    { "static_type": "当前周期超低满用户数", "count": 1005 }
  ]
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| data[].static_type | string | 统计类型:上周期超低满用户数 / 当前周期超低满用户数 |
| data[].count | int | 用户数 |

---

## 8. 其他说明

### 8.1 前端页面

- `GET /` — 返回前端首页 `app/index.html`;静态资源挂载于 `/js`、`/css`、`/img`、`/static`、`/fonts`。

### 8.2 已知实现细节(对接时注意)

1. **接口命名**:预测模块接口名中的 `Prediced` 为既有拼写(非 `Predicted`),对接时请以本文档路径为准。
2. **字段命名风格不统一**:`getPredicedUserInfo` 用 `userId/pageIndex`(驼峰),`getPredicedUserNetworkQuality` 用 `user_id`(下划线),请分别对待。
3. **城市/区县语义**:本项目数据表中 `AREA_NAME` 为地市、`CITY_NAME` 为区县(历史命名原因);`top_1k_bad_user` 模块返回的 `city`/`district` 已按业务语义映射正确。
4. **`getBlockList` 当前为写死的演示数据**,待接入真实统计。
5. **CSV 导出接口**(`top_1k_bad_user/export`)的 city/district 过滤参数尚未实现,固定导出全量。
6. **满意度分数**区间为 1~10,原始值缺失或 ≤0 时统一按 1 返回。

### 8.3 未注册但代码中存在的模块

- `user_statistics_mock.py`:用户统计模块的 mock 版路由,未在 `main.py` 注册,线上不生效。
- `schema/root_cause_analysis.py`:根因分析相关 Schema 已定义,但对应路由未注册,暂无对外接口。
