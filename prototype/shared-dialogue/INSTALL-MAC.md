# macOS 安装与启动

Mac 启动器打开带实时通话和按键录音的面板。Windows 启动器进入原工作台。

## 1. 建立 Python 环境（Python 3.10）

```bash
cd prototype/woz-audio
python3.10 -m venv .venv
.venv/bin/pip install --no-deps -r requirements-lock-macos-py310.txt
.venv/bin/pip install pydantic==2.10.6
```

锁定版本与 `requirements-lock-windows-py310.txt` 一致，只少了 PyAudio：机器狗驱动声明了它，但本项目实际导入的模块没有用到；`sounddevice` 自带 macOS 的 PortAudio，不需要 Homebrew。

## 2. 启动

在项目根目录运行 `zsh prototype/shared-dialogue/start-mac.command`。浏览器会打开带访问令牌的地址（`http://127.0.0.1:8766/#…`）。手动打开时请复制终端打印的完整地址。

已有 Python 3.10 环境时，可以用 `VENV=/环境的绝对路径 zsh prototype/shared-dialogue/start-mac.command` 复用。

运行数据默认在 `~/.local/state/one-companion-two-bodies/woz-audio`，API Key 只保存在这里，不进项目。

连机器人之前，先在仓库根目录运行一次只读检查。它不运动、不发声、不显示密钥：

```bash
prototype/woz-audio/.venv/bin/python prototype/shared-dialogue/tools/check_setup.py
```

想先熟悉界面，可以运行排练台（端口 8767）。它不连机器人、不联网、不花钱：

```bash
prototype/woz-audio/.venv/bin/python prototype/shared-dialogue/tools/dev_rig.py
```

实机测试按 [REAL-MACHINE-TEST.md](REAL-MACHINE-TEST.md) 的顺序做。

## 3. 连接设备（待实机验证）

- **Reachy Mini Lite**：接电源适配器和 USB，打开 macOS 版 Reachy Mini Control（官方下载页 hf.co/reachy-mini）。工作台 Reachy 地址保持 `http://127.0.0.1:8000`。macOS 上声音输出走 Core Audio；代码会自动选名称含 “Reachy Mini Audio” 的设备。
- **Go2 有线**：USB 网卡接网线，在“系统设置 → 网络 → 该网卡 → 详细信息 → TCP/IP”手动设为 `192.168.123.50`、子网掩码 `255.255.255.0`、路由器留空。工作台选“网线”，地址 `192.168.123.161`。
- **Go2 无线 · AP 热点（不需要网卡转接头；任何电脑上都还没验证过）**：机器狗处于 AP 模式时，在 Mac 的 Wi-Fi 列表里连接它的热点（热点名称和密码按设备已有配置，向保管人确认）。工作台选“AP 热点”，地址会自动变成 `192.168.12.1`。连上热点后 Mac 没有互联网：DeepSeek、千问和晓晓都用不了，只有已缓存的语音能播。语音按“完全相同的文字 + 同一声线”缓存，所以要先在有网时用电脑排练把要说的句子各播一遍，连上热点后输入一字不差的同一句。
- **Go2 无线 · 同一局域网（STA）**：狗和 Mac 连同一个允许设备互访的 Wi-Fi（例如手机热点；校园网通常会隔离设备），电脑仍可上网。需要用绑定账号的宇树 App 设置狗的 Wi-Fi，并查到狗在该网络里的 IP，填进工作台。
- **Go2 声音走蓝牙音箱、动作仍由工作台发**（2026-11-17 新增，待实机验证）：
  1. Mac 先连好狗背上的音箱。
  2. 设备页 Go2 选“本机音箱”，点“读取本机输出设备”并选中音箱。
  3. 勾选“同时连接机器狗以发送动作（声音仍走音箱）”，按上面的网线、AP 或 STA 方式填地址后连接。
  4. 这条链路只发动作，不播声音。不勾选时和以前一样：不连接狗，动作用手柄。
- 同一台机器同一时间只能被一个控制端连接：Windows 工作台、手机 App 实时连接都要先断开。
- 连接 Go2 失败并提示“本机没有与 … 同网段的网卡”：Mac 当前只经由 VPN／TUN 到达那个地址。请按提示设置有线网卡，或连上狗的热点／同一 Wi-Fi。

### 判断机器狗现在是 AP 还是 STA，并找到它

1. 狗开机后等一两分钟，看 Mac 的 Wi-Fi 列表。新出现一个狗的热点（可在狗开机前后对比列表）→ AP 模式；没有 → 可能是 STA，也可能 Wi-Fi 没开。
2. 怀疑是 STA 时，把 Mac 连到狗可能连着的那个 Wi-Fi（如实验室路由器），在仓库根目录运行：

   ```bash
   prototype/woz-audio/.venv/bin/python -I prototype/shared-dialogue/tools/find_go2.py
   ```

   它只发送驱动自带的查找广播并列出回复的序列号和 IP，不连接、不控制机器狗。找到后在工作台选“同一局域网”填该 IP。没找到不能证明狗不在：网络可能屏蔽组播。驱动原版查找命令在开着 VPN／TUN 时会报 “No route to host”，本脚本改为从每张真实网卡发送，已在开着 TUN 的 Mac 上用模拟回复验证解析，尚未对真机验证。
3. 网线连上后，启动工作台的终端窗口若出现 `Robot Connection Mode: 📡 STA-L`，按驱动代码的判断，表示狗的 Wi-Fi 正连着某个网络；不出现这一行则可能是 AP 或未联网。它不会告诉你是哪个网络。

## 4. 实时通话（Mac 实验功能）

对话页顶部可在“⚡ 实时通话”和“🎙 按键录音”之间切换，默认是实时通话。

1. 在“模型”页填写百炼 API Key。工作台优先使用本机已保存的实时通话地址，其次读取 `DASHSCOPE_REALTIME_URL`，最后沿用原版的北京公共地址。原配置已能通话时可以继续使用。如果百炼要求专属地址，从同一地域、同一业务空间复制 API Host，在“实时通话地址”填 `wss://<API Host>/api-ws/v1/realtime`。程序会根据“实时模型”一栏追加模型名。默认模型是 `qwen3.8-omni-flash-realtime`，音色留空会按模型选用 Tina 或 Cherry。[百炼 WebSocket 接入说明](https://help.aliyun.com/zh/model-studio/omni-realtime-websocket-access)
2. 建立场次、选好身体后点“开始通话”，浏览器会请求麦克风权限。开口就说，停顿约 0.6 秒（可调 400–1200 ms）自动回复。
3. 电脑排练从 Mac 的系统默认输出播放。选择“机器人机身”时，回复送到当前身体。Reachy 需选“指定 Reachy USB 声卡”，Go2 可用网线或“本机音箱”。展开“动作上下文”可查看当前身体的动作清单和许可。实时通话开始和切换身体时，模型收到对应身体的动作能力说明。需要手动操作机器人时，在“动作控制”页选择“WoZ 人工”。
4. 通话期间，工作台会将麦克风音频发往百炼。默认在机器人播报时暂停发送，以减少回声；打开“允许打断”后，播报时也继续发送音频。
5. 停止全部输出、暂停、WoZ 接管、改输出方式、新场次都会挂断通话；“只停止语音”或“打断这句”只停当前这句。
6. 转写和回复共用工作台的对话记录。切换身体时，工作台停止原输出并用共享记忆接续新的百炼会话，短暂接通后可以继续说话。实时回复由 Qwen-Omni 生成和配音；按键录音仍走千问识别、DeepSeek 和所选 TTS。
7. 更正或删除输入会结束当前通话。重新开始通话时，工作台使用更新后的对话记录。

## 已知差异

- 实时语音用本地模拟百炼服务验证。真实 Key、现场麦克风、机身听音和切换后的回声表现仍需实测。Windows 入口测试需在 Windows 的固定环境中运行。
- 旧版控制台的系统语音（PowerShell）和 Kokoro 安装脚本只适用于 Windows；新版工作台使用晓晓或千问，不受影响。
