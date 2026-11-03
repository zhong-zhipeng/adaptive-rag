#!/bin/bash
PIDFILE="$HOME/Library/Application Support/AdaptiveRAGDesktop/server.pid"
STOPPED=0

if [ -f "$PIDFILE" ]; then
  PID="$(cat "$PIDFILE" 2>/dev/null || true)"
  if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
    kill "$PID" 2>/dev/null || true
    echo "已停止 Adaptive-RAG Python 服务 (PID $PID)"
    STOPPED=1
  fi
  : > "$PIDFILE"
fi

APP_PIDS="$(pgrep -f 'Adaptive-RAG.app/Contents/MacOS/AdaptiveRAGNative' 2>/dev/null || true)"
if [ -n "$APP_PIDS" ]; then
  for PID in $APP_PIDS; do
    kill "$PID" 2>/dev/null || true
  done
  echo "已关闭 Adaptive-RAG 原生窗口"
  STOPPED=1
fi

if [ "$STOPPED" -eq 0 ]; then
  echo "Adaptive-RAG 未在运行"
fi
