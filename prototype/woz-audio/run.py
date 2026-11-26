#!/usr/bin/env python3
import argparse
import logging
import os
from pathlib import Path
import secrets
import sys
import webbrowser

from aiohttp import web
from woz.server import create_app


def main():
    # The fixed driver prints Unicode status symbols on Windows consoles.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="One Companion Two Bodies · 本地 WOZ 语音控制台")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--mode", choices=("legacy", "workshop"), default="legacy")
    default_data = (Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) /
                    "OneCompanionTwoBodies/woz-audio" if sys.platform == "win32" else
                    Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) /
                    "one-companion-two-bodies/woz-audio")
    parser.add_argument("--data-dir", type=Path, default=default_data,
                        help="本机日志与语音缓存目录，默认保存在个人应用数据目录")
    args = parser.parse_args()
    if args.port is None:
        args.port = 8766 if args.mode == "workshop" else 8765
    token = secrets.token_urlsafe(32)
    url = f"http://127.0.0.1:{args.port}/#{token}"
    logging.basicConfig(level=logging.ERROR)
    if args.mode == "workshop":
        from woz.workshop_server import create_workshop_app
        app = create_workshop_app(Path(__file__).resolve().parent.parent / "shared-dialogue", token, data_dir=args.data_dir)
    else:
        app = create_app(Path(__file__).resolve().parent, token, data_dir=args.data_dir)

    async def ready(application):
        print("\nWOZ 控制台：" + url, flush=True)
        print("保留此窗口。按 Ctrl+C 退出并停止语音。", flush=True)
        print("本机数据：" + str(args.data_dir), flush=True)
        if not args.no_browser:
            webbrowser.open(url)

    app.on_startup.append(ready)
    web.run_app(app, host="127.0.0.1", port=args.port, access_log=None, print=None)


if __name__ == "__main__":
    main()
