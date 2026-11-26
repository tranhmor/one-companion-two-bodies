#!/usr/bin/env python3
"""Read-only pre-flight check for the one-console workbench (全盘控制) on this computer.

Run it before connecting robots, and paste its output into the test notes:

    cd prototype/shared-dialogue
    ../woz-audio/.venv/bin/python tools/check_setup.py                 # defaults
    ../woz-audio/.venv/bin/python tools/check_setup.py --go2-ip 192.168.1.20 --go2-network sta

It never moves a robot, never plays a sound, never sends audio or gesture requests and
never prints API keys. It only reads: installed packages, the audio device list, the
Reachy control service status, which local network card would reach the dog, whether the
dog's signalling port answers a TCP connection, and the workbench's saved settings.
"""
import argparse
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import platform
import socket
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OK, WARN, BAD = "✅", "⚠️ ", "❌"
problems = []


def line(mark, text, hint=None):
    print(" ", mark, text)
    if hint:
        print("      →", hint)
    if mark == BAD:
        problems.append(text)


def section(title):
    print("\n" + title)


def default_data_dir():
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "OneCompanionTwoBodies/woz-audio"
    return Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "one-companion-two-bodies/woz-audio"


def check_python():
    section("1. Python 与依赖")
    version = ".".join(map(str, sys.version_info[:3]))
    mark = OK if sys.version_info[:2] == (3, 10) else WARN
    line(mark, "Python " + version + "（" + platform.system() + " " + platform.machine() + "）",
         None if mark == OK else "团队锁定的是 Python 3.10；其他版本未逐项验证")
    needed = {"aiohttp": "工作台服务", "av": "音频解码", "sounddevice": "Reachy USB／本机音箱输出",
              "aiortc": "Go2 WebRTC", "unitree_webrtc_connect": "Go2 驱动（声音与动作链路）",
              "edge_tts": "晓晓语音", "ifaddr": "选择连接机器狗的网卡"}
    for module, purpose in needed.items():
        if importlib.util.find_spec(module):
            line(OK, module + " · " + purpose)
        else:
            line(BAD, module + " 未安装 · " + purpose, "按 INSTALL-MAC.md 用锁定文件安装依赖")


def check_audio():
    section("2. 声音输出设备（只读列表，不发声）")
    try:
        import sounddevice as sd
    except Exception as exc:  # noqa: BLE001 - report any import problem
        line(BAD, "无法读取声音设备：" + type(exc).__name__)
        return
    from woz.local_speaker import output_names
    from woz.reachy_usb import select_reachy_output
    try:
        names = output_names(sd)
        line(OK, "其他输出设备 " + str(len(names)) + " 个：" + "、".join(names[:8]) + ("…" if len(names) > 8 else ""))
    except Exception as exc:  # noqa: BLE001
        line(WARN, "读取输出设备失败：" + str(exc))
    try:
        device = select_reachy_output(sd)
        line(OK, "找到 Reachy USB 扬声器：" + device["name"] + "（" + device["hostapi"] + "，"
             + str(device["channels"]) + " 声道）")
    except ValueError as exc:
        line(WARN, str(exc), "Mini 接上电源和 USB 后再运行一次；没接 Mini 时可忽略")
    try:
        default = sd.query_devices(kind="output")["name"]
        if "reachy mini audio" in str(default).lower():
            line(WARN, "系统默认输出现在是 Reachy（" + default + "）",
                 "电脑排练会拒绝从 Reachy 出声；要让 Mini 出声请在设备页连接 Reachy 并选“机器人机身”")
        else:
            line(OK, "系统默认输出：" + str(default) + "（电脑排练和实时通话排练从这里出声）")
    except Exception:  # noqa: BLE001
        line(WARN, "读不到系统默认输出设备")


async def check_reachy(url):
    section("3. Reachy 本机控制服务（只读状态，不运动）")
    import aiohttp

    async def get(route):
        async with aiohttp.ClientSession(trust_env=False, timeout=aiohttp.ClientTimeout(total=3)) as client:
            async with client.get(url + "/api/" + route) as response:
                if response.status != 200:
                    raise ValueError("HTTP " + str(response.status))
                return await response.json()
    try:
        status = await get("daemon/status")
    except Exception as exc:  # noqa: BLE001
        line(WARN, "连不上 " + url + "（" + type(exc).__name__ + "）",
             "打开 Reachy Mini Control 并连接 Mini 后再运行；没接 Mini 时可忽略")
        return
    version = status.get("version", "?")
    if status.get("state") != "running" or status.get("error"):
        line(BAD, "服务版本 " + str(version) + "，状态 " + str(status.get("state")), "在 Control 中连接机器人")
    elif status.get("simulation_enabled") or status.get("mockup_sim_enabled"):
        line(BAD, "服务处于模拟模式：动作请求会被工作台拒绝", "在 Control 中改为连接真机")
    else:
        line(OK, "服务运行中（版本 " + str(version) + "，实机后端）")
    try:
        media = await get("media/status")
        mark = OK if media.get("available") else WARN
        line(mark, "媒体服务：" + json.dumps(media, ensure_ascii=False),
             None if mark == OK else "只影响“本机服务文件播放”；推荐的 USB 声卡方式不依赖它")
    except Exception as exc:  # noqa: BLE001
        line(WARN, "读不到媒体状态：" + type(exc).__name__)
    try:
        running = await get("move/running")
        line(OK if not running else WARN, "正在运行的动作任务：" + str(len(running)) + " 个",
             None if not running else "先在 Control 中结束其他动作，工作台不会擅自停止别人的任务")
    except Exception as exc:  # noqa: BLE001
        line(WARN, "读不到动作任务：" + type(exc).__name__)


def check_go2(network, ip):
    section("4. Go2 网络（只读：选网卡 + 一次 TCP 握手，不发任何指令）")
    from woz.network import connection_profile, routed_local_ipv4
    try:
        network, ip = connection_profile(network, ip)
    except ValueError as exc:
        line(BAD, str(exc))
        return
    from woz.go2_link import direct_lan
    direct = direct_lan(ip)
    hints = {"wired": "USB 网卡手动设为 192.168.123.50 / 255.255.255.0，路由器留空（见 INSTALL-MAC.md）",
             "ap": "先让电脑连上机器狗自己的 Wi-Fi 热点",
             "sta": "电脑和机器狗要连同一个允许设备互访的 Wi-Fi（如手机热点）；用 tools/find_go2.py 查狗的 IP"}
    if not direct:
        try:
            via = routed_local_ipv4(ip)
        except Exception:  # noqa: BLE001
            via = "无"
        # Through a VPN/TUN a TCP handshake can "succeed" without any dog, so do not test it.
        line(WARN, "本机没有与 " + ip + " 同网段的网卡（现在会经由 " + via + "，可能是 VPN／TUN）；跳过端口测试",
             hints[network] + "；没接 Go2 时可忽略")
        return
    if len(direct) > 1:
        line(WARN, "有多块网卡都在机器狗网段：" + "、".join(n + " " + a for n, a, _ in direct),
             "只保留本轮使用的那块，工作台会拒绝有歧义的网卡")
    name, local, prefix = direct[0]
    line(OK, "网卡 " + name + " 的 " + local + "/" + str(prefix) + " 与机器狗 " + ip + "（" + network + "）同网段")
    try:
        with socket.create_connection((ip, 9991), timeout=2):
            line(OK, "机器狗信令端口 " + ip + ":9991 有响应")
    except OSError as exc:
        line(WARN, "机器狗信令端口 " + ip + ":9991 无响应（" + type(exc).__name__ + "）",
             "确认狗已开机、网络方式和 IP 正确；没接 Go2 时可忽略")


def check_workbench(data_dir):
    section("5. 工作台本机设置（不显示密钥）")
    runtime = Path(data_dir) / "workshop"
    if not runtime.exists():
        line(WARN, "还没有本机数据目录 " + str(runtime), "第一次启动工作台后会自动建立")
        return
    providers = runtime / "providers.private.json"
    try:
        cfg = json.loads(providers.read_text(encoding="utf-8")) if providers.exists() else {}
        for key, label in (("deepseek_key", "DeepSeek"), ("qwen_key", "千问／百炼（识别、千问语音、实时通话）")):
            line(OK if cfg.get(key) else WARN, label + " 密钥：" + ("已配置" if cfg.get(key) else "未配置"))
    except (OSError, ValueError):
        line(WARN, "模型配置文件无法读取")
    devices = runtime / "devices.private.json"
    try:
        saved = json.loads(devices.read_text(encoding="utf-8")) if devices.exists() else {}
        reachy, go2 = saved.get("reachy", {}), saved.get("go2", {})
        if reachy:
            line(OK, "Reachy：" + str(reachy.get("audio_path")) + "，服务 " + str(reachy.get("url")))
        if go2:
            route = "本机音箱 " + str(go2.get("speaker")) if go2.get("audio_path") == "speaker" else "机身喇叭（WebRTC）"
            link = "；动作链路：" + ("连接" if go2.get("audio_path") != "speaker" or go2.get("motion_link") else "不连接（只能用手柄）")
            line(OK, "Go2：声音走" + route + "，" + str(go2.get("network")) + " " + str(go2.get("ip")) + link)
        if not saved:
            line(WARN, "还没有保存过设备参数", "在工作台“设备”页连接一次后会保存")
    except (OSError, ValueError):
        line(WARN, "设备配置文件无法读取")
    for port, name in ((8766, "共享对话工作台"), (8765, "旧版 Go2 语音控制台")):
        with socket.socket() as probe:
            probe.settimeout(0.3)
            busy = probe.connect_ex(("127.0.0.1", port)) == 0
        if busy:
            line(WARN if port == 8765 else OK, name + " 正在运行（端口 " + str(port) + "）",
                 "不要让旧控制台和新工作台同时连接同一只 Go2" if port == 8765 else None)


def main():
    parser = argparse.ArgumentParser(description="全盘控制工作台：只读的本机检查")
    parser.add_argument("--reachy-url", default="http://127.0.0.1:8000")
    parser.add_argument("--go2-network", choices=("wired", "ap", "sta"), default="wired")
    parser.add_argument("--go2-ip", default="")
    parser.add_argument("--data-dir", type=Path, default=default_data_dir())
    args = parser.parse_args()
    print("全盘控制 · 本机检查（只读，不运动、不发声）")
    check_python()
    check_audio()
    asyncio.run(check_reachy(args.reachy_url.rstrip("/")))
    check_go2(args.go2_network, args.go2_ip)
    check_workbench(args.data_dir)
    print("\n结论：" + ("没有发现阻断问题。没接的设备显示 ⚠️ 属正常。" if not problems
                      else "有 " + str(len(problems)) + " 项需要先处理：" + "；".join(problems)))


if __name__ == "__main__":
    main()
