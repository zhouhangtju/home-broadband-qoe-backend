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
