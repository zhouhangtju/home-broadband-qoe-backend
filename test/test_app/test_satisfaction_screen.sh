#!/usr/bin/env bash
# /api/user-static 满意度大屏接口 curl 测试 (GET)
# 前置: 1) static/static_2day_top1k.py 与 static/static_screen_stats.py 已运行
#       2) cd source && uvicorn main_app:app --port 8000
BASE_URL="${BASE_URL:-http://127.0.0.1:8000}"

echo "== 左上 超低满用户趋势 /trend =="
curl -s "$BASE_URL/api/user-static/trend"
echo; echo

echo "== 左中 满意度占比 /satisfaction-analysis =="
curl -s "$BASE_URL/api/user-static/satisfaction-analysis"
echo; echo

echo "== 左下 超低满用户明细 /unsatisfied-users (前 3 条) =="
curl -s "$BASE_URL/api/user-static/unsatisfied-users" | head -c 400
echo; echo

echo "== 左下 按区县过滤 /unsatisfied-users?district=富阳区 =="
# 中文参数需让 curl 编码(-G + --data-urlencode), 直接写在 URL 里会被 uvicorn 拒绝
curl -s -G "$BASE_URL/api/user-static/unsatisfied-users" --data-urlencode "district=富阳区" | head -c 300
echo; echo

echo "== 中间 地区分布 /district-distribution =="
curl -s "$BASE_URL/api/user-static/district-distribution"
echo; echo

echo "== 右上 用户变化 /user_static_change =="
curl -s "$BASE_URL/api/user-static/user_static_change"
echo; echo

echo "== 右中 频繁超低满 Top10 /frequent-unsatisfied-users =="
curl -s "$BASE_URL/api/user-static/frequent-unsatisfied-users"
echo; echo

echo "== 右下 环比对比 /comparison =="
curl -s "$BASE_URL/api/user-static/comparison"
echo
