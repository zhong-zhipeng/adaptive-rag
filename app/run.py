"""Single-command launcher that starts FastAPI and opens the browser."""

from __future__ import annotations

import argparse
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

import uvicorn


def _wait_and_open(url: str, health_url: str, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(health_url, timeout=1.0) as resp:
                if resp.status == 200:
                    webbrowser.open(url)
                    return
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(0.25)


def main() -> None:
    parser = argparse.ArgumentParser(description="Start Adaptive RAG and open the web UI.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8002, help="Bind port (default: 8002)")
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not automatically open the browser after startup.",
    )
    args = parser.parse_args()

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
