## 5. 满意度功能模块(`/api/satisfaction`)

### 5.1 获取满意度分页表格数据

- **接口地址**:`POST /api/satisfaction/getListTableData`
- **功能说明**:按地市 + 日期范围(或按用户 ID)查询用户满意度明细,分页返回。数据按"地市分库 + 日期分表"的 SQLite 存储,支持跨月查询。

**入参说明**(与 4.2 完全一致):

| 字段 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| city | string | 条件必填* | null | 地市名称 |
| date | string | 必填* | null | 日期,`YYYY-MM-DD` 或 `YYYY_MM_DD` |
| userId | string | 否 | null | 用户账号;传入后分页参数被忽略,返回该用户全部记录 |
| pageIndex | int | 否 | 1 | 页码,≥1 |
| pageRowSize | int | 否 | 10 | 每页条数,1~100 |
| beginScore | int | 否 | 1 | 低满概率起始 |
| endScore | int | 否 | 10 | 低满概率结束 |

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