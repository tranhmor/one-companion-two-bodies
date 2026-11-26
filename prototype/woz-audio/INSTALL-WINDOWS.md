# 新电脑复现（Windows）

此包包含源码，不包含已经安装的 Python 环境或模型。当前验证平台为 Windows、Python 3.10.6、本地 Kokoro 自然中文及旧 Microsoft Huihui Desktop 声音；其他电脑需要重新验收。已有开发电脑直接用 start-windows.cmd，不必重复安装。

## 推荐的一键完整安装

双击 `setup-natural-windows.cmd`（`setup-go2-windows.cmd` 是同一完整安装入口），会创建 `.venv-hardware`、安装锁文件依赖并下载／校验本地自然中文模型。只在安装时需要互联网；之后 AP 热点与临时文字合成都可离线运行。模型不包含在源码包内，约 140 MB 下载，安装程序保留模型自带许可证。失败时保留提示检查，不自动切换语音引擎。

## 手动按已验证依赖安装

安装 Python 3.10（64 位）与 Git 后，在本文件所在目录打开终端，执行：

```powershell
py -3.10 -m venv .venv-hardware
.venv-hardware/Scripts/python.exe -m pip install --no-cache-dir --index-url https://pypi.org/simple -r requirements-lock-windows-py310.txt
.venv-hardware/Scripts/python.exe -m pip check
.venv-hardware/Scripts/python.exe -X utf8 tools/setup_natural_voice.py
```

锁文件包含固定版本与 Go2 社区驱动的固定提交。安装需要连接 PyPI 和 GitHub；不要把设备密码、访问令牌或密钥写入命令、源码或配置。若防护软件出现告警，保留详情并核查；本项目不要求关闭防护、恢复隔离文件或添加白名单。历史依赖核对记录随交接文档附带，不是整套环境的安全认证。

## 验收与启动

联网中文「晓晓／云希／晓伊」已包含在锁文件中；联网才能生成新文字，已缓存话术可离线播放。声音列表与界面会明确标注联网。使用 start-windows.cmd 会经 tools/windows_runtime.py 启动实际解释器并保留本项目依赖，适配本轮虚拟网卡并存时的实测启动方式；不改变系统代理或网卡设置。

```powershell
.venv-hardware/Scripts/python.exe -X utf8 -m unittest discover -s tests -v
```

在正常用户终端运行；本地自然中文使用已安装模型，旧系统声线才依赖 Windows 语音包。双击 start-windows.cmd，保留启动窗口。程序只监听本机，使用启动窗口给出的完整地址。

默认 Go2 / AP / 192.168.12.1 用于连接机器狗热点；必须先在电脑 Wi-Fi 连接该热点。网线配置单独预填 192.168.123.161，是已测设备的有线设置，不代表无线 IP。确认电脑已连接所选无线／有线网络，连接后开始 TEST 场次并切到“步行”，确认播放区声源为机器狗后再试听。

共享对话工作台的入口见[项目说明](../../README.md)。不通过拷贝旧虚拟环境复现，也不要把运行日志、参与者信息、音频缓存或上传录音提交到源码仓库。
