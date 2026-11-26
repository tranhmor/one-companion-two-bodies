#!/usr/bin/env python3
import argparse
import logging
import os
from pathlib import Path
import secrets
import socket
import sys
import webbrowser

from aiohttp import web
from woz.workshop_server import create_workshop_app, is_lan_address


def main():
    # The fixed driver prints Unicode status symbols on Windows consoles.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="One Companion Two Bodies · 双身体共享对话原型")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--lan-open", action="store_true", help="Allow local network access without a token.")
    parser.add_argument("--mac-panel", action="store_true", help="（已无作用：控制面板是唯一界面，保留以兼容旧启动器）")
    parser.add_argument("--agent-motion", action="store_true",
                        help="恢复实时通话中由 Agent 自主选择动作（工作坊模式默认冻结）")
    parser.add_argument("--mode", choices=("workshop",), default="workshop")
    default_data = (Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) /
                    "OneCompanionTwoBodies/woz-audio" if sys.platform == "win32" else
                    Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) /
                    "one-companion-two-bodies/woz-audio")
    parser.add_argument("--data-dir", type=Path, default=default_data,
                        help="本机日志与语音缓存目录，默认保存在个人应用数据目录")
    args = parser.parse_args()
    if args.port is None:
        args.port = 8766 if args.mode == "workshop" else 8765
    token = None if args.lan_open else secrets.token_urlsafe(32)
    url = f"http://127.0.0.1:{args.port}/"
    if token is not None:
        url += f"#{token}"
    logging.basicConfig(level=logging.ERROR)
    app = create_workshop_app(Path(__file__).resolve().parent, token, data_dir=args.data_dir,
                              agent_motion=args.agent_motion)

    def ready(_message):
        print("\n共享对话工作台：" + url, flush=True)
        print("保留此窗口。按 Ctrl+C 退出并停止语音。", flush=True)
        print("本机数据：" + str(args.data_dir), flush=True)
        if args.lan_open:
            try:
                addresses = {item[4][0] for item in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
            except OSError:
                addresses = set()
            for address in sorted(addresses):
                if address != "127.0.0.1" and is_lan_address(address):
                    print(f"局域网地址：http://{address}:{args.port}/", flush=True)
        if not args.no_browser:
            webbrowser.open(url)

    host = "0.0.0.0" if args.lan_open else "127.0.0.1"
    web.run_app(app, host=host, port=args.port, access_log=None, print=ready)


if __name__ == "__main__":
    main()
