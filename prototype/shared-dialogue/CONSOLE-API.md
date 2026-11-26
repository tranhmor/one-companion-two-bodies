# 动作控制接口

## 8767 实时通话动作（2026-11-20）

在新版动作控制页选择 Agent，建立场次后，在需要的身体卡片点击「允许通话动作」。下方的「精选动作／所有动作」只切换目录显示，各身体分别选择。现有七项为精选，未映射项显示为未接入。

通话使用 OM1 的观察、动作选择与执行器架构，在现有 Python 服务中运行。千问负责实时语音。允许动作后，本轮转写和最近十二条消息交给本机配置的 DeepSeek，返回一个目录动作或空列表。工作台使用 OM1 上游的 `CortexOutputModel` 校验模型输出，再核对当前身体的动作目录。只有当前身体对应的回复正在输出时才派发一次，旧轮次和来迟的动作会丢弃。[OM1 Go2 模式](https://github.com/OpenMind/OM1/blob/main/config/unitree_go2_modes.json5) · [上游输出模型](https://github.com/OpenMind/OM1/blob/0877478452cf3869587cff4002529247cbf0fd90/src/llm/output_model.py) · [MIT 许可证](woz/OM1-LICENSE.txt)

通过已认证的 `POST /api/workshop/motion` 发送 `{"action":"call_permission","body":"go2","enabled":true}` 可授权当前或即将开始的通话。再次点击可撤回，挂断、停止或交还人工控制也会收回。实机 Go2 每次发动作前检查站姿，动作后等遥测恢复稳定。结果不明时保留待核对状态。独立的 WoZ 人工动作继续使用单次许可。两张卡片的通话许可与最近决策可从 `GET /api/workshop/console` 读取。

2026-11-17。团队讨论的优先级：先打通一个终端控制两台机器的语音和动作；Agent 自动选动作优先级较低，WoZ 不要求 Agent 自主选择。

动作控制页和后续接入的 Agent 共用这组接口。工作台根据当前控制方、设备状态和现场许可判断能否派发动作。实机测试见 [REAL-MACHINE-TEST.md](REAL-MACHINE-TEST.md)。

## 访问

- 工作台只监听本机 `127.0.0.1`（默认端口 8766）。
- 每次启动会生成访问令牌，也就是启动窗口打印的地址里 `#` 后面那串。
- 每个请求都要带请求头 `X-WOZ-Token: <令牌>`。

## 动作控制模式：Agent / WoZ（2026-11-18）

动作由谁触发，由 `motion.control` 决定，与对话模式（`mode`）无关，切换不会挂断实时通话：

- `"agent"`（默认）：动作控制接口只接受 `actor: "agent"` 的动作请求。Mac 面板的手动动作与含动作编排需要切换到 WoZ。人工仍可说话和运行纯语音编排。
- `"woz"`：动作控制接口接受操作者的动作请求。Agent 的动作请求会被拒绝。

**2026-11-25 工作坊模式（默认）**：`motion.agent_allowed=false`，`control` 固定为 `woz`；切到 `agent` 或设置 `call_permission` 会被拒绝（“Agent 自主选择动作已冻结”）。`run.py --agent-motion` 恢复下面的行为。

通过 `POST /api/workshop/motion` 发送 `{"action": "control", "mode": "agent"}` 或选择 `woz`。工作台记录 `motion_control` 事件。动作或编排运行期间，请先停止或等它完成。两种模式都可以停止、设置许可和确认 Go2 动作。`last_action` 记录最近一次发到设备或开始预演的动作。Agent 自动选动作尚未接入。

## 读取：`GET /api/workshop/console`

返回两个身体现在的情况，以及每个动作现在能不能做、不能做的原因。Agent 选动作前应先读这里。

```json
{
  "current_body": "reachy",
  "output_mode": "hardware",
  "state": "ready",
  "mode": "model_auto",
  "session": true,
  "live_call": {"active": false, "body": null},
  "motion": {"status": "idle", "busy": false, "control": "agent"},
  "last_action": {"preset": "simple_nod", "body": "reachy", "actor": "operator", "event": "motion_accepted", "utc": "..."},
  "bodies": {
    "reachy": {
      "name": "Mini", "current": true, "ready": true,
      "voice": {"route": "usb", "ready": true, "label": "Mini 机身扬声器（USB：Reachy Mini Audio）"},
      "motion_link": {"kind": "daemon", "ready": true, "label": "Reachy 本机服务已就绪"},
      "permission": {"armed": false},
      "gestures": [
        {"id": "simple_nod", "label": "点头", "meaning": "确认、倾听、赞同", "seconds": 1.82,
         "status": "needs_permission", "reason": "需要现场允许本场 Mini 实机动作"}
      ]
    },
    "go2": {
      "voice": {"route": "speaker", "label": "本机音箱：JBL Go 3"},
      "motion_link": {"kind": "webrtc", "ready": true},
      "permission": {"armed_preset": null, "awaiting_observation": false},
      "gestures": [{"id": "stretch", "label": "伸展身体", "mapping": "official", "sdk": "Stretch",
                    "status": "blocked", "reason": "先切换到 Go2"}]
    }
  }
}
```

（示例有删节。）

`voice.route` 的取值：

| 取值 | 声音从哪里出 |
|---|---|
| `computer` | 电脑排练，声音来自这台电脑 |
| `usb` | Reachy 的 USB 声卡 |
| `daemon` | Reachy 本机服务文件播放（兼容方式） |
| `webrtc` | Go2 机身喇叭 |
| `speaker` | 本机音箱（例如狗背上的蓝牙音箱） |
| `none` | 未连接 |

`gestures[].status` 的取值：

| status | 含义 | 谁能解决 |
|---|---|---|
| `ready` | 现在调用就会执行 | — |
| `needs_permission` | 需要现场许可：Mini 是本场开关；Go2 每个动作都要单独允许一次 | 只能是现场操作者，在页面上给 |
| `blocked` | 暂时不可执行，`reason` 会显示当前身体、链路、动作进度或上一轮动作结果未确认等原因 | 按 `reason` 处理 |
| `unavailable` | 此 Go2 预设没有对应的官方 SDK2 指令 | — |

### Go2 官方动作

| 预设 ID | 界面名称 | SDK2 方法 | 指令 ID |
|---|---|---|---:|
| `stretch` | 伸展身体 | `Stretch` | 1017 |
| `handshake` | 抬前脚摆动 | `Hello` | 1016 |
| `bow` | 刨地 | `Scrape` | 1029 |
| `heart` | 前脚比划 | `Heart` | 1036 |

工作台通过 WebRTC 发送表中的 SDK2 指令 ID，运行时无需导入 SDK2 Python。Go2 动作用一次现场许可触发，许可绑定所选预设。

Go2 精选还有三种原地姿态组合，使用 `BalanceStand`（1002）和 `Euler`（1007）往返并回中。保留原有预设 ID。

| 预设 ID | 界面名称 | 动作 |
|---|---|---|
| `squat` | 前后俯仰 | 机身前后俯仰，形成上下起伏 |
| `sway` | 左右摆身 | 左右侧倾配合同向转体 |
| `twist` | 原地转体 | 机身左右转动后回中 |

三项可在 WoZ 人工中独立触发，也可手动选择与一句语音联动。人工每次授权后执行一次，由现场确认完成与站稳。实时通话的 Agent 动作目录包含七项，在通话动作许可有效时按上下文选择，姿态组合按固定幅度往返并回中。回中后用新的中位角、静止站姿和设备状态读数核对站稳，结果不明确时暂停后续动作并提示现场确认。多步骤编排使用表中的四个官方动作。

## 执行：`POST /api/workshop/console`

```json
{"say": "我们出去走走吧。", "motion": "stretch", "body": "go2", "actor": "agent"}
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `say` | 与 `motion` 至少填一个 | 要说的话，1–500 字。用统一声线，从目标身体说出 |
| `motion` | 同上 | 动作 id，取自 `gestures[].id`。和 `say` 一起给时，动作在这句开始出声时触发 |
| `body` | 否 | `reachy` 或 `go2`，默认当前身体。和当前身体不同时，先切换（停止当前输出，不让模型接着聊），再执行 |
| `actor` | 否 | `operator`（默认）或 `agent`，写入动作记录。带动作的请求须匹配当前动作控制模式。 |
| `allow_go2_once` | 否 | 现场操作者在 WoZ 模式下同意后传 `true`。需要当前身体为 Go2，显式传 `body: "go2"` 和一个表中的预设 ID。工作台在同一次请求中授权并提交动作。 |

返回值：

```json
{"ok": true, "body": "go2", "switched": true, "request_id": "…"}
```

请求校验失败时返回 HTTP 400 和 `{"error": "原因"}`。参数、动作许可和目标身体准备状态会在执行前检查。执行中的故障见动作状态和事件记录。

其他规则：

- 说固定话术或由这个接口切换身体时，会挂断正在进行的实时通话。在当前身体单独执行动作时，可继续通话。
- 说出的话写入同一份共享记忆，来源标为 `woz` 或 `agent`，不会调用对话模型。

## 始终由现场的人负责

- **动作许可**由操作者授予。Mini 使用“允许本场 Mini 实机动作”开关。Go2 可以在“检查与许可”选定预设并授予单次许可，WoZ 下也可以通过按钮为本次请求授权。Agent 使用现场操作者已授予的许可。
- **Go2 本次结果**由操作者在独立动作、独立“说 + 动”或编排发出动作后异常停止时核对。操作者记录本次是否观察到动作完整和已站稳。显示“动作结果未确认”时，工作台拒绝新的动作请求。
- **停止**：页面顶部“⏹ 停止全部输出”，或 `POST /api/workshop/command {"action": "stop"}`。它停止语音和工作台发出的动作，但**不能**中断 Go2 正在执行的内置动作，需要时用遥控器。

## 已有、可配合使用的接口

| 请求 | 作用 |
|---|---|
| `POST /api/workshop/command {"action": "switch", "body": "go2", "continue": true}` | 切换身体，并让对话模型用共享记忆接着说一句 |
| `POST /api/workshop/command {"action": "input", "text": "…"}` | 记一条用户输入并让模型回复（可加 `"motion_preset"`，在回复出声时做动作） |
| `POST /api/workshop/command {"action": "stop"}` | 停止全部输出 |
| `GET /api/workshop/state` | 对话记录、当前身体、设备状态、最近事件 |
| `POST /api/workshop/motion {"action": "run", "steps": [...]}` | 运行编排片段 |

实机编排可在任意位置包含一个表中的 Go2 动作，支持 `go2_move` 和 Go2 的 `move_say`。开始前，现场操作者须为编排中的预设授予单次许可。工作台收到成功回执，并根据遥测检测到动作发生后恢复稳定站立，就自动进入下一步，记录 `go2_sequence_settled`。回执失败或站稳状态无法确认时，工作台停止剩余步骤，现场操作者可在“动作控制”记录实际结果。重新运行需要重新许可。

## 用 curl 试

```bash
TOKEN=启动窗口地址里#后面那串
curl -s -H "X-WOZ-Token: $TOKEN" http://127.0.0.1:8766/api/workshop/console | python3 -m json.tool
```

```bash
curl -s -X POST -H "X-WOZ-Token: $TOKEN" -H "Content-Type: application/json" -d '{"say":"你好，我在听。","motion":"simple_nod","actor":"agent"}' http://127.0.0.1:8766/api/workshop/console
```

## 以后接 Agent 时的建议（尚未实现）

给 Agent 的工具可以一一对应到上面的接口：

| 工具 | 对应接口 |
|---|---|
| `look()` | `GET /api/workshop/console` |
| `say(text, motion=None, body=None)` | `POST /api/workshop/console` |
| `move(motion, body=None)` | `POST /api/workshop/console` |
| `switch_body(body, continue_dialogue)` | `POST /api/workshop/command`，`action: "switch"` |
| `stop()` | `POST /api/workshop/command`，`action: "stop"` |

几条约束：

- Agent 每次决定前先 `look()`，只从 `status` 为 `ready` 的动作里选。
- 遇到 `needs_permission` 时请现场操作者处理，而不是重试。
- 当前对话模型已有一个“同时生成回复和动作”的草稿方法 `Providers.generate_with_motion`，尚未接入。是否由 Agent 自动选动作，由团队另行决定。

## 编排设计接口（2026-11-24）

参与者在“编排设计”里保存的方案也可以通过接口读取和执行。说明见 [STUDIO.md](STUDIO.md)。

| 请求 | 作用 |
|---|---|
| `GET /api/workshop/studio` | 动作目录（中性名称、可调范围、声音）、小组、作品库（全部版本），以及机器人执行状态；加 `?part=status` 只取状态 |
| `POST /api/workshop/studio {"action":"save","design":{…},"design_id":"…","note":"…"}` | 保存为新版本 |
| `POST /api/workshop/studio {"action":"run","body":"reachy","design_id":"…","version":2,"permit":true}` | 在当前身体上执行某个版本的一端；`permit` 表示研究人员已确认现场安全 |
| `POST /api/workshop/studio {"action":"stop"}` | 停止正在执行的表达 |
| `GET /api/workshop/studio/export?format=csv` | 导出方案与演绎记录（也可用 `json`） |

约束与 `/console` 相同：

- 实机执行必须先由现场的人确认；
- Go2 每一步都要读到站稳才继续；
- 停止总是优先。
