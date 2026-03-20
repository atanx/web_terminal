import argparse
import os
import signal
import subprocess
import sys
import time
import urllib.request
from typing import Optional


def _wait_for_health(url: str, timeout_s: float = 10.0) -> None:
    deadline = time.time() + timeout_s
    last_err: Optional[Exception] = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1) as resp:
                if resp.status == 200:
                    return
        except Exception as e:  # noqa: BLE001
            last_err = e
        time.sleep(0.2)

    raise RuntimeError(f"FastAPI server not ready: {last_err}")


def main() -> None:
    parser = argparse.ArgumentParser(description="web-terminal desktop wrapper (pywebview)")
    parser.add_argument("--host", default="127.0.0.1", help="bind host")
    parser.add_argument("--port", default=8005, type=int, help="bind port")
    parser.add_argument("--shell", default="zsh", help="shell: zsh|bash")
    parser.add_argument("--title", default="web-terminal", help="window title")
    args = parser.parse_args()

    # Local import so that "pip install -e .[desktop]" is only needed for desktop mode.
    import webview  # type: ignore

    # Start FastAPI server as a background process.
    env = dict(os.environ)
    env.setdefault("PYTHONUNBUFFERED", "1")
    cmd = [
        sys.executable,
        "-m",
        "uvicorn",
        "web_terminal.server.main:app",
        "--host",
        args.host,
        "--port",
        str(args.port),
    ]

    # Avoid PIPE buffering deadlocks; desktop wrapper doesn't need to parse uvicorn logs.
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
    )

    try:
        health_url = f"http://{args.host}:{args.port}/health"
        _wait_for_health(health_url)

        url = f"http://{args.host}:{args.port}/?shell={args.shell}"
        webview.create_window(args.title, url, width=1000, height=700)
        webview.start()
    finally:
        # Try graceful shutdown first.
        if proc.poll() is None:
            try:
                proc.send_signal(signal.SIGTERM)
            except Exception:
                pass
            try:
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass


if __name__ == "__main__":
    main()

