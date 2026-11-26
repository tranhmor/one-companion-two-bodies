"use strict";
// Voice waveform strip. While recording: live microphone level. While a reply plays: the real
// waveform of that line (decoded from the same audio file) with a playhead. Display only.
(() => {
  const canvas = document.getElementById('wave'), label = document.getElementById('wave_label'), clock = document.getElementById('wave_time'), strip = document.getElementById('voicebar');
  if (!canvas || !canvas.getContext) return;
  const ctx = canvas.getContext('2d');
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const BARS = 96;
  const COLORS = { reachy: ['#ff8a3d', '#ffd9b8'], go2: ['#4f8df5', '#cfe0ff'], mic: ['#2fa86a', '#bfe8cf'],
                   think: ['#d2b39a', '#f1e2d4'], idle: ['#ead6c4', '#f3e6da'], last: ['#e0c9b5', '#e0c9b5'] };
  const THINK = { transcribing: '👂 千问识别中…', generating: '💭 DeepSeek 回复中…', synthesizing: '🎵 生成语音…', switching: '✨ 换身体中…' };
  let peaks = null, peaksFor = null, loading = null, duration = 0, failed = { id: null, at: 0 };
  let speakFor = null, speakStart = 0, mic = null, micStart = 0;
  const fmt = sec => Math.floor(sec / 60) + ':' + String(Math.floor(sec % 60)).padStart(2, '0');
  const setTime = text => { if (clock.textContent !== text) clock.textContent = text; };
  const history = new Float32Array(BARS), shaped = new Float32Array(BARS);

  async function loadPeaks(id) {
    if (!id || loading === id || peaksFor === id || (failed.id === id && performance.now() - failed.at < 3000)) return;
    loading = id;
    try {
      const raw = await (await api('audio/' + encodeURIComponent(id))).arrayBuffer();
      const decoded = await new OfflineAudioContext(1, 16000, 16000).decodeAudioData(raw);
      const data = decoded.getChannelData(0), size = Math.max(1, Math.floor(data.length / BARS)), out = new Float32Array(BARS);
      for (let i = 0; i < BARS; i++) {
        let sum = 0;
        for (let j = i * size; j < Math.min(data.length, (i + 1) * size); j++) sum += data[j] * data[j];
        out[i] = Math.sqrt(sum / size);
      }
      const max = Math.max(...out, 1e-4);
      for (let i = 0; i < BARS; i++) out[i] = Math.min(1, Math.pow(out[i] / max, 0.8));
      if (loading === id) { peaks = out; peaksFor = id; duration = decoded.duration; }
    } catch { failed = { id, at: performance.now() }; /* decoration only; retry later, not every frame */ }
    finally { if (loading === id) loading = null; }
  }

  function micLevel() {
    const capture = typeof recorder === 'undefined' ? null : recorder;
    if (!capture || !capture.source || !capture.context || capture.context.state === 'closed') { mic = null; return null; }
    if (!mic || mic.capture !== capture) {
      try {
        const analyser = capture.context.createAnalyser(); analyser.fftSize = 512;
        capture.source.connect(analyser); analyser.connect(capture.silence);  // silent sink keeps it running
        mic = { capture, analyser, data: new Float32Array(analyser.fftSize) }; history.fill(0); micStart = performance.now();
      } catch { return null; }
    }
    mic.analyser.getFloatTimeDomainData(mic.data);
    let sum = 0; for (const v of mic.data) sum += v * v;
    return Math.min(1, Math.sqrt(sum / mic.data.length) * 7);
  }

  function draw(values, progress, colors, t, bounceAt = -1) {
    const dpr = Math.min(devicePixelRatio || 1, 2), w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    const pad = w < 320 ? 10 : 18;
    const count = Math.min(BARS, Math.max(24, Math.floor((w - pad * 2) / 4.5)));
    const gap = Math.max(1.5, (w - pad * 2) / count * 0.36);
    const bw = Math.max(1.8, (w - pad * 2 - gap * (count - 1)) / count);
    const mid = h < 80 ? h * 0.5 : h * 0.58;
    const tall = h < 80 ? h * 0.72 : h * 0.66;
    for (let i = 0; i < count; i++) {
      const srcIdx = Math.min(BARS - 1, Math.floor(i * BARS / count));
      let amp = values[srcIdx];
      if (!reduce && bounceAt >= 0 && Math.abs(srcIdx - bounceAt) < 4) amp *= 1 + 0.25 * Math.sin(t * 22 + i);
      const height = Math.max(3, amp * tall), x = pad + i * (bw + gap);
      ctx.fillStyle = progress === null || i / count <= progress ? colors[0] : colors[1];
      ctx.beginPath();
      if (ctx.roundRect) ctx.roundRect(x, mid - height / 2, bw, height, bw / 2); else ctx.rect(x, mid - height / 2, bw, height);
      ctx.fill();
    }
  }

  function setLabel(kind, text) {
    if (strip.dataset.kind !== kind) strip.dataset.kind = kind;
    if (label.textContent !== text) label.textContent = text;
  }

  function frame(now) {
    requestAnimationFrame(frame);
    if (!canvas.offsetParent) return;  // chat tab hidden
    const s = window.workbenchState, t = now / 1000;
    const live = window.workbenchLive;
    if (live && live.active && live.sample) {  // realtime call: mic or reply level, scrolling
      const sample = live.sample(now);
      setTime(sample.time);
      if (sample.kind === 'think') {
        for (let i = 0; i < BARS; i++) shaped[i] = 0.1 + (reduce ? 0.05 : 0.08 * (1 + Math.sin(t * 5 - i * 0.35)));
        setLabel('think', sample.label);
        return draw(shaped, null, COLORS.think, t);
      }
      history.copyWithin(0, 1); history[BARS - 1] = sample.level;
      setLabel(sample.kind, sample.label);
      return draw(history, null, COLORS[sample.kind], t);
    }
    const level = micLevel();
    if (level !== null) {
      history.copyWithin(0, 1); history[BARS - 1] = level;
      setLabel('mic', '🎙 正在听你说…'); setTime(fmt((now - micStart) / 1000) + ' / 0:30');
      return draw(history, null, COLORS.mic, t);
    }
    const item = s?.audio, turn = item && s.turns?.find(x => x.id === item.turn_id);
    if (item) loadPeaks(item.request_id);
    const who = item?.body === 'go2' ? '🐕 Go2' : '🤖 Mini';
    if (item && s.state === 'speaking') {
      if (speakFor !== item.request_id) { speakFor = item.request_id; speakStart = now; }
      let progress = (now - speakStart) / 1000 / (duration || 3);
      const player = typeof audio === 'undefined' ? null : audio;
      if (s.simulation && player && !player.paused && player.duration) progress = player.currentTime / player.duration;
      progress = Math.max(0, Math.min(1, progress));
      const ready = peaksFor === item.request_id;
      for (let i = 0; i < BARS; i++) shaped[i] = ready ? peaks[i] : 0.25 + 0.2 * Math.sin(t * 9 + i * 0.5);
      setLabel(item.body === 'go2' ? 'go2' : 'reachy', who + ' 正在说');
      setTime(duration ? fmt(progress * duration) + ' / ' + fmt(duration) : '');
      return draw(shaped, progress, COLORS[item.body === 'go2' ? 'go2' : 'reachy'], t, Math.floor(progress * BARS));
    }
    if (THINK[s?.state]) {
      for (let i = 0; i < BARS; i++) shaped[i] = 0.1 + (reduce ? 0.05 : 0.08 * (1 + Math.sin(t * 5 - i * 0.35)));
      setLabel('think', THINK[s.state]); setTime('');
      return draw(shaped, null, COLORS.think, t);
    }
    if (item && peaksFor === item.request_id && turn) {
      setLabel('idle', '上一句 · ' + who); setTime(duration ? fmt(duration) : '');
      return draw(peaks, null, COLORS.last, t);
    }
    for (let i = 0; i < BARS; i++) shaped[i] = 0.05 + (reduce ? 0 : 0.03 * Math.sin(t * 1.5 + i * 0.25));
    setLabel('idle', !s || s.state === 'idle' ? '未开始' : '安静中'); setTime('');
    draw(shaped, null, COLORS.idle, t);
  }
  requestAnimationFrame(frame);
})();
