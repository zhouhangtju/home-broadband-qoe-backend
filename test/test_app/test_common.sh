#!/usr/bin/env bash
# /api/common 接口 curl 测试
# 前置: cd source && uvicorn main_app:app --port 8000
BASE_URL="${BASE_URL:-http://127.0.0.1:8000}"
DATE="20260727"
CITY="杭州市"

echo "== getCity 城市列表 =="
curl -s -X POST "$BASE_URL/api/common/getCity" \
    -H "Content-Type: application/json" \
    -d "{\"datetime_str\": \"$DATE\"}"
echo; echo

echo "== getAllDistrict 杭州市区县 =="
curl -s -X POST "$BASE_URL/api/common/getAllDistrict" \
    -H "Content-Type: application/json" \
    -d "{\"datetime_str\": \"$DATE\", \"city\": \"$CITY\"}"
echo
