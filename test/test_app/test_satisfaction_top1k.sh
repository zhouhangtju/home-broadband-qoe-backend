#!/usr/bin/env bash
# /api/top_1k_bad_user 接口 curl 测试
# 前置: 1) 已运行 static/static_2day_top1k.py 生成 top1k.db
#       2) cd source && uvicorn main_app:app --port 8000
BASE_URL="${BASE_URL:-http://127.0.0.1:8000}"
DATE="20260728"
CITY="杭州市"

echo "== top_1k_bad_user 名单分页(杭州市) =="
curl -s -X POST "$BASE_URL/api/top_1k_bad_user" \
    -H "Content-Type: application/json" \
    -d "{\"datetime_str\": \"$DATE\", \"city\": \"$CITY\", \"pageIndex\": 1, \"pageRowSize\": 10}"
echo; echo

echo "== top_1k_bad_user 名单分页(全省) =="
curl -s -X POST "$BASE_URL/api/top_1k_bad_user" \
    -H "Content-Type: application/json" \
    -d "{\"datetime_str\": \"$DATE\", \"pageIndex\": 1, \"pageRowSize\": 5}"
echo; echo

echo "== export 导出 CSV(杭州市) =="
curl -s -X POST "$BASE_URL/api/top_1k_bad_user/export" \
    -H "Content-Type: application/json" \
    -d "{\"datetime_str\": \"$DATE\", \"city\": \"$CITY\"}" | head -5
echo

echo "== export 导出 CSV(全省, 保存到文件) =="
curl -s -X POST "$BASE_URL/api/top_1k_bad_user/export" \
    -H "Content-Type: application/json" \
    -d "{\"datetime_str\": \"$DATE\"}" -o "top_1k_${DATE}.csv"
echo "已保存 top_1k_${DATE}.csv, 行数: $(wc -l < "top_1k_${DATE}.csv" | tr -d ' ')"
