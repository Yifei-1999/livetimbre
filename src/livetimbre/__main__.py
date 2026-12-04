"""Open the local LiveTimbre window."""

from __future__ import annotations

import argparse
import os
import subprocess
import webbrowser
from pathlib import Path


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="本地实时音色")
    parser.add_argument("--port", type=int, default=8731)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--self-test", action="store_true", help="跑算法和音色文件测试")
    args = parser.parse_args(argv)
    if args.self_test:
        raise SystemExit(_self_test())
    from livetimbre.server import AppServer

    server = AppServer(port=args.port)
    url = f"http://127.0.0.1:{args.port}"
    print(f"LiveTimbre 正在运行：{url}", flush=True)
    print("关闭这个窗口即停止。声音只在本机处理。", flush=True)
    if not args.no_browser:
        _open_window(url)
    server.serve()


def _self_test() -> int:
    import unittest

    root = Path(__file__).resolve().parents[2]
    suite = unittest.defaultTestLoader.discover(str(root / "tests"))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


def _open_window(url: str) -> None:
    for key in ("PROGRAMFILES", "PROGRAMFILES(X86)"):
        root = os.environ.get(key)
        if not root:
            continue
        edge = Path(root) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        if edge.exists():
            subprocess.Popen(
                [str(edge), f"--app={url}", "--window-size=1180,780"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
    webbrowser.open(url)


if __name__ == "__main__":
    main()
