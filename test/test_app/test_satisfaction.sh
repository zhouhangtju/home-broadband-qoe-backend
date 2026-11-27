#!/usr/bin/env bash
# /api/satisfaction 接口 curl 测试
# 前置: cd source && uvicorn main_app:app --port 8000
BASE_URL="${BASE_URL:-http://127.0.0.1:8000}"
DATE="20260727"
CITY="杭州市"

echo "== getCitySatisfaction 杭州市各区县质差计数 =="
curl -s -X POST "$BASE_URL/api/satisfaction/getCitySatisfaction" \
    -H "Content-Type: application/json" \
    -d "{\"datetime_str\": \"$DATE\", \"city\": \"$CITY\"}"
echo; echo

echo "== getListTableData 杭州市第一页 =="
curl -s -X POST "$BASE_URL/api/satisfaction/getListTableData" \
    -H "Content-Type: application/json" \
    -d "{\"datetime_str\": \"$DATE\", \"city\": \"$CITY\", \"pageIndex\": 1, \"pageRowSize\": 10}"
echo; echo

echo "== getListTableData 分数过滤(60~70) =="
curl -s -X POST "$BASE_URL/api/satisfaction/getListTableData" \
    -H "Content-Type: application/json" \
    -d "{\"datetime_str\": \"$DATE\", \"city\": \"$CITY\", \"beginScore\": 60, \"endScore\": 70, \"pageIndex\": 1, \"pageRowSize\": 10}"
echo; echo

echo "== getListTableData 指定用户 =="
curl -s -X POST "$BASE_URL/api/satisfaction/getListTableData" \
    -H "Content-Type: application/json" \
    -d "{\"datetime_str\": \"$DATE\", \"city\": \"$CITY\", \"userId\": \"hzfya88743351\"}"
echo
