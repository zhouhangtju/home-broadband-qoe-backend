#!/usr/bin/env bash
# /api/networkQualityPredict 接口 curl 测试
# 前置: cd source && uvicorn main_app:app --port 8000
BASE_URL="${BASE_URL:-http://127.0.0.1:8000}"
DATE="20260727"
CITY="杭州市"
USER_ID="hzfya88743351"

echo "== getPredicedUserInfo 名单第一页 =="
curl -s -X POST "$BASE_URL/api/networkQualityPredict/getPredicedUserInfo" \
    -H "Content-Type: application/json" \
    -d "{\"datetime\": \"$DATE\", \"pageIndex\": 1, \"pageRowSize\": 10}"
echo; echo

echo "== getPredicedUserInfo 城市过滤(杭州市) =="
curl -s -X POST "$BASE_URL/api/networkQualityPredict/getPredicedUserInfo" \
    -H "Content-Type: application/json" \
    -d "{\"datetime\": \"$DATE\", \"city\": \"$CITY\", \"pageIndex\": 1, \"pageRowSize\": 5}"
echo; echo

echo "== getPredicedUserInfo 指定用户 =="
curl -s -X POST "$BASE_URL/api/networkQualityPredict/getPredicedUserInfo" \
    -H "Content-Type: application/json" \
    -d "{\"datetime\": \"$DATE\", \"userId\": \"$USER_ID\"}"
echo; echo

echo "== getPredicedUserNetworkQuality 指定用户后两天预测 =="
curl -s -X POST "$BASE_URL/api/networkQualityPredict/getPredicedUserNetworkQuality" \
    -H "Content-Type: application/json" \
    -d "{\"datetime\": \"$DATE\", \"userId\": \"$USER_ID\"}" | head -c 2000
echo
