#!/bin/bash
# 把 Adaptive-RAG 演示库恢复到初始状态：先停服务，再清空写操作并重置订单状态。
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
"$DIR/stop.command" >/dev/null 2>&1 || true
DB="$HOME/Library/Application Support/AdaptiveRAGDesktop/data/local/app.db"
if [ ! -f "$DB" ]; then
  echo "找不到演示数据库：$DB"
  exit 1
fi
sqlite3 "$DB" <<'SQL'
DELETE FROM refunds;
DELETE FROM returns;
DELETE FROM audit_logs;
DELETE FROM idempotency_keys;
UPDATE orders SET status='shipped'   WHERE order_id='ORD10001';
UPDATE orders SET status='delivered' WHERE order_id='ORD10002';
UPDATE orders SET status='paid'      WHERE order_id='ORD10003';
SQL
echo "演示数据已重置：ORD10001 shipped / ORD10002 delivered / ORD10003 paid，退款单 0 笔。"
echo "注意：前端聊天记录存在浏览器 localStorage，不受此脚本影响；在网页里清空对话即可。"
