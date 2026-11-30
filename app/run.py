"""Single-command launcher that starts FastAPI and opens the browser."""

from __future__ import annotations

import argparse
import http.client
import importlib.util
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

import uvicorn


def _wait_and_open(url: str, health_url: str, timeout: float = 300.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(health_url, timeout=1.0) as resp:
                if resp.status == 200:
                    if not webbrowser.open(url):
                        print(f"请在浏览器打开：{url}")
                    return
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException):
            time.sleep(0.25)
    print(f"等待服务超时，请手动在浏览器打开：{url}")


def _prompt_mode() -> str:
    print()
    print("选择检索与精排模式：")
    print("  [0] 轻量模式（BM25 + 哈希向量与词法精排，无需下载权重，默认）")
    print("  [1] 完整模式（BM25 + bge-small-zh-v1.5 + bge-reranker-base）")
    while True:
        try:
            choice = input("请选择 [0/1]（直接回车选 0）：").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            raise SystemExit(0) from None
        if choice in ("", "0"):
            return "lite"
        if choice == "1":
            return "rerank"
        print("请输入 0 或 1。")


def _ensure_rerank_and_reexec(args: argparse.Namespace) -> bool:
    if importlib.util.find_spec("sentence_transformers") is not None:
        return False
    print("未检测到本地向量与精排依赖，正在安装可选依赖（首次需要下载）…")
    forward = ["--host", args.host, "--port", str(args.port), "--rerank"]
    if args.no_browser:
        forward.append("--no-browser")
    uv_bin = shutil.which("uv")
    if uv_bin:
        cmd = [uv_bin, "run", "--extra", "rerank", "python", "-m", "app.run", *forward]
        result = subprocess.run(cmd, check=False)
        raise SystemExit(result.returncode)
    pip_cmd = [sys.executable, "-m", "pip", "install", "-e", ".[rerank]"]
    result = subprocess.run(pip_cmd, check=False)
    if result.returncode != 0:
        raise SystemExit(result.returncode)
    return False


def main() -> None:
    parser = argparse.ArgumentParser(description="Start Adaptive RAG and open the web UI.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8005, help="Bind port (default: 8005)")
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not automatically open the browser after startup.",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--lite",
        action="store_true",
        help="Use BM25 + hash/lexical fallback without loading local model weights.",
    )
    mode_group.add_argument(
        "--rerank",
        action="store_true",
        help="Enable local bge-small-zh-v1.5 embedding and bge-reranker-base Cross-Encoder.",
    )
    args = parser.parse_args()

    if args.lite:
        mode = "lite"
    elif args.rerank:
        mode = "rerank"
    elif sys.stdin.isatty():
        mode = _prompt_mode()
    else:
        mode = "lite"

    if mode == "lite":
        os.environ["LOCAL_EMBEDDING_ENABLED"] = "false"
        os.environ["CROSS_ENCODER_ENABLED"] = "false"
    else:
        _ensure_rerank_and_reexec(args)
        os.environ["LOCAL_EMBEDDING_ENABLED"] = "true"
        os.environ["CROSS_ENCODER_ENABLED"] = "true"

    browser_host = "127.0.0.1" if args.host == "0.0.0.0" else args.host
    url = f"http://{browser_host}:{args.port}"
    dist_dir = Path("frontend/dist")
    if not dist_dir.exists():
        print("提示：未检测到 frontend/dist，可在 frontend/ 下执行 npm ci && npm run build。")

    if not args.no_browser:
        thread = threading.Thread(
            target=_wait_and_open,
            args=(url, f"{url}/api/v1/health"),
            daemon=True,
        )
        thread.start()

    uvicorn.run("app.asgi:app", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
