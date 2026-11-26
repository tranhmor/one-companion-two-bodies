# One Companion Two Bodies

双身体社交机器人原型。一个伙伴可以在桌面机器人 **Reachy Mini** 和四足机器人 **Unitree Go2** 之间手动切换，同时延续同一段对话。工作台可分别为两个身体编排动作、姿态、停顿和声音，再把编排放回共享对话中试播。

## 启动

- **macOS** · 使用 Python 3.10 按[安装说明](prototype/shared-dialogue/INSTALL-MAC.md)建立环境，然后运行 `zsh prototype/shared-dialogue/start-mac.command`。
- **Windows** · 按[安装说明](prototype/woz-audio/INSTALL-WINDOWS.md)准备 Python 3.10 环境，然后双击 `prototype/shared-dialogue/start-windows.cmd`。
- **无硬件排练** · 用同一个 Python 环境执行 `prototype/shared-dialogue/tools/dev_rig.py`。排练台用预设回复和虚拟设备模拟对话切换与动作。

用终端打印的完整地址打开工作台。工作台默认在本机运行，先进入电脑排练模式。真实对话和语音服务可在工作台中配置；所需 API Key 存在本机的数据目录。

## 代码

| 目录 | 内容 |
| --- | --- |
| `prototype/shared-dialogue/` | 共享对话、实时语音、设备切换、动作编排和作品库 |
| `prototype/woz-audio/` | 旧版人工语音控制台，以及新版复用的音频、语音和 Go2 传输模块 |

- [编排设计与情境演绎](prototype/shared-dialogue/STUDIO.md)
- [动作控制接口](prototype/shared-dialogue/CONSOLE-API.md)
- [实机检查清单](prototype/shared-dialogue/REAL-MACHINE-TEST.md)
