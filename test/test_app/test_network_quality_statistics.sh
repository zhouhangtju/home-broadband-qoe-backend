#!/usr/bin/env bash
# /api/network_quality_statistics 接口 curl 测试
# 前置: cd source && uvicorn main_app:app --port 8000
BASE_URL="${BASE_URL:-http://127.0.0.1:8000}"
DATE="20260727"
CITY="杭州市"
BAD_USER="hzqta89815898"     # 质差用户(有详情)
GOOD_USER="hzlpa58278032"    # 非质差用户(详情为空)

echo "== getListTableData 表格第一页(同满意度口径) =="
curl -s -X POST "$BASE_URL/api/network_quality_statistics/getListTableData" \
    -H "Content-Type: application/json" \
    -d "{\"datetime_str\": \"$DATE\", \"city\": \"$CITY\", \"pageIndex\": 1, \"pageRowSize\": 10}"
echo; echo

echo "== getSatisfactionListTableData 质差用户详情(性能指标+归因) =="
curl -s -X POST "$BASE_URL/api/network_quality_statistics/getSatisfactionListTableData" \
    -H "Content-Type: application/json" \
    -d "{\"datetime_str\": \"$DATE\", \"city\": \"$CITY\", \"userId\": \"$BAD_USER\"}"
echo; echo

echo "== getSatisfactionListTableData 非质差用户(data 应为 null) =="
curl -s -X POST "$BASE_URL/api/network_quality_statistics/getSatisfactionListTableData" \
    -H "Content-Type: application/json" \
    -d "{\"datetime_str\": \"$DATE\", \"city\": \"$CITY\", \"userId\": \"$GOOD_USER\"}"
echo; echo

echo "== getBlockList 区块统计 =="
curl -s -X POST "$BASE_URL/api/network_quality_statistics/getBlockList"
echo
