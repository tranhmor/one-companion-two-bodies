"use strict";
// Realtime call (first mode) and push-to-talk (second mode) switch in the chat tab.
// The mic streams to this Mac over /live; the Mac talks to the cloud and plays replies on the body.
(() => {
  const el = id => document.getElementById(id);
  const panel = el('panel_chat');
  const MODE_KEY = 'workbench.voiceMode', OPT_KEY = 'workbench.liveOptions';
  const L = window.workbenchLive = { active: false, phase: 'off', body: null, micLevel: 0, startedAt: 0,
    captionAt: 0, sample: null, lastError: '' };
  let call = null;
  const agentLevels = []; let agentLevel = 0, lastPop = 0;
  const store = (key, value) => { try { localStorage.setItem(key, value); } catch {} };
  const read = key => { try { return localStorage.getItem(key); } catch { return null; } };

  // ---------- mode switch ----------
  function setMode(mode) {
    panel.dataset.voice = mode;
    for (const b of document.querySelectorAll('[data-voice-mode]')) b.classList.toggle('active', b.dataset.voiceMode === mode);
    store(MODE_KEY, mode);
    if (mode === 'ptt') hangup();
    update();
  }
  for (const b of document.querySelectorAll('[data-voice-mode]')) b.addEventListener('click', () => setMode(b.dataset.voiceMode));

  // ---------- options ----------
  let options = { barge: false, silence_ms: 600, vad_type: 'semantic_vad', vad_threshold: 0.7, noise_gate: 20 };
  try {
    const saved = JSON.parse(read(OPT_KEY) || '{}');
    options = {
      barge: saved.barge ?? options.barge,
      silence_ms: saved.silence_ms ?? options.silence_ms,
      vad_type: saved.vad_type === 'server_vad' ? 'server_vad' : options.vad_type,
      vad_threshold: Number.isFinite(Number(saved.vad_threshold)) ? Number(saved.vad_threshold) : options.vad_threshold,
      noise_gate: Number.isFinite(Number(saved.noise_gate)) ? Number(saved.noise_gate) : options.noise_gate,
    };
  } catch {}
  el('live_barge').checked = !!options.barge;
  el('live_silence').value = options.silence_ms;
  if (el('live_vad_type')) el('live_vad_type').value = options.vad_type;
  if (el('live_threshold')) el('live_threshold').value = options.vad_threshold;
  if (el('live_noise_gate')) el('live_noise_gate').value = options.noise_gate;
  const paintRange = node => {
    if (!node?.style?.setProperty) return;
    const min = Number(node.min || 0), max = Number(node.max || 100), val = Number(node.value || 0);
    const pct = max > min ? Math.max(0, Math.min(100, ((val - min) / (max - min)) * 100)) : 0;
    node.style.setProperty('--fill', pct.toFixed(2) + '%');
  };
  const updateOptsSummary = () => {
    const vad = el('live_vad_type')?.value === 'server_vad' ? '纯声学' : '智能抗噪';
    const silence = el('live_silence').value + ' ms';
    const thresh = Number(el('live_threshold')?.value ?? 0.7).toFixed(2);
    const gateVal = Number(el('live_noise_gate')?.value ?? 20);
    const gate = gateVal > 0 ? '降噪 ' + gateVal + '%' : '降噪关';
    const parts = [vad, silence, '阈值 ' + thresh, gate];
    if (el('live_barge').checked) parts.push('可打断');
    const full = parts.join(' · ');
    const node = el('live_opts_summary');
    if (node) node.textContent = full;
    const tabMeta = el('live_opts_tab_meta');
    if (tabMeta) {
      tabMeta.textContent = el('live_barge').checked ? vad + '·打断' : vad;
      tabMeta.title = full;
    }
  };
  const showSilence = () => { el('live_silence_value').textContent = el('live_silence').value + ' ms'; paintRange(el('live_silence')); updateOptsSummary(); };
  const showThreshold = () => { if (el('live_threshold_value')) el('live_threshold_value').textContent = Number(el('live_threshold').value).toFixed(2); paintRange(el('live_threshold')); updateOptsSummary(); };
  const showNoiseGate = () => {
    if (!el('live_noise_gate_value')) return;
    const v = Number(el('live_noise_gate').value);
    el('live_noise_gate_value').textContent = v > 0 ? v + '%' : '关闭';
    paintRange(el('live_noise_gate'));
    updateOptsSummary();
  };
  showSilence(); showThreshold(); showNoiseGate();
  function pushOptions() {
    options = {
      barge: el('live_barge').checked,
      silence_ms: Number(el('live_silence').value),
      vad_type: el('live_vad_type')?.value === 'server_vad' ? 'server_vad' : 'semantic_vad',
      vad_threshold: Number(el('live_threshold')?.value ?? 0.7),
      noise_gate: Math.round(Number(el('live_noise_gate')?.value ?? 20)),
    };
    updateOptsSummary();
    store(OPT_KEY, JSON.stringify(options));
    if (L.active) send({ type: 'options', ...options });
  }
  el('live_barge').addEventListener('change', pushOptions);
  el('live_silence').addEventListener('input', showSilence);
  el('live_silence').addEventListener('change', pushOptions);
  el('live_vad_type')?.addEventListener('change', pushOptions);
  el('live_threshold')?.addEventListener('input', showThreshold);
  el('live_threshold')?.addEventListener('change', pushOptions);
  el('live_noise_gate')?.addEventListener('input', showNoiseGate);
  el('live_noise_gate')?.addEventListener('change', pushOptions);

  // ---------- socket ----------
  function send(message) {
    const socket = call?.socket;
    if (socket?.readyState === 1) socket.send(JSON.stringify(message));
  }
  function closeCall(message) {
    if (!call) return;
    const { socket, stream, context, timer } = call;
    call = null;
    clearTimeout(timer);
    for (const track of stream?.getTracks() || []) track.stop();
    if (context) context.close().catch(() => {});
    if (socket && socket.readyState < 2) socket.close();
    agentLevels.length = 0;
    agentLevel = lastPop = 0;
    Object.assign(L, { active: false, phase: 'off', body: null, micLevel: 0, lastError: message || '' });
    if (message) notice(message, true);
    update();
  }
  function hangup() {
    if (call?.startSent) {
      send({ type: 'stop' });
      notice('通话已结束。');
    }
    closeCall();
  }
  function connect(current) {
    const socket = current.socket = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/live');
    current.timer = setTimeout(() => {
      if (call === current) closeCall('本机工作台没有确认接通，请重试。');
    }, 8000);
    socket.onopen = () => {
      if (call === current) send(token ? { type: 'hello', token } : { type: 'hello' });
    };
    socket.onmessage = event => {
      if (call !== current) return;
      let message;
      try { message = JSON.parse(event.data); } catch { return; }
      if (message) handle(current, message);
    };
    socket.onclose = event => {
      if (call !== current) return;
      closeCall(event.code === 4403
        ? '实时通话没有访问权限，请用启动窗口里的完整地址打开。'
        : '本机工作台的实时通道已断开。');
    };
  }
  function handle(current, m) {
    if (m.type === 'ended') {
      if (!m.message && L.active) notice('通话已结束。');
      closeCall(m.message);
      return;
    }
    if (m.type === 'status') {
      if (!m.active) {
        if (!current.startSent) {
          // The initial inactive status acknowledges the authenticated hello.
          current.startSent = true;
          send({ type: 'start', ...options, motion_context_only: true });
        } else {
          closeCall(m.error);
        }
        return;
      }
      clearTimeout(current.timer);
      if (!L.active) L.startedAt = performance.now();
      Object.assign(L, { active: true, phase: m.phase || 'off', body: m.body });
    } else if (m.type === 'caption') {
      L.captionAt = performance.now();
      const who = m.who === 'user' ? '🙂 你' : (m.body === 'go2' ? '🐕 Go2' : '🤖 Mini');
      el('last_meta').textContent = who + (m.final ? '' : ' · 实时');
      el('last_text').textContent = m.text;
      el('last_turn').dataset.role = m.who === 'user' ? 'user' : 'assistant';
      el('last_turn').dataset.body = m.body || '';
    } else if (m.type === 'level') {
      agentLevels.push(...m.values);
      if (agentLevels.length > 3000) agentLevels.splice(0, agentLevels.length - 3000);
    } else if (m.type === 'agent_expression') {
      if (typeof CustomEvent === 'function') window.dispatchEvent?.(new CustomEvent('workbench:agent-expression', { detail: m }));
    } else if (m.type === 'agent_status') {
      if (typeof CustomEvent === 'function') window.dispatchEvent?.(new CustomEvent('workbench:agent-status', { detail: m }));
    } else if (m.type === 'flush') {
      agentLevels.length = 0;
    } else if (m.type === 'error') {
      if (!L.active) {
        closeCall(m.message);
        return;
      }
      notice(m.message, true);
    }
    update();
  }

  // ---------- microphone ----------
  async function startMic(current) {
    const device = el('microphone').value;
    const stream = await navigator.mediaDevices.getUserMedia({ audio: {
      ...(device ? { deviceId: { exact: device } } : {}), channelCount: 1,
      echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    if (call !== current) {
      for (const track of stream.getTracks()) track.stop();
      return;
    }
    current.stream = stream;
    const context = current.context = new AudioContext({ sampleRate: 16000 });
    await context.audioWorklet.addModule('/static/live-worklet.js');
    if (call !== current) return;
    const source = context.createMediaStreamSource(stream);
    const node = new AudioWorkletNode(context, 'live-pcm', { channelCount: 1, channelCountMode: 'explicit' });
    const analyser = context.createAnalyser(); analyser.fftSize = 512;
    const sink = context.createGain(); sink.gain.value = 0;
    node.port.onmessage = event => {
      const socket = current.socket;
      if (call === current && L.active && socket?.readyState === 1) socket.send(event.data);
    };
    source.connect(node); node.connect(sink); sink.connect(context.destination); source.connect(analyser);
    current.analyser = analyser;
    current.samples = new Float32Array(analyser.fftSize);
  }
  function micLevel() {
    if (!call?.analyser) return 0;
    const { analyser, samples } = call;
    analyser.getFloatTimeDomainData(samples);
    let sum = 0; for (const v of samples) sum += v * v;
    return Math.min(1, Math.sqrt(sum / samples.length) * 7);
  }

  // ---------- call button ----------
  el('live_call').addEventListener('click', async () => {
    if (L.active) { hangup(); return; }
    if (call || panel.dataset.voice !== 'live' || el('live_call').disabled) return;
    L.lastError = '';
    const current = call = {};
    update();
    try {
      await startMic(current);
      if (call === current) {
        connect(current);
        notice('正在接通实时通话…');
      }
    } catch (error) {
      if (call === current) closeCall('通话未开始：' + (error.name === 'NotAllowedError' ? '没有麦克风权限' : error.message));
    }
  });
  el('live_cut').addEventListener('click', () => send({ type: 'cut' }));

  // ---------- view ----------
  const bodyName = body => body === 'go2' ? 'Go2' : 'Mini';
  const fmt = sec => Math.floor(sec / 60) + ':' + String(Math.floor(sec % 60)).padStart(2, '0');
  function statusText(s) {
    if (L.active) return {
      connecting: '📞 正在接通…',
      listening: '🟢 正在听，开口就行',
      user_speaking: '🗣 你在说…',
      thinking: '💭 想一想…',
      speaking: '🔊 ' + bodyName(L.body) + ' 正在说' + (el('live_barge').checked ? '，可以直接插话' : '，说完再开口'),
    }[L.phase] || '通话中';
    if (!s) return '读取状态…';
    if (L.lastError) return '⚠️ ' + L.lastError;
    // Participants cannot see the model page, the session tools or the takeover controls.
    const participant = document.body?.dataset?.audience === 'participant';
    if (!s.providers?.qwen_configured || !s.providers?.realtime_url) {
      if (participant) return '实时通话尚未就绪，请联系研究人员。';
      return !s.providers?.qwen_configured ? '先在“设置与记录”填写百炼 API Key。' : '先在“设置与记录”填写实时通话地址。';
    }
    if (s.state === 'idle') return participant ? '请研究人员先建立场次。' : '先建立新场次，再开始通话。';
    if (s.mode === 'woz') return participant ? '当前暂时无法实时通话。' : '对话接管中；在“动作控制”恢复模型回复后可通话。';
    if (s.state === 'fault' || s.state === 'paused') return '工作台已暂停或待处理，恢复后可通话。';
    return '点“开始通话”，开口即聊。';
  }
  function update() {
    const s = window.workbenchState;
    const starting = !!call && !L.active;
    const blocked = !L.active && (!s || !s.providers?.qwen_configured || !s.providers?.realtime_url || s.state === 'idle' || s.mode === 'woz'
      || ['fault', 'paused', 'ended'].includes(s.state));
    el('live_call').dataset.active = String(L.active);
    el('live_call').disabled = starting || blocked;
    el('live_call_label').textContent = L.active ? '挂断 · ' + fmt((performance.now() - L.startedAt) / 1000) : (starting ? '接通中…' : '开始通话');
    el('live_cut').disabled = !(L.active && L.phase === 'speaking');
    el('live_status').textContent = statusText(s);
    panel.dataset.live = L.active ? L.phase : 'off';
    el('live_status').classList.toggle('error', !L.active && !!L.lastError);
  }
  window.addEventListener('workbench:state', update);
  window.addEventListener('workbench:audience', update);
  window.addEventListener('pagehide', () => closeCall());
  setInterval(() => { if (L.active) update(); }, 500);

  // Waveform feed for voicewave.js: mic while listening, reply levels (40 ms each) while speaking.
  L.sample = now => {
    const time = fmt((now - L.startedAt) / 1000);
    if (L.phase === 'speaking') {
      if (!lastPop || now - lastPop > 500) lastPop = now;
      while (now - lastPop >= 40) { lastPop += 40; agentLevel = agentLevels.length ? agentLevels.shift() : agentLevel * 0.8; }
      return { kind: L.body === 'go2' ? 'go2' : 'reachy', level: agentLevel, label: '🔊 ' + bodyName(L.body) + ' 正在说', time };
    }
    lastPop = 0;
    if (L.phase === 'thinking' || L.phase === 'connecting') return { kind: 'think', level: 0, label: L.phase === 'thinking' ? '💭 想一想…' : '📞 正在接通…', time };
    L.micLevel = micLevel();
    return { kind: 'mic', level: L.micLevel, label: L.phase === 'user_speaking' ? '🗣 你在说…' : '🟢 正在听', time };
  };

  setMode(read(MODE_KEY) === 'ptt' ? 'ptt' : 'live');
})();
