"use strict";
const token = location.hash.slice(1) || sessionStorage.getItem("woz-token") || "";
sessionStorage.setItem("woz-token", token);
history.replaceState(null, "", location.pathname);
const $ = id => document.getElementById(id);
let state = {}, config = {}, uploaded = null, holding = false, micGeneration = 0;
let eventSeq = -1;
let volumeDirty = false, volumePending = false;
let connectionHint = false;
let previewBusy = false;
let previewPlayer = null, previewUrl = null, previewAbort = null, previewGeneration = 0;
function stopPreview() {
  previewGeneration++;
  if (previewAbort) previewAbort.abort();
  previewAbort = null;
  if (previewPlayer) { previewPlayer.pause(); previewPlayer.src = ""; previewPlayer = null; }
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  previewUrl = null;
  previewBusy = false;
}

function notice(text, error = false, keepConnectionHint = false) {
  if (!keepConnectionHint) connectionHint = false;
  $("notice").textContent = text;
  $("notice").classList.toggle("error", error);
}
async function api(path, options = {}) {
  const response = await fetch(`/api/${path}`, {...options, headers: {
    "X-WOZ-Token": token, ...(options.headers || {})
  }});
  if (!response.ok) {
    let error = "控制台连接失败，请使用启动窗口中的完整地址";
    try { error = (await response.json()).error || error; } catch (_) {}
    throw new Error(error);
  }
  return response;
}
async function action(actionName, data = {}) {
  if (["stop", "start", "connect", "disconnect", "pause", "end"].includes(actionName)) stopPreview();
  try {
    const response = await api("action", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({action: actionName, ...data})});
    await refresh();
    return await response.json();
  } catch (error) { notice(error.message, true); throw error; }
}
function bind(id, fn) {
  $(id).addEventListener("click", () => Promise.resolve().then(fn).catch(error => notice(error.message, true)));
}
function formatTime(seconds) {
  return `${Math.floor(seconds / 60).toString().padStart(2,"0")}:${(seconds % 60).toString().padStart(2,"0")}`;
}
const eventNames = {
  network_route_selected:"已选择直连网络", volume_requested:"正在读取或调整机身音量",
  volume_confirmed:"机身音量已确认", volume_failed:"机身音量操作未确认",
  connection_failed:"连接失败，请检查驱动依赖、网络与密钥", transport_connected:"音频传输已连接",
  logging_failed:"实验记录无法保存，已暂停；请检查磁盘后重开场次",
  transport_disconnected:"输出已断开", output_failed:"输出中断，互动已暂停", speech_failed:"语音生成或读取失败，请检查中文声音与文件",
  speech_requested:"收到发声指令", speech_ready:"音频已准备好", speech_source_started:"音频开始发送",
  speech_source_completed:"音频发送完成", speech_stopped:"语音已停止", speech_preparation_cancelled:"已取消待发送语音",
  stop_requested:"停止指令", session_started:"场次开始", session_ended:"场次结束", condition_started:"条件开始",
  condition_ended:"条件结束", stage_changed:"阶段切换", interaction_paused:"互动暂停", interaction_resumed:"互动恢复",
  memory_approved:"获准记忆已保存", memory_deleted:"记忆已删除", preset_cache_ready:"固定话术预生成完成",
  microphone_started:"实时对讲开始（实验员原声）", operator_marker:"实验员标记", connection_requested:"正在建立音频连接"
};
function render(s) {
  state = s;
  $("dog-volume-controls").hidden = s.mode !== "go2";
  const volumeAvailable = s.mode === "go2" && s.connected && !s.connecting;
  const volumeBusy = volumePending || s.volume_busy;
  for (const id of ["dog-volume", "volume-apply", "volume-read"]) $(id).disabled = !volumeAvailable || volumeBusy;
  $("volume-status").textContent = volumeBusy ? "等待设备确认…" : !volumeAvailable ? "连接 Go2 后可调整" : Number.isInteger(s.dog_volume) ? `设备当前：${s.dog_volume} / 10${s.dog_volume === 0 ? " · 已静音" : ""}` : "尚未读取，请点击读取当前音量";
  if (!volumeDirty && !volumeBusy && Number.isInteger(s.dog_volume)) {
    $("dog-volume").value = s.dog_volume;
    $("volume-choice").textContent = s.dog_volume;
  }
  $("connection").textContent = s.connecting ? "正在连接…" : s.connected ? "传输在线" : "未连接";
  $("connection").classList.toggle("live", s.connected);
  if (connectionHint) {
    if (s.connecting) notice("正在连接输出，请稍候…", false, true);
    else if (s.connected) {
      const name = s.mode === "go2" ? "机器狗" : s.mode === "local" ? "本机扬声器" : "离线测试输出";
      notice(`${name}已连接。${s.session ? "可继续当前测试场次。" : "点击“开始场次”启用播放；测试机器狗时再切到“步行”阶段。"}`, false, true);
    } else notice("输出未连接，请检查网络与设备后重试。", true, true);
  }
  $("speech-status").textContent = s.paused ? "互动已暂停" : s.preparing ? "准备语音…" : s.speaking ? "正在发送" : "待命";
  $("condition").textContent = s.condition ? `条件 ${s.condition}` : s.session ? "三条件已完成" : "尚未开始";
  $("routine").textContent = s.condition ? (s.routine === "changed" ? "步行惯例改变 · 声音保持相同" : "惯例保留 · 声音保持相同") : "";
  $("timer").textContent = formatTime(s.elapsed_s || 0);
  $("timer").style.color = s.elapsed_s > s.planned_s ? "#b75630" : "";
  const outputNames = {loopback:"本机 WebRTC 接收端（无喇叭）", local:"本机 / 外接扬声器排练", go2:s.target === "dog" ? "Go2 机器狗" : "电脑默认扬声器"};
  $("target").textContent = `当前输出：${outputNames[s.mode]}${s.output_ready ? "" : " · 未就绪"}`;
  $("speech-route").textContent = !s.connected ? "尚未连接输出，请先点击“连接输出”。"
    : !s.condition ? "输出已连接；点击“开始场次”后可播放。机器狗语音在“步行”阶段启用。"
    : s.stage === "questionnaire" ? "问卷阶段 · 语音已禁用。"
    : s.paused ? "互动已暂停；点击“恢复互动”后可播放。"
    : s.mode === "go2" && s.target === "dog" ? "语音发往：机器狗机身喇叭 · 步行阶段。"
    : s.mode === "go2" && ["A", "B"].includes(s.condition) ? "语音发往：电脑默认扬声器。要让机器狗发声，请切到“步行”阶段。"
    : `语音发往：${outputNames[s.mode]}。`;
  $("audibility").textContent = s.audibility_confirmed ? "已记录实验员听音确认，请结合该标记的条件与阶段查看。" : "尚未确认当前路径的实际声源；发送完成不等于喇叭出声。";
  $("start").disabled = !!s.session || !s.connected || s.connecting || !!s.cache_progress;
  $("end").disabled = !s.session;
  $("finish").disabled = !s.condition;
  $("connect").disabled = !!s.session || s.connecting || !!s.cache_progress;
  $("prepare").disabled = !!s.session || !$("voice").value || previewBusy || !!s.cache_progress;
  $("voice-preview").disabled = !!s.session || !$("voice").value || previewBusy || !!s.cache_progress;
  if (s.cache_progress) notice(`固定话术预生成：${s.cache_progress.done} / ${s.cache_progress.total}，请稍候…`);
  for (const id of ["mode","network","ip","key-file","megaphone","voice","rate","participant","order"]) {
    $(id).disabled = !!s.session || s.connecting || !!s.cache_progress;
  }
  $("ip").readOnly = $("network").value === "ap";
  document.querySelectorAll("[data-stage]").forEach(button => {
    button.classList.toggle("active", !!s.condition && button.dataset.stage === s.stage);
    button.disabled = !s.condition;
  });
  const allowed = !!s.condition && s.output_ready && !s.paused && s.stage !== "questionnaire" && !s.speaking && !s.preparing;
  document.querySelectorAll(".preset").forEach(button => { button.disabled = !allowed; });
  for (const id of ["say","tone"]) $(id).disabled = !allowed;
  $("play-file").disabled = !allowed || !uploaded;
  $("ptt").disabled = !allowed && !holding;
  $("pause").disabled = !s.condition || s.paused;
  $("resume").disabled = !s.condition || !s.paused;
  const memories = $("memories");
  // Do not replace a focused delete button or the input while polling.
  const signature = JSON.stringify(s.memory);
  if (memories.dataset.signature !== signature) {
    memories.dataset.signature = signature;
    memories.replaceChildren();
    for (const memory of s.memory || []) {
      const li = document.createElement("li");
      li.append(document.createTextNode(memory.text));
      const button = document.createElement("button"); button.textContent = "删除";
      button.onclick = () => action("memory_delete", {id:memory.id}).catch(()=>{});
      li.append(button); memories.append(li);
    }
  }
  const latest = s.events[s.events.length - 1];
  if (latest && latest.seq !== eventSeq) {
    eventSeq = latest.seq;
    $("events").replaceChildren(...s.events.slice().reverse().map(event => {
      const line = document.createElement("div");
      const time = new Date(event.utc).toLocaleTimeString("zh-CN", {hour12:false});
      line.textContent = `${time}  ${event.condition || "—"} / ${event.stage}  ${eventNames[event.event] || event.event}${Number.isInteger(event.confirmed_volume) ? " · " + event.confirmed_volume + "/10" : ""}${event.marker ? " · " + event.marker : ""}${event.error_type ? " · " + event.error_type : ""}`;
      return line;
    }));
    const problem = s.events.filter(e => ["connection_failed","output_failed","speech_failed","logging_failed"].includes(e.event)).pop();
    if (problem && problem.seq > (render.lastProblem || 0)) {
      render.lastProblem = problem.seq;
      notice(eventNames[problem.event] + (problem.error_type ? `（${problem.error_type}）` : ""), true);
    }
  }
  $("meter").textContent = s.mode === "loopback" ? `本机真实 WebRTC 接收：${s.stats.received_frames || 0} 帧，含信号 ${s.stats.nonzero_frames || 0} 帧，当前峰值 ${s.stats.peak || 0}。此模式不向扬声器播放。` : "日志记录指令、音频哈希、发送起止和手动动作标记，不自动记录参与者语音。";
}
let refreshing = false;
async function refresh() {
  if (refreshing) return;
  refreshing = true;
  try { render(await (await api("state")).json()); }
  finally { refreshing = false; }
}

$("mode").onchange = () => { $("robot-settings").hidden = $("mode").value !== "go2"; };
const profileAddresses = {ap:"192.168.12.1", wired:"192.168.123.161", sta:""};
function showNetworkProfile() {
  const profile = $("network").value;
  $("ip").value = profileAddresses[profile];
  $("ip").readOnly = profile === "ap";
  $("network-help").textContent = profile === "ap"
    ? "先在电脑 Wi-Fi 中连接机器狗热点，再点击“连接输出”。AP 固定为 192.168.12.1，无需网线或互联网。"
    : profile === "wired" ? "网线连接使用已验证地址 192.168.123.161。电脑需接在同一有线网段。"
    : "让电脑和机器狗连接可互通的同一 Wi-Fi，填写狗的无线 IP；请勿沿用网线地址。";
}
$("network").onchange = showNetworkProfile;
$("ip").addEventListener("input", () => {
  if ($("network").value !== "ap") profileAddresses[$("network").value] = $("ip").value;
});
function showVoiceHelp() {
  $("voice-help").textContent = $("voice").value.startsWith("edge:")
    ? "联网中文 · 新文字会发送给微软语音服务；固定话术和临时文字使用同一声线。已生成音频会缓存，断网时仅能播放已有缓存；失败不会换声。"
    : $("voice").value.startsWith("kokoro:")
    ? "本地神经网络中文 · 固定话术和临时文字均用当前声线；无需互联网，不会自动换声。首次合成要加载模型，建议先预生成。"
    : "当前是系统离线语音。可选择联网中文或本地中文声线；请在开始场次前试听并固定声音。";
}
$("voice").onchange = showVoiceHelp;
bind("voice-preview", async () => {
  stopPreview();
  const generation = previewGeneration;
  previewAbort = new AbortController();
  previewBusy = true;
  $("voice-preview-status").textContent = "正在准备试听…";
  render(state);
  try {
    const response = await api("voice-preview", {method:"POST", signal:previewAbort.signal, headers:{"Content-Type":"application/json"},
      body:JSON.stringify({voice:$("voice").value, rate:Number($("rate").value)})});
    const blob = await response.blob();
    if (generation !== previewGeneration) return;
    previewUrl = URL.createObjectURL(blob);
    previewPlayer = new Audio(previewUrl);
    previewPlayer.onended = previewPlayer.onerror = stopPreview;
    await previewPlayer.play();
    $("voice-preview-status").textContent = "试听从这台电脑播放；不发送给机器狗。";
  } catch (error) { if (error.name !== "AbortError") { $("voice-preview-status").textContent = "试听失败，请检查所选声线的网络或安装。"; throw error; } }
  finally { if (generation === previewGeneration) previewBusy = false; render(state); }
});
bind("connect", async () => {
  await action("connect", {mode:$("mode").value, network:$("network").value, ip:$("ip").value,
    key_file:$("key-file").value, megaphone:$("megaphone").checked, voice:$("voice").value, rate:Number($("rate").value)});
  connectionHint = true;
  render(state);
});
bind("disconnect", () => action("disconnect"));
$("dog-volume").addEventListener("input", () => {
  volumeDirty = true;
  $("volume-choice").textContent = $("dog-volume").value;
});
async function changeVolume(readOnly) {
  if (volumePending) return;
  volumePending = true;
  render(state);
  try {
    const result = await action(readOnly ? "volume_get" : "volume_set", readOnly ? {} : {volume:Number($("dog-volume").value)});
    volumeDirty = false;
    notice(`机器狗机身音量已确认：${result.volume} / 10${result.volume === 0 ? "（静音）" : ""}。`);
  } finally {
    volumePending = false;
    await refresh();
  }
}
bind("volume-apply", () => changeVolume(false));
bind("volume-read", () => changeVolume(true));
bind("prepare", async () => { notice("正在预生成固定话术，请稍候…"); await action("prepare", {voice:$("voice").value, rate:Number($("rate").value)}); notice("当前声线的固定话术已准备好；临时文字也会使用同一声音。"); });
bind("start", async () => { await action("start", {participant:$("participant").value, order:$("order").value}); notice("场次已开始。实验员手动切换阶段，声音与条件顺序已锁定。"); });
bind("end", async () => { await action("end"); notice("场次已结束，记录已保存在本机。可导出 CSV。"); });
bind("finish", () => action("finish_condition"));
document.querySelectorAll("[data-stage]").forEach(button => button.onclick = () => action("stage", {stage:button.dataset.stage}).catch(()=>{}));
for (const id of ["stop","pause","resume"]) bind(id, () => action(id));
bind("say", () => action("speak", {kind:"text", text:$("text").value}));
bind("tone", () => action("speak", {kind:"tone"}));
bind("upload", async () => {
  const file = $("audio-file").files[0];
  if (!file) throw new Error("请先选择录音文件");
  const result = await (await api("upload", {method:"POST", body:file})).json();
  uploaded = result.id; $("file-status").textContent = `${file.name} · ${result.duration_s} 秒`; await refresh();
});
bind("play-file", () => action("speak", {kind:"file", id:uploaded}));
bind("memory-add", async () => {
  await action("memory_add", {text:$("memory-text").value, approved:true}); $("memory-text").value = "";
});
document.querySelectorAll("[data-marker]").forEach(button => button.onclick = () => action("marker", {kind:button.dataset.marker}).catch(()=>{}));
bind("export", async () => {
  const blob = await (await api("export")).blob();
  const url = URL.createObjectURL(blob), link = document.createElement("a");
  link.href = url; link.download = "woz-events.csv"; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

async function micRelease() {
  holding = false; micGeneration++; $("ptt").classList.remove("held");
  await action("mic_stop").catch(()=>{});
}
$("ptt").addEventListener("pointerdown", async event => {
  if (holding) return;
  holding = true; const generation = ++micGeneration;
  $("ptt").setPointerCapture(event.pointerId); $("ptt").classList.add("held");
  try {
    await action("mic_start");
    // Pointerup may arrive before the device has finished opening.
    if (!holding || generation !== micGeneration) await action("mic_stop");
  } catch (_) { await micRelease(); }
});
for (const name of ["pointerup","pointercancel","lostpointercapture"]) $("ptt").addEventListener(name, () => { if (holding) micRelease(); });
window.addEventListener("blur", () => { if (holding) micRelease(); });
document.addEventListener("visibilitychange", () => { if (document.hidden && holding) micRelease(); });
document.addEventListener("keydown", event => {
  if (event.key === "Escape") { event.preventDefault(); micRelease(); action("stop").catch(()=>{}); return; }
  if (event.isComposing || event.repeat) return;
  if (event.ctrlKey && event.key === "Enter" && document.activeElement === $("text")) { event.preventDefault(); if (!$("say").disabled) $("say").click(); return; }
  if (["INPUT","TEXTAREA","SELECT"].includes(document.activeElement.tagName)) return;
  if (/^[1-8]$/.test(event.key)) {
    const button = document.querySelectorAll(".preset")[Number(event.key)-1];
    if (button && !button.disabled) button.click();
  }
});
async function initialize() {
  config = await (await api("config")).json();
  $("presets").replaceChildren(...config.presets.map((preset, index) => {
    const button = document.createElement("button"); button.className = "preset";
    const b = document.createElement("b"); b.textContent = `${index+1} · ${preset.label}`;
    const text = document.createElement("span"); text.textContent = preset.text;
    button.append(b, text); button.onclick = () => action("speak", {kind:"preset", id:preset.id}).catch(()=>{});
    return button;
  }));
  await refresh();
  if (state.connected || state.session || state.connecting) {
    $("mode").value = state.mode;
    $("network").value = state.network || "ap";
    if (state.network !== "ap") profileAddresses[state.network] = state.ip || "";
    showNetworkProfile();
    $("robot-settings").hidden = state.mode !== "go2";
  }
  if (state.connected || state.connecting) {
    connectionHint = true;
    render(state);
  }
  try {
    const voices = await (await api("voices")).json();
    $("voice").replaceChildren(new Option("请选择固定声音", ""), ...voices.map(v => new Option(`${v.label} (${v.language})`, v.name)));
    const preferred = voices.find(v => v.engine === "microsoft-edge-online") || voices.find(v => v.engine === "kokoro-local") || voices.find(v => v.language.toLowerCase() === "zh-cn") || voices.find(v => v.language.startsWith("zh"));
    if (preferred) $("voice").value = preferred.name;
    if (state.voice) $("voice").value = state.voice;
    showVoiceHelp();
    if (!voices.length) notice("没有可用离线声音。请安装中文语音包，或载入预录音频。", true);
  } catch (error) { notice(error.message, true); }
}
initialize().catch(error => notice(error.message, true));
setInterval(() => refresh().catch(error => notice(error.message, true)), 500);
setInterval(() => { if (holding) action("mic_heartbeat").catch(()=>micRelease()); }, 250);
