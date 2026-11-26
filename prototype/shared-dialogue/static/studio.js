"use strict";
// 编排设计 · 作品库 · 情境演绎. Participants compose one nonverbal expression for both bodies,
// preview it on screen, rehearse it inside the real shared conversation and save versions.
// Screen previews only animate here (the server keeps the research record); robot runs go
// through /api/workshop/studio and always need the research team's on-site confirmation.
(() => {
  const el = id => document.getElementById(id);
  if (!el('panel_studio')) return;
  const BODIES = ['reachy', 'go2'];
  const NAME = { reachy: 'Mini', go2: 'Go2' }, PLACE = { reachy: '桌前', go2: '步行' };
  const DRAFT_KEY = 'workbench.studio.draft';
  const blankBody = () => ({ clips: [], sounds: [], notes: '', tone: '' });
  const blankDraft = () => ({ name: '', intent: '', moment: 'reply', continuity: '', alternatives: '', bodies: { reachy: blankBody(), go2: blankBody() } });
  const MOMENT_LABEL = { reply: '💬 对话回应', listening: '👂 倾听反馈', thinking: '💭 思考等待', idle: '🌙 安静陪伴' };
  const LEVEL_LABEL = { manual: '手动演绎', reactive: '伴随回应', presence: '自主在场', proactive: '主动陪伴' };
  const LEVEL_SHORT = { reactive: '🤖 伴随', presence: '✨ 在场', proactive: '🌱 主动' };
  const uid = () => Math.random().toString(36).slice(2, 10);
  const clone = value => JSON.parse(JSON.stringify(value));
  const fmt = seconds => (Math.round(seconds * 10) / 10).toString();
  const other = body => body === 'reachy' ? 'go2' : 'reachy';
  const actor = () => document.body.dataset.audience === 'participant' ? 'participant' : 'researcher';

  let catalog = null, team = { group: '', members: [] }, library = [], status = null, poses = [];
  let draft = blankDraft(), origin = null, dirty = false;
  let selected = null, frameIndex = 0, adding = null;
  let preview = null, playGen = 0, rehearsal = null, robotTarget = null;
  let studioRunBusy = false, studioRunAborted = false, rehearsalSyncTimer = null;
  let libraryFilter = 'team', libraryAgentFilter = 'all', expanded = new Set();
  let agentRepOpen = false, agentAutonomyOpen = false, agentLiveActive = null;

  // ---------------------------------------------------------------- server
  async function post(data) {
    const response = await api('studio', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ actor: actor(), ...data }) });
    return response.json();
  }
  async function load(full = true) {
    const data = await (await api('studio' + (full ? '' : '?part=status'))).json();
    if (full) { catalog = data.catalog; library = data.library; }
    team = data.team; status = data; poses = data.poses || [];
    return data;
  }

  // ---------------------------------------------------------------- catalog helpers
  const gesture = (body, id) => catalog.gestures[body].find(g => g.id === id);
  const sound = id => catalog.sounds.find(s => s.id === id);
  const axes = body => catalog.axes[body];
  const axisKeys = body => axes(body).map(a => a.key);
  const motionCard = (body, id) => catalog.motion_cards?.[body]?.find(card => card.id === id);
  const cardFrames = (card, angle) => card.frames.map(({ seconds, ...ratios }) => ({
    seconds, ...Object.fromEntries(Object.entries(ratios).map(([axis, ratio]) => [axis, Math.round(angle * ratio * 10) / 10]))
  }));
  // A 设想 (idea) block is stored as a pause with text: the robots hold still for its length.
  const isIdea = clip => clip.kind === 'pause' && clip.idea !== undefined;
  const kindClass = clip => isIdea(clip) ? 'idea' : clip.kind;
  function clipSeconds(body, clip) {
    if (clip.kind === 'pause') return clip.seconds;
    if (clip.kind === 'gesture') return (gesture(body, clip.preset)?.seconds || 3) * clip.repeat;
    return clip.frames.reduce((sum, f) => sum + f.seconds, 0) / clip.speed + (clip.return_to_rest ? catalog.rest_seconds : 0);
  }
  function layout(design, body) {
    let cursor = 0;
    return design.bodies[body].clips.map((clip, index) => {
      const item = { clip, index, start: cursor, end: cursor + clipSeconds(body, clip) };
      cursor = item.end; return item;
    });
  }
  // A sound may follow a block's start or end; ``at`` is kept equal to the time it plays.
  function soundAt(design, body, s) {
    if (s.anchor) {
      const item = layout(design, body).find(x => x.clip.id === s.anchor);
      if (item) return Math.round((s.edge === 'end' ? item.end : item.start) * 100) / 100;
    }
    return s.at || 0;
  }
  function syncSounds(design) {
    for (const body of BODIES) {
      const plan = design.bodies[body], ids = new Set(plan.clips.map(c => c.id));
      for (const s of plan.sounds) {
        if (s.anchor && ids.has(s.anchor)) s.at = Math.min(catalog.limits.sound_at?.[1] ?? 60, soundAt(design, body, s));
        else { delete s.anchor; delete s.edge; }
      }
    }
  }
  function schedule(design, body) {
    const clips = layout(design, body);
    const sounds = design.bodies[body].sounds.map(s => {
      const start = soundAt(design, body, s);
      return { sound: s, start, end: start + (sound(s.sound)?.seconds || .5) };
    });
    return { clips, sounds, total: Math.max(clips.at(-1)?.end || 0, ...sounds.map(s => s.end), 0) };
  }
  function clipLabel(body, clip) {
    if (clip.kind === 'gesture') return gesture(body, clip.preset)?.label || clip.preset;
    if (isIdea(clip)) return clip.idea.trim() ? clip.idea.trim().slice(0, 14) : '设想';
    if (clip.kind === 'pause') return '停顿';
    return clip.name || '自定义姿态';
  }
  function clipMeta(body, clip) {
    if (clip.kind === 'pause') return fmt(clip.seconds) + 's';
    if (clip.kind === 'gesture') return (clip.repeat > 1 ? '×' + clip.repeat + '  ' : '') + fmt(clipSeconds(body, clip)) + 's';
    if (clip.template) return `${clip.angle}°  ${clip.speed}×`;
    return clip.frames.length + ' 姿态  ' + fmt(clipSeconds(body, clip)) + 's';
  }
  // 实机 / 需人工配合 / 设想
  function clipStatus(body, clip) {
    if (isIdea(clip)) return clip.needs === 'human' ? 'human' : 'idea';
    if (clip.kind === 'gesture' && gesture(body, clip.preset)?.mapping === 'move') return 'human';
    return 'robot';
  }
  function summary(design, body) {
    const plan = design.bodies[body];
    const parts = plan.clips.map(c => isIdea(c) ? `设想「${c.idea.trim() || '…'}」`
      : clipLabel(body, c) + (c.kind === 'gesture' && c.repeat > 1 ? '×' + c.repeat : c.kind === 'pause' ? ' ' + fmt(c.seconds) + ' 秒' : ''));
    if (plan.sounds.length) parts.push('声音：' + plan.sounds.map(s => sound(s.sound)?.label).join('、'));
    return parts.length ? parts.join(' → ') : plan.notes || plan.tone ? '只有文字说明' : '还没有编排';
  }
  const hasText = (design, body) => !!(design.bodies[body].notes?.trim() || design.bodies[body].tone?.trim());
  const hasMotion = (design, body) => design.bodies[body].clips.length || design.bodies[body].sounds.length;

  // ---------------------------------------------------------------- robot figures (delegated to ActionLibrary)
  const AL = () => window.ActionLibrary;
  const FIG = AL().FIG;
  const ZERO = AL().ZERO;
  const applyPose = (host, body, pose) => AL().applyPose(host, body, pose);
  function presetPose(body, preset, t, seconds) {
    return AL().presetPose(body, gesture(body, preset) || preset, t, seconds);
  }
  function keyframePose(clip, t) {
    const frames = clip.frames.map(f => ({ seconds: f.seconds / clip.speed, pose: f }));
    if (clip.return_to_rest) frames.push({ seconds: catalog.rest_seconds, pose: ZERO });
    let previous = ZERO, sum = 0;
    for (const frame of frames) {
      if (t <= sum + frame.seconds) {
        const k = Math.min(1, Math.max(0, (t - sum) / frame.seconds)), e = k * k * (3 - 2 * k);
        const out = {};
        for (const key of Object.keys(ZERO)) out[key] = ((previous[key] || 0) + ((frame.pose[key] || 0) - (previous[key] || 0)) * e) * clip.amplitude;
        return out;
      }
      sum += frame.seconds; previous = frame.pose;
    }
    return { ...ZERO, ...(clip.return_to_rest ? {} : Object.fromEntries(Object.keys(ZERO).map(k => [k, (previous[k] || 0) * clip.amplitude]))) };
  }
  function poseAt(body, item, elapsed) {
    const clip = item.clip, t = elapsed - item.start;
    if (clip.kind === 'pause') return ZERO;
    if (clip.kind === 'gesture') {
      const one = gesture(body, clip.preset)?.seconds || 3;
      return presetPose(body, clip.preset, t % one, one);
    }
    return keyframePose(clip, t);
  }

  // ---------------------------------------------------------------- screen preview
  const soundUrls = {};
  async function playSound(id, always = false) {
    if (!always && !el('studio_sound_on').checked) return;
    try {
      soundUrls[id] ||= URL.createObjectURL(await (await api('studio/sound/' + encodeURIComponent(id))).blob());
      const audio = new Audio(soundUrls[id]); audio.volume = .8; await audio.play();
    } catch { /* sound is optional on screen */ }
  }
  function figures(body) { return [...document.querySelectorAll(`[data-figure="${body}"]`)]; }
  const stage3D = () => window.workbenchStage;
  function drivePose(body, pose, label = '') {
    figures(body).forEach(f => applyPose(f, body, pose));
    stage3D()?.setPreviewPose(body, pose, label);
  }
  function clearPose(body) {
    figures(body).forEach(f => applyPose(f, body, ZERO));
    stage3D()?.clearPreviewPose(body);
  }
  function animate(design, body, onProgress) {
    const plan = schedule(design, body);
    return new Promise(resolve => {
      const token = { stopped: false, resolve };
      preview = token;
      const start = performance.now(), played = new Set();
      const frame = now => {
        if (token.stopped) {
          if (preview === token) preview = null;
          clearPose(body);
          return resolve('stopped');
        }
        const elapsed = (now - start) / 1000;
        const active = plan.clips.find(item => elapsed >= item.start && elapsed < item.end);
        const pose = active ? poseAt(body, active, elapsed) : ZERO;
        drivePose(body, pose, active ? clipLabel(body, active.clip) : '');
        for (const item of plan.sounds) if (elapsed >= item.start && !played.has(item.sound.id)) { played.add(item.sound.id); playSound(item.sound.sound); }
        onProgress?.(active, elapsed, plan.total);
        if (elapsed >= plan.total) {
          clearPose(body);
          if (preview === token) preview = null;
          return resolve('completed');
        }
        requestAnimationFrame(frame);
      };
      requestAnimationFrame(frame);
    });
  }
  function stopPreview() {
    playGen += 1;
    if (preview) { preview.stopped = true; preview = null; }
  }
  // A saved version is referenced by id (the record then names it); anything else is sent whole.
  function designRef(design, ref) {
    return ref ? { design_id: ref.id, version: ref.version } : { design: clean(design) };
  }
  const draftRef = () => dirty ? null : origin;
  async function screenRun(design, body, ref, trigger, start, onProgress) {
    let runId = null;
    try { runId = (await post({ action: 'preview', phase: 'started', body, trigger_text: trigger || '', from_clip: start || 0, ...designRef(design, ref) })).run_id; }
    catch (error) { notice('预览记录未保存：' + error.message, true); }
    const result = await animate(fromClip(design, body, start), body, onProgress);
    if (runId) post({ action: 'preview', phase: result, body, run_id: runId }).catch(() => {});
    return result;
  }
  function highlight(body, index) {
    const host = el('studio_lanes');
    if (!host) return;
    for (const node of host.querySelectorAll(`.clip[data-body="${body}"]`)) {
      node.classList.toggle('playing', index !== null && index !== undefined && Number(node.dataset.index) === index);
    }
  }

  // ---------------------------------------------------------------- draft state
  function clean(design) {
    syncSounds(design);
    return { name: design.name, intent: design.intent, moment: design.moment || 'reply',
      continuity: design.continuity || '', alternatives: design.alternatives || '',
      bodies: Object.fromEntries(BODIES.map(body => [body, {
        clips: design.bodies[body].clips.map(({ id, ...rest }) => ({ id, ...rest })),
        sounds: design.bodies[body].sounds, notes: design.bodies[body].notes, tone: design.bodies[body].tone || '' }])) };
  }
  function persist() { try { localStorage.setItem(DRAFT_KEY, JSON.stringify({ draft, origin, dirty })); } catch {} }
  function changed() { dirty = true; persist(); renderTop(); }
  function setStatus(text) { el('studio_status').textContent = text; }
  function selectedItem() {
    if (!selected) return null;
    const list = draft.bodies[selected.body][selected.kind === 'sound' ? 'sounds' : 'clips'];
    return list[selected.index] || null;
  }

  // ---------------------------------------------------------------- reusable poses (server, per group)
  const savedPoses = body => poses.filter(p => p.body === body);
  async function keepPose(body, clip) {
    if (!team.group) { openTeam(() => keepPose(body, clip)); return; }
    try {
      const { key_note, ...pose } = clone(clip);
      await post({ action: 'keep_pose', body, pose });
      await load(false);
      setStatus(`已把「${clip.name}」存到 ${team.group} 的姿态库，之后在“＋ 添加”里可以再用。`);
    } catch (error) { setStatus('姿态没有存上：' + error.message); }
  }
  async function dropPose(id) {
    try { await post({ action: 'drop_pose', pose_id: id }); await load(false); renderLanes(); }
    catch (error) { setStatus(error.message); }
  }

  // ---------------------------------------------------------------- render: top, lanes
  function renderTop() {
    el('studio_version').textContent = origin ? `v${origin.version}${dirty ? ' · 未保存' : ' · 已保存'}` : (dirty ? '草稿 · 未保存' : '新草稿');
    el('studio_version').classList.toggle('warn', dirty);
    el('studio_saved_state').textContent = team.group ? `${team.group}${team.members.length ? ' · ' + team.members.join(' ') : ''}` : '';
    if (document.activeElement !== el('studio_intent')) el('studio_intent').value = draft.intent;
    if (document.activeElement !== el('studio_name')) el('studio_name').value = draft.name;
    if (el('studio_moment') && document.activeElement !== el('studio_moment')) el('studio_moment').value = draft.moment || 'reply';
    for (const field of ['continuity', 'alternatives']) {
      const node = el('studio_' + field);
      if (document.activeElement !== node) node.value = draft[field] || '';
    }
    if ((draft.continuity || draft.alternatives) && !el('studio_reasons').open) el('studio_reasons').open = true;
  }
  const bodyIsHardware = body => {
    const mode = window.workbenchState?.body_modes?.[body] ?? status?.robot?.body_modes?.[body];
    return mode ? mode === 'hardware' : status?.robot?.output_mode === 'hardware';
  };
  const stateBodyIsHardware = (s, body) => {
    const mode = s?.body_modes?.[body];
    return mode ? mode === 'hardware' : !!(s && !s.simulation);
  };
  const autoPermitOn = () => !!(window.workbenchState?.auto_permit ?? status?.robot?.auto_permit);
  // ---------------------------------------------------------------- timeline (proportional blocks, shared ruler, CSP-safe CSSOM geometry)
  const PPS = 84, LABEL_W = 42, SNAP_PX = 10, MIN_W = 44;
  const STATUS = { robot: '实机', human: '需人工配合', idea: '设想' };
  const folded = { reachy: false, go2: false };
  const palTab = { reachy: 'motion', go2: 'motion' };
  const laneTextsOpen = { reachy: false, go2: false };
  let playMode = 'sync', laneView = 'both';
  const bodyEnd = (design, body) => schedule(design, body).total;
  const bodyOffset = (design, body) => playMode === 'seq' && body === 'go2' ? bodyEnd(design, 'reachy') : 0;
  const stageTotal = design => Math.max(...BODIES.map(b => bodyOffset(design, b) + bodyEnd(design, b)), 0);
  // 悬浮文字提示：编排设计区内带 title 的按钮统一显示即时提示（替代浏览器原生的慢速小字）
  (() => {
    const tipEl = document.createElement('div');
    tipEl.className = 'ui-tip'; tipEl.setAttribute('role', 'tooltip'); tipEl.hidden = true;
    document.body.append(tipEl);
    let current = null, timer = null;
    const hide = () => { clearTimeout(timer); tipEl.hidden = true; if (current?.dataset.tip !== undefined) { current.title = current.dataset.tip; delete current.dataset.tip; } current = null; };
    const show = node => {
      const text = node.dataset.tip;
      if (!text) return;
      tipEl.textContent = text; tipEl.hidden = false;
      const r = node.getBoundingClientRect(), t = tipEl.getBoundingClientRect();
      let left = r.left + r.width / 2 - t.width / 2, top = r.top - t.height - 8;
      if (top < 4) top = r.bottom + 8;
      left = Math.max(6, Math.min(left, window.innerWidth - t.width - 6));
      tipEl.style.left = left + 'px'; tipEl.style.top = top + 'px';
    };
    document.addEventListener('pointerover', event => {
      const node = event.target.closest?.('#panel_studio [title]');
      if (!node || node === current) return;
      hide();
      if (node.closest('.rc') && !node.matches('button,summary,[role=slider]')) return;
      current = node; node.dataset.tip = node.title; node.removeAttribute('title');
      timer = setTimeout(() => show(node), 250);
    });
    document.addEventListener('pointerout', event => { if (current && !current.contains(event.relatedTarget)) hide(); });
    document.addEventListener('pointerdown', hide, true);
    document.addEventListener('scroll', hide, true);
  })();
  function applyTimelineGeometry(root) {
    if (!root) return;
    for (const sc of root.querySelectorAll('.tl-scroll')) {
      if (sc.dataset.pan) continue;
      sc.dataset.pan = '1';
      // 拖动空白处平移；竖向滚轮转为横向
      sc.addEventListener('wheel', e => {
        if (Math.abs(e.deltaY) > Math.abs(e.deltaX) && sc.scrollWidth > sc.clientWidth && !e.ctrlKey) {
          sc.scrollLeft += e.deltaY; e.preventDefault();
        }
      }, { passive: false });
      sc.addEventListener('pointerdown', e => {
        if (e.button !== 0 || e.target.closest('button,.clip,.snd,[draggable="true"],input,select,[data-ruler]')) return;
        const x0 = e.clientX, l0 = sc.scrollLeft; let moved = false;
        const move = ev => { const dx = ev.clientX - x0; if (Math.abs(dx) > 3) { moved = true; sc.classList.add('panning'); } sc.scrollLeft = l0 - dx; };
        const up = () => { sc.classList.remove('panning'); window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up);
          if (moved) sc.addEventListener('click', ev => { ev.stopPropagation(); ev.preventDefault(); }, { capture: true, once: true }); };
        window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
      });
    }
    for (const node of root.querySelectorAll('[data-pps]')) node.style.setProperty('--pps', node.dataset.pps + 'px');
    for (const node of root.querySelectorAll('[data-w]')) node.style.width = node.dataset.w + 'px';
    for (const node of root.querySelectorAll('[data-left]')) node.style.left = node.dataset.left + 'px';
  }
  function clashes(body) {
    const list = draft.bodies[body].sounds.map(s => ({ s, t: soundAt(draft, body, s) })).sort((a, b) => a.t - b.t), bad = new Set();
    for (let i = 1; i < list.length; i++) {
      if (list[i].t < list[i - 1].t + (sound(list[i - 1].s.sound)?.seconds || .5) - .02) { bad.add(list[i].s.id); bad.add(list[i - 1].s.id); }
    }
    return bad;
  }
  // Snap a sound near a block's start or end (kept as anchor/edge); otherwise it keeps an absolute time.
  function snapSound(body, s, t) {
    const tol = SNAP_PX / PPS;
    let best = null;
    for (const item of layout(draft, body)) for (const edge of ['start', 'end']) {
      const x = edge === 'end' ? item.end : item.start, d = Math.abs(t - x);
      if (d <= tol && (!best || d < best.d)) best = { d, id: item.clip.id, edge, x };
    }
    if (best) Object.assign(s, { anchor: best.id, edge: best.edge, at: Math.round(best.x * 100) / 100 });
    else { delete s.anchor; delete s.edge; s.at = Math.min(catalog.limits.sound_at?.[1] ?? 60, Math.max(0, Math.round(t * 10) / 10)); }
    return best;
  }

  const bodyHint = body => body === 'go2' ? '原地站立，只改机身姿态；左右以狗自己为准' : '底座不移动；左右为你面对 Mini 时看到的方向';
  function slots() {
    const host = el('studio_lanes');
    if (!host.querySelector('[data-lane-main]')) {
      host.innerHTML = BODIES.map(body => `<article class="lane ${body}" data-lane="${body}" aria-label="${NAME[body]} 编排">
        <div data-lane-main="${body}"></div><div class="inspector-slot" data-inspector-slot="${body}"></div><div data-lane-foot="${body}"></div></article>`).join('');
    }
    return host;
  }
  function clipHtml(body, item, span) {
    const { clip, index } = item, w = Math.max(MIN_W, (item.end - item.start) * PPS);
    const isSelected = selected && selected.body === body && selected.kind === 'clip' && selected.index === index;
    const g = clip.kind === 'gesture' ? gesture(body, clip.preset) : null, st = clipStatus(body, clip);
    const icon = g ? AL().iconHtml(g.icon, body) : `<span class="clip-glyph" aria-hidden="true">${isIdea(clip) ? '💭' : clip.kind === 'pause' ? '⏱' : '✦'}</span>`;
    const risk = g?.risk === 'high_risk'
      ? `<span class="clip-risk" title="${escapeHtml(g.agent_block_reason || '高风险动作，Agent 实机不会自动触发')}">⚠</span>`
      : g?.agent_allowed === false ? `<span class="clip-risk untested" title="${escapeHtml(g.agent_block_reason || '暂不可由 Agent 实机自动触发')}">🔒</span>` : '';
    const flag = st === 'human' ? '<span class="clip-flag human" title="实机上需要研究员人工配合">人</span>' : '';
    const rec = clip.source === 'recorded' ? '<span class="clip-flag rec" title="由录制生成">●</span>' : clip.source === 'ai_draft' ? '<span class="clip-flag ai" title="由 AI 草稿生成，已可手动修改">AI</span>' : '';
    const key = clip.key_note ? `<span class="clip-key" title="关键节点：${escapeHtml(clip.key_note)}">★</span>` : '';
    const size = w < 64 ? ' tiny' : w < 114 ? ' narrow' : '';
    return `<li class="block-item${size}" draggable="true" data-drag-body="${body}" data-drag-index="${index}" data-w="${Math.round(w)}">`
      + `<button type="button" class="clip kind-${kindClass(clip)}${isSelected ? ' selected' : ''}${g?.risk === 'high_risk' ? ' high-risk' : ''}${st === 'human' ? ' status-human' : ''}" data-body="${body}" data-index="${index}" aria-pressed="${isSelected}" title="${escapeHtml(clipLabel(body, clip))} · ${fmt(item.end - item.start)}s · 点选编辑，拖动换顺序">`
      + `<span class="clip-head">${icon}<strong>${escapeHtml(clipLabel(body, clip))}</strong>${risk}${flag}${rec}${key}</span>`
      + `<small>${clipMeta(body, clip)}</small></button>`
      + `<span class="clip-resize" data-resize-body="${body}" data-resize-index="${index}" title="拖动改时长"></span></li>`;
  }
  function trackHtml(body, span) {
    const plan = draft.bodies[body], lay = layout(draft, body), off = bodyOffset(draft, body), bad = clashes(body);
    let ticks = '';
    for (let s = 0; s <= span; s++) ticks += `<span data-left="${Math.round(s * PPS)}">${s}</span>`;
    const wait = off > 0 ? `<li class="track-wait" data-w="${Math.max(0, Math.round(off * PPS - 4))}" title="先后播放：等 ${NAME[other(body)]} 做完">等 ${NAME[other(body)]}</li>` : '';
    const sounds = plan.sounds.map((s, index) => {
      const d = sound(s.sound), t = soundAt(draft, body, s), w = Math.max(76, Math.round((d?.seconds || .5) * PPS));
      const isSelected = selected && selected.body === body && selected.kind === 'sound' && selected.index === index;
      return `<button type="button" class="snd${isSelected ? ' selected' : ''}${bad.has(s.id) ? ' clash' : ''}" data-sound-body="${body}" data-index="${index}" data-left="${Math.round((off + t) * PPS)}" data-w="${w}" aria-pressed="${isSelected}" title="${escapeHtml(d?.label)} · ${fmt(t)}s${s.anchor ? ' · 跟随动作' : ''}${bad.has(s.id) ? ' · 与另一个声音重叠' : ''}"><i aria-hidden="true">${s.anchor ? '🔗' : '♪'}</i><span>${escapeHtml(d?.label || s.sound)}</span></button>`;
    }).join('');
    const empty = !lay.length;
    const innerW = LABEL_W + Math.ceil(span) * PPS + 28;
    return `<div class="tl-scroll"><div class="tl-inner" data-w="${innerW}" data-pps="${PPS}">
      <div class="tl-row tl-ruler"><span class="track-label" aria-hidden="true">s</span><div class="tl-body" data-ruler="${body}" title="点击时间尺在左侧 3D 舞台查看该时刻姿态">${ticks}</div></div>
      <div class="tl-row"><span class="track-label" title="动作">动作</span><div class="tl-body"><ol class="clip-row block-chain${empty ? ' empty' : ''}" data-chain="${body}" aria-label="${NAME[body]} 的动作顺序">${wait}${lay.map(item => clipHtml(body, item, span)).join('')}`
        + `<li class="clip-end-slot"><span class="clip-drop-slot" data-drop-end="${body}">${empty ? '点下方积木，或拖到这里' : '＋'}</span></li></ol></div></div>
      <div class="tl-row"><span class="track-label" title="声音">声音</span><div class="tl-body tl-sounds" data-strack="${body}">${sounds || `<span class="tl-sounds-empty" data-left="${Math.round(off * PPS)}">点击下方声音依次加入，或拖到轨道任意位置</span>`}</div></div>
      <div class="tl-guide" data-guide hidden></div><div class="tl-playhead" data-playhead></div></div></div>`;
  }
  function headHtml(body) {
    const plan = draft.bodies[body], lay = layout(draft, body);
    const count = { human: 0, idea: 0 };
    lay.forEach(item => {
      const st = clipStatus(body, item.clip);
      if ((item.clip.kind !== 'pause' || isIdea(item.clip)) && (st === 'human' || st === 'idea')) count[st]++;
    });
    const tags = Object.entries(count).filter(([, n]) => n).map(([k, n]) => `<span class="st-tag ${k}" title="${STATUS[k]}">${STATUS[k]} ${n}</span>`).join('');
    const line = lay.length || plan.sounds.length ? `<span>${lay.length} 块</span><span>${fmt(bodyEnd(draft, body))}s</span>${plan.sounds.length ? '<span>♪ ' + plan.sounds.length + '</span>' : ''}` : '空轨道';
    const canRun = hasMotion(draft, body) && !studioRunBusy;
    const hw = bodyIsHardware(body);
    return `<header class="lane-head">
      <div class="lane-head-main"><span class="lane-dot" aria-hidden="true"></span><h3>${NAME[body]}</h3><span class="lane-summary" title="${escapeHtml(bodyHint(body))}">${line}</span><div class="lane-status">${tags}</div></div>
      <div class="lane-head-actions"><button type="button" class="soft lane-robot-btn" data-robot-body="${body}" ${canRun ? '' : 'disabled'} title="${hw ? `在 ${NAME[body]} 实机上运行此轨道` : `运行 ${NAME[body]} 轨道（电脑模拟）`}" aria-label="${hw ? '实机运行' : '运行'} ${NAME[body]}" data-hw="${hw}">${hw ? '🤖' : '▶'}</button></div></header>`;
  }
  function applyLaneView() {
    const host = el('studio_lanes');
    for (const body of BODIES) {
      const node = host?.querySelector(`[data-lane="${body}"]`);
      if (node) node.hidden = laneView !== 'both' && laneView !== body;
    }
    const bar = el('studio_lane_view');
    if (bar) {
      for (const btn of bar.querySelectorAll('[data-lane-view]')) {
        const active = btn.dataset.laneView === laneView;
        btn.classList.toggle('active', active);
        btn.setAttribute('aria-pressed', String(active));
      }
    }
  }
  function renderLanes() {
    const host = slots(), span = Math.max(8, Math.ceil(stageTotal(draft) + 2));
    BODIES.forEach(body => {
      const main = host.querySelector(`[data-lane-main="${body}"]`);
      const scroller = main.querySelector('.tl-scroll'), left = scroller?.scrollLeft || 0;
      main.innerHTML = headHtml(body) + `<div class="lane-tracks">${trackHtml(body, span)}</div>`;
      applyTimelineGeometry(main);
      main.querySelector('.tl-scroll').scrollLeft = left;
      const plan = draft.bodies[body], foot = host.querySelector(`[data-lane-foot="${body}"]`);
      const focus = document.activeElement?.closest?.(`[data-lane-foot="${body}"]`) ? document.activeElement.dataset : null;
      const previewBits = [plan.tone?.trim(), plan.notes?.trim()].filter(Boolean).join('，');
      const summaryMeta = previewBits ? previewBits.slice(0, 34) + (previewBits.length > 34 ? '…' : '') : '可选';
      foot.innerHTML = palette(body) + `<details class="lane-texts" data-texts-body="${body}"${laneTextsOpen[body] ? ' open' : ''}>
          <summary title="可选：语气、空间、接触、外观（同步到对话模型）">语气与空间<small>${escapeHtml(summaryMeta)}</small></summary>
          <div class="lane-texts-body">
          <label class="lane-notes"><span class="row-label">语气 / 情感</span><textarea rows="2" maxlength="200" data-tone="${body}" placeholder="${body === 'reachy' ? '例如：轻声、慢一点，带点好奇。不用写台词。' : '例如：简短、平稳，边走边说，不催促。'}">${escapeHtml(plan.tone || '')}</textarea></label>
          <label class="lane-notes"><span class="row-label">空间 / 接触 / 外观</span><textarea rows="2" maxlength="1000" data-notes="${body}" placeholder="${body === 'reachy' ? '例如：放在桌面右前方，朝向用户。' : '例如：停在用户侧前方一臂距离。'}">${escapeHtml(plan.notes)}</textarea></label>
          </div></details>
        <div class="lane-run" data-run="${body}" hidden></div>`;
      if (focus) foot.querySelector(focus.tone ? `[data-tone="${body}"]` : `[data-notes="${body}"]`)?.focus();
    });
    applyLaneView();
    renderTransport();
    renderAsk();
    renderRunState();
  }
  function palette(body) {
    const mode = palTab[body] || 'motion';
    const templates = catalog.motion_cards?.[body] || [];
    const templateIds = new Set(templates.map(t => t.id));
    const allGestures = catalog.gestures[body] || [];
    const quick = allGestures.filter(g => g.featured && !templateIds.has(g.id)).slice(0, 6);
    const tpl = templates.map(pose =>
      `<button type="button" class="palette-block ${body === 'go2' ? 'kind-pose' : 'kind-gesture'}" draggable="true" data-pick="template" data-pose="${pose.id}" data-body="${body}" aria-expanded="${adding?.body === body && adding.card.id === pose.id}" title="可调角度和速度"><span>＋ ${escapeHtml(pose.name)}</span><small>可调</small></button>`).join('');
    const pre = quick.map(g =>
      `<button type="button" class="palette-block kind-gesture" draggable="true" data-pick="gesture" data-preset="${g.id}" data-body="${body}" title="${escapeHtml(g.detail)}">${AL().iconHtml(g.icon, body)}<span>${escapeHtml(g.label)}</span><small>${fmt(g.seconds)}s</small></button>`).join('');
    const saved = savedPoses(body).map(pose =>
      `<span class="palette-saved"><button type="button" class="palette-block kind-pose" draggable="true" data-pick="saved" data-pose="${pose.id}" data-body="${body}" title="本组姿态"><span>✦ ${escapeHtml(pose.name)}</span><small>${fmt(clipSeconds(body, pose))}s</small></button><button type="button" class="pick-drop" data-drop-pose="${pose.id}" title="从本组姿态库删除" aria-label="删除姿态 ${escapeHtml(pose.name)}">✕</button></span>`).join('');
    const sounds = catalog.sounds.map(s =>
      `<button type="button" class="palette-block kind-sound" draggable="true" data-pick-sound="${s.id}" data-body="${body}" title="点击加入（跟在所选积木开头）；或拖到声音轨任意时刻"><span>♪ ${escapeHtml(s.label)}</span><small>${fmt(s.seconds)}s</small></button>`).join('');
    const motionShelf = `${tpl}${pre}${saved}`
      + `<button type="button" class="palette-block kind-pose" draggable="true" data-pick="pose" data-body="${body}" title="用调控板摆姿态，或录一段"><span>✦ 姿态</span></button>`
      + `<button type="button" class="palette-block kind-pause" draggable="true" data-pick="pause" data-body="${body}" title="原地停一下"><span>⏱ 停顿</span><small>1s</small></button>`
      + `<button type="button" class="palette-block kind-idea" draggable="true" data-pick="idea" data-body="${body}" title="机器人做不到或还没想好怎么做时，先写下想法"><span>💭 设想</span></button>`
      + `<button type="button" class="palette-block kind-library" data-open-studio-library="${body}" aria-haspopup="dialog" title="全部 ${allGestures.length} 个动作，可分类搜索与预览"><span>📚 动作库</span><small>${allGestures.length}</small></button>`;
    const pending = mode === 'motion' && adding?.body === body ? `<section class="motion-add-card" aria-label="设置动作">
      <h4>${escapeHtml(adding.card.name)}</h4>
      ${cardControls(adding.card, adding.angle, adding.speed)}
      <div class="row motion-add-actions"><button type="button" class="soft" data-cancel-motion-card>取消</button>
        <button type="button" class="primary" data-add-motion-card>添加</button></div>
    </section>` : '';
    return `<div class="block-palette" role="group" aria-label="为 ${NAME[body]} 拼装积木">
      <div class="pal-row">
        <div class="segmented compact pal-switch" role="group" aria-label="积木类型">
          <button type="button" data-pal-body="${body}" data-pal-tab="motion" class="${mode === 'motion' ? 'active' : ''}" aria-pressed="${mode === 'motion'}">动作</button>
          <button type="button" data-pal-body="${body}" data-pal-tab="sound" class="${mode === 'sound' ? 'active' : ''}" aria-pressed="${mode === 'sound'}">声音</button>
        </div>
        <div class="palette-shelf">${mode === 'sound' ? sounds : motionShelf}</div>
      </div>
    </div>${pending}`;
  }
  function openStudioLibrary(body, agentFilter = 'all') {
    if (!catalog || !AL()) return;
    AL().open({
      mode: 'pick',
      body,
      agentFilter,
      items: catalog.gestures[body] || [],
      categories: catalog.gesture_categories?.[body] || [],
      recommended: catalog.recommended?.[body] || [],
      go2MoveAllowed: !!status?.robot?.go2_move_allowed,
      onMoveAllowed: body === 'go2' ? async enabled => {
        await api('motion', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: 'go2_move_allowed', enabled }) });
        await load(false);
        notice(enabled ? '已解锁 Go2 实机微步位移（请确认场地空旷）。' : '已关闭 Go2 实机微步位移。');
      } : null,
      onPick: item => {
        if (draft.bodies[body].clips.length >= catalog.limits.clips) {
          setStatus(`每个身体最多 ${catalog.limits.clips} 块积木。`);
          return false;
        }
        insertClip(body, { id: uid(), kind: 'gesture', preset: item.id, repeat: 1 }, null);
        return true;
      },
    });
  }
  function cardControls(card, angle, speed) {
    const minAngle = catalog.card_angle[0];
    const maxAngle = card.hardware_max_angle;
    const [minSpeed, maxSpeed] = catalog.card_speed;
    const label = card.id === 'lean' ? '目标倾角' : '目标总摆幅';
    return `<div class="motion-card-controls">
      <label class="axis"><span>${label}</span><input type="range" min="${minAngle}" max="${maxAngle}" step="1" data-card-angle value="${angle}"><output>${angle}°</output></label>
      <label class="axis"><span>动作速度</span><input type="range" min="${minSpeed}" max="${maxSpeed}" step="0.05" data-card-speed value="${speed}"><output>${speed}×</output></label>
    </div><p class="hint" data-card-limit>${cardLimit(card, angle)}</p>`;
  }
  function cardLimit(card, angle) {
    if (card.hardware_max_angle >= catalog.card_angle[1]) return '';
    return angle > card.hardware_max_angle
      ? `${angle}° 仅可屏幕预览，实机上限 ${card.hardware_max_angle}°。`
      : `实机上限 ${card.hardware_max_angle}°。`;
  }
  function readCardControl(event, state, card) {
    const target = event.target;
    const field = target.hasAttribute('data-card-angle') ? 'angle'
      : target.hasAttribute('data-card-speed') ? 'speed' : null;
    if (!field) return false;
    state[field] = Number(target.value);
    target.parentElement.querySelector('output').textContent = target.value + (field === 'angle' ? '°' : '×');
    target.closest('.motion-card-controls').nextElementSibling.textContent = cardLimit(card, state.angle);
    return true;
  }
  function escapeHtml(text) { return String(text ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])); }

  // ---------------------------------------------------------------- render: inspector (under the selected body)
  const MC = () => window.MiniController;
  const aiOn = () => status?.ai?.enabled !== false;
  const REC_HZ = 25;
  let poseMode = 'pose', rec = null;
  const takes = { reachy: [], go2: [] };
  const iconBtn = (attrs, glyph, label, cls = 'soft') => `<button type="button" class="icon-btn ${cls}" ${attrs} title="${label}" aria-label="${label}">${glyph}</button>`;
  const info = text => `<span class="info-tip" tabindex="0" title="${escapeHtml(text)}" aria-label="${escapeHtml(text)}">ⓘ</span>`;
  const range = (label, attrs, value, out) => `<label class="axis"><span>${label}</span><input type="range" ${attrs} value="${value}"><output>${out}</output></label>`;
  function inspectorHead(body, kind, index, item, list) {
    const st = kind === 'clip' ? clipStatus(body, item) : null;
    const runnable = kind === 'clip' && (item.kind === 'gesture' || item.kind === 'pose');
    const hw = bodyIsHardware(body);
    const runHere = runnable
      ? `<button type="button" class="icon-btn soft insp-run-btn${hw ? ' hw' : ''}" data-run-from-here ${studioRunBusy ? 'disabled' : ''} title="从这一块开始运行${hw ? '（实机会动）' : '（电脑模拟）'}" aria-label="从这一块开始运行">▶</button>`
      : '';
    const preview = runnable ? iconBtn('data-preview-selected', '▷', '屏幕预览这一块') : '';
    const menu = kind === 'sound' ? `<details class="insp-menu"><summary class="icon-btn soft" title="更多操作" aria-label="更多操作">⋯</summary><div class="insp-menu-list"><button type="button" data-remove class="danger-text solo"><i>🗑</i>删除</button></div></details>` : `<details class="insp-menu"><summary class="icon-btn soft" title="更多操作" aria-label="更多操作">⋯</summary><div class="insp-menu-list">
        <button type="button" data-move="-1" ${index === 0 ? 'disabled' : ''}><i>←</i>前移</button>
        <button type="button" data-move="1" ${index === list.length - 1 ? 'disabled' : ''}><i>→</i>后移</button>
        <button type="button" data-duplicate><i>⧉</i>复制</button>
        <button type="button" data-remove class="danger-text"><i>🗑</i>删除</button></div></details>`;
    const isPause = kind === 'clip' && item.kind === 'pause' && !isIdea(item);
    const tools = kind === 'sound'
      ? soundWhen(body, item) + '<span class="insp-gap"></span>' + iconBtn('data-listen', '🔊', '试听') + menu
      : runHere + preview + menu;
    const nameHtml = kind === 'sound' ? soundInline(body, item)
      : item.kind === 'pose' && !item.template
        ? `<input class="insp-name" maxlength="40" data-field="name" value="${escapeHtml(item.name)}" aria-label="积木名称" title="点击改名">`
        : escapeHtml(clipLabel(body, item));
    const order = kind === 'sound' ? '' : `<span class="insp-order" title="第 ${index + 1} 块">${index + 1}</span>`;
    const isGesture = kind === 'clip' && item.kind === 'gesture';
    const showTag = st && st !== 'robot' && STATUS[st] !== clipLabel(body, item);
    return `<div class="inspector-head"><h3>${order}${nameHtml}${showTag ? `<span class="st-tag ${st}">${STATUS[st]}</span>` : ''}${isGesture ? gestureSub(body, item) : ''}</h3>
      <div class="insp-tools">${isGesture ? gestureStepper(body, item) + '<span class="insp-gap"></span>' : ''}${isPause ? pauseInline(item) + '<span class="insp-gap"></span>' : ''}${tools}${iconBtn('data-close', '✕', '收起')}</div></div>`;
  }
  function soundInline(body, item) {
    const choices = catalog.sounds.map(s => `<option value="${s.id}" ${s.id === item.sound ? 'selected' : ''}>♪ ${escapeHtml(s.label)}　${fmt(s.seconds)}s</option>`).join('');
    const speaker = `声音从 ${NAME[body]}${bodyIsHardware(body) ? ' 的机身扬声器' : '（排练时用这台电脑）'}播放；与说话重叠时可能被跳过，会记入演绎记录。拖到动作开头或结尾附近会自动对齐。`;
    return `<select class="insp-sound" data-field="sound" aria-label="选择声音" title="${escapeHtml(speaker)}">${choices}</select>`;
  }
  function soundWhen(body, item) {
    const anchor = item.anchor ? layout(draft, body).find(x => x.clip.id === item.anchor) : null;
    if (anchor) {
      const where = `跟随第 ${anchor.index + 1} 块「${clipLabel(body, anchor.clip)}」的${item.edge === 'end' ? '结束' : '开始'}`;
      return `<span class="insp-anchor" title="${escapeHtml(where)}">🔗 ${fmt(soundAt(draft, body, item))}s</span>${iconBtn('data-unanchor', '⇥', '解除跟随，改为固定时刻')}`;
    }
    return `<div class="insp-inline">${range('<span title="响起时刻">⏱</span>', `min="0" max="${catalog.limits.sound_at?.[1] ?? 60}" step="0.1" data-field="at"`, item.at, fmt(item.at) + ' 秒')}</div>`;
  }
  function pauseInline(item) {
    return `<div class="insp-inline">${range('<span title="停顿多久">⏱</span>', 'min="0.1" max="15" step="0.1" data-field="seconds"', item.seconds, fmt(item.seconds) + ' 秒')}</div>`;
  }
  function soundEditor() { return ''; }
  function gestureStepper(body, item) {
    const max = catalog.limits.repeat?.[1] ?? 4;
    return `<div class="stepper" title="重复次数"><button type="button" class="soft" data-repeat="-1" aria-label="少一次" title="少重复一次" ${item.repeat <= 1 ? 'disabled' : ''}>−</button><output>×${item.repeat}</output><button type="button" class="soft" data-repeat="1" aria-label="多一次" title="多重复一次" ${item.repeat >= max ? 'disabled' : ''}>＋</button><small class="stepper-total" title="总时长">${fmt(clipSeconds(body, item))}s</small></div>`;
  }
  function gestureSub(body, item) {
    const g = gesture(body, item.preset);
    const tip = '预设动作按录好的样子执行，只能重复；想调角度与快慢请使用「自定义姿态」。' + (g?.mapping === 'move' ? ' 位移动作实机需人工确认场地。' : '');
    const detail = (g?.detail || '').trim().replace(/^「|」$/g, '');
    return detail ? `<span class="insp-sub" title="${escapeHtml(tip)}">「${escapeHtml(detail)}」</span>` : '';
  }
  function gestureEditor() { return ''; }
  function ideaEditor(body, item) {
    return `<div class="insp-idea"><textarea data-field="idea" rows="2" maxlength="${catalog.limits.idea || 300}" placeholder="想让它做什么？例如：慢慢转过来，像是认真看着对方" aria-label="想让它做什么" title="机器人现在做不到、或还没想好怎么做，都可以先写下来；实机在这段时间原地不动">${escapeHtml(item.idea)}</textarea>
      <div class="insp-col">${range('<span title="这段设想大约持续多久">⏱</span>', 'min="0.5" max="15" step="0.5" data-field="seconds"', item.seconds, fmt(item.seconds) + ' 秒')}
        <div class="segmented compact" role="group" aria-label="执行方式">${[['', '只是设想', '机器人暂不执行'], ['human', '需人工配合', '现场由人配合完成']].map(([k, l, t]) => `<button type="button" data-needs="${k}" title="${t}" class="${(item.needs || '') === k ? 'active' : ''}" aria-pressed="${(item.needs || '') === k}">${l}</button>`).join('')}</div></div></div>`;
  }
  function frameStrip(body, item) {
    const frame = item.frames[frameIndex], max = catalog.limits.frames || 8;
    const frames = item.frames.map((f, i) => `<button type="button" class="keyframe${i === frameIndex ? ' active' : ''}" data-frame="${i}" aria-pressed="${i === frameIndex}" title="姿态 ${i + 1}，${fmt(f.seconds)} 秒">${i + 1}<small>${fmt(f.seconds)}s</small></button>`).join('')
      + `<button type="button" class="keyframe add" data-frame-add ${item.frames.length >= max ? 'disabled' : ''} title="加一个姿态" aria-label="加一个姿态">＋</button>`
      + (item.return_to_rest ? `<span class="keyframe rest" title="结束时回到中立，可在「速度、幅度与回中」里关闭">回中<small>${fmt(catalog.rest_seconds)}s</small></span>` : '');
    return `<div class="frame-strip"><div class="keyframes" role="group" aria-label="关键姿态">${frames}</div>
      ${range('<span title="到达这个姿态的用时">⏱</span>', 'min="0.1" max="5" step="0.1" data-frame-seconds', frame.seconds, fmt(frame.seconds) + ' 秒')}
      <div class="frame-tools" aria-label="姿态 ${frameIndex + 1} 的操作"><button type="button" data-frame-move="-1" ${frameIndex === 0 ? 'disabled' : ''} title="姿态 ${frameIndex + 1} 前移" aria-label="姿态前移">←</button><button type="button" data-frame-move="1" ${frameIndex === item.frames.length - 1 ? 'disabled' : ''} title="姿态 ${frameIndex + 1} 后移" aria-label="姿态后移">→</button><button type="button" data-frame-copy ${item.frames.length >= max ? 'disabled' : ''} title="复制姿态 ${frameIndex + 1}" aria-label="复制姿态">⧉</button><button type="button" data-frame-delete ${item.frames.length <= 1 ? 'disabled' : ''} class="danger-text" title="删除姿态 ${frameIndex + 1}" aria-label="删除姿态">🗑</button></div></div>`;
  }
  function spark(take, body) {
    const key = body === 'go2' ? 'pitch' : 'yaw', pts = take.trace, n = pts.length;
    if (n < 2) return '';
    const d = pts.map((p, i) => `${i ? 'L' : 'M'}${(i / (n - 1) * 84).toFixed(1)} ${(10 - (p[key] || 0) / 4).toFixed(1)}`).join('');
    return `<svg class="rc-spark" viewBox="0 0 84 20" aria-hidden="true"><path d="${d}"/></svg>`;
  }
  function recPanel(body, item) {
    const on = rec?.clipId === item.id, list = takes[body].filter(t => t.clipId === item.id);
    return `<div class="rc-rec"><button type="button" class="${on ? 'rc-rec-btn on' : 'soft rc-rec-btn'}" data-rec>${on ? '■ 停止' : '● 录制'}</button>
      <span class="hint" data-rec-hint>${on ? '录制中… 在调控板上做一遍动作' : '只录「录制」到「停止」之间；选 ★ 的一段变成这块积木'}</span></div>
      ${list.length ? `<ol class="rc-takes">${list.map((t, i) => `<li class="${t.used ? 'used' : ''}"><b>${i + 1}</b>${spark(t, body)}<span class="grow-min">${fmt(t.seconds)} 秒 · ${t.frames.length} 个姿态</span>${iconBtn(`data-take-play="${t.id}"`, '▶', '看这一段')}${iconBtn(`data-take-use="${t.id}"`, t.used ? '★' : '☆', t.used ? '正在使用' : '用这一段', t.used ? 'primary' : 'soft')}</li>`).join('')}</ol>` : ''}`;
  }
  function poseEditor(body, item) {
    frameIndex = Math.min(frameIndex, item.frames.length - 1);
    const orient = body === 'go2' ? '左右以狗自己为准；四脚不动，只改机身姿态' : '左右为你面对 Mini 时看到的方向；底座不移动';
    const describe = aiOn() ? `<details class="rc-describe-wrap"><summary title="AI 草稿：用一句话生成姿态" aria-label="用一句话生成姿态草稿">✨</summary><div class="rc-describe"><input data-describe maxlength="120" placeholder="例：慢慢抬头，再歪一下" aria-label="用一句话描述动作"><button type="button" class="soft" data-describe-go title="AI 只把这句话翻译成关键姿态，不做评价；调用会记录">生成</button></div></details>` : '';
    const ctrl = MC();
    const ctrlHtml = ctrl ? ctrl.html(body, catalog) : '<p class="hint">姿态调控板未加载，请刷新页面。</p>';
    return `<div class="pose-tools"><div class="segmented compact" role="tablist" aria-label="编辑方式">
        <button type="button" role="tab" data-pose-mode="pose" class="${poseMode === 'pose' ? 'active' : ''}" aria-selected="${poseMode === 'pose'}">摆姿态</button>
        <button type="button" role="tab" data-pose-mode="rec" class="${poseMode === 'rec' ? 'active' : ''}" aria-selected="${poseMode === 'rec'}">● 录制</button></div>
        <button type="button" class="icon-btn soft pose-reset-btn" data-zero title="当前姿态回中" aria-label="当前姿态回中">⟲</button>
        ${describe}<details class="pose-more"><summary title="设置：整体速度、幅度、结束回中" aria-label="速度、幅度与回中">⚙</summary><div class="pose-global">
        ${range('整体速度', 'min="0.5" max="2" step="0.05" data-field="speed"', item.speed, item.speed + '×')}
        ${range('整体幅度', 'min="0.25" max="1.5" step="0.05" data-field="amplitude"', item.amplitude, Math.round(item.amplitude * 100) + '%')}
        <label class="check"><input type="checkbox" data-field="return_to_rest" ${item.return_to_rest ? 'checked' : ''}><span>结束时回到中立</span></label>
        <button type="button" class="soft" data-keep-pose>☆ 存到本组姿态库</button></div></details></div>
      <div class="rc" title="${escapeHtml(orient + '。调节时左侧 3D 舞台会同步姿态。')}"><div data-rc>${ctrlHtml}</div></div>
      ${poseMode === 'rec' ? recPanel(body, item) : frameStrip(body, item)}
`;
  }
  function renderInspector() {
    const node = el('studio_inspector'), item = selectedItem();
    if (!item) {
      node.hidden = true; node.innerHTML = '';
      if (!preview) stage3D()?.clearAllPreview();
      return;
    }
    const { body, kind, index } = selected;
    const slot = slots().querySelector(`[data-inspector-slot="${body}"]`);
    if (node.parentElement !== slot) slot.append(node);
    node.classList.toggle('go2', body === 'go2');
    node.hidden = false;
    const list = draft.bodies[body][kind === 'sound' ? 'sounds' : 'clips'];
    let html;
    if (kind === 'sound') html = soundEditor(body, item);
    else if (item.kind === 'gesture') html = gestureEditor(body, item);
    else if (isIdea(item)) html = ideaEditor(body, item);
    else if (item.kind === 'pause') html = '';
    else if (item.template && motionCard(body, item.template)) html = cardControls(motionCard(body, item.template), item.angle, item.speed) + `<p class="insp-note"><button type="button" class="soft mini-btn" data-expand-template>展开为调控板，逐个调姿态</button></p>`;
    else html = poseEditor(body, item);
    const key = kind === 'sound' ? '' : `<label class="key-note"><span title="关键节点：这一块想起什么作用？填了会在积木上标 ★">★</span><input maxlength="200" data-field="key_note" value="${escapeHtml(item.key_note || '')}" placeholder="关键节点备注" aria-label="关键节点说明"></label>`;
    node.innerHTML = inspectorHead(body, kind, index, item, list) + html + key;
    const rc = node.querySelector('[data-rc]');
    const ctrl = MC();
    if (rc && ctrl) {
      const sync = () => {
        const cur = selectedItem(), frame = cur?.frames?.[frameIndex];
        if (!frame) return;
        ctrl.sync(rc, body, catalog, frame);
        if (!preview) drivePose(body, { ...ZERO, ...frame }, clipLabel(body, cur));
      };
      sync();
      ctrl.bind(rc, body, catalog, (patch, final) => {
        const cur = selectedItem();
        if (!cur || cur.kind !== 'pose') return;
        if (Object.keys(patch).length) {
          const frame = cur.frames[frameIndex];
          Object.assign(frame, ctrl.apply(frame, patch, body, catalog));
          if (rec?.clipId === cur.id) rec.live = { ...frame };
          sync();
        }
        if (final && !rec) { changed(); scheduleLanes(); }
      });
    } else if (!preview && (kind !== 'clip' || item.kind !== 'pose')) {
      stage3D()?.clearAllPreview();
    }
  }
  function renderAll() { renderTop(); renderLanes(); renderInspector(); }
  const scheduleLanes = () => { clearTimeout(scheduleLanes.timer); scheduleLanes.timer = setTimeout(renderLanes, 200); };

  // ---------------------------------------------------------------- recorded takes (controller trace, kept as research data)
  function simplify(trace, body) {
    const keys = axisKeys(body), dt = 1 / REC_HZ, out = [], max = catalog.limits.frames || 8;
    let lastT = 0, last = trace[0] || {};
    trace.forEach((p, i) => {
      const t = i * dt, moved = keys.some(k => Math.abs((p[k] || 0) - (last[k] || 0)) >= 4);
      if ((moved && t - lastT >= .25) || i === trace.length - 1) {
        out.push({ ...Object.fromEntries(keys.map(k => [k, Math.round(p[k] || 0)])), seconds: Math.min(5, Math.max(.1, Math.round((t - lastT) * 10) / 10)) });
        lastT = t; last = p;
      }
    });
    return out.length ? out.slice(0, max) : [{ ...Object.fromEntries(keys.map(k => [k, 0])), seconds: .8 }];
  }
  function toggleRec(body, item) {
    if (rec) {
      clearInterval(rec.timer);
      const seconds = (performance.now() - rec.start) / 1000;
      item.frames = rec.saved;
      const take = { id: uid(), clipId: item.id, seconds, trace: rec.trace, frames: simplify(rec.trace, body), used: false };
      takes[body].push(take);
      rec = null;
      post({ action: 'take', body, take_id: take.id, clip_id: item.id, seconds: Math.min(60, seconds), trace: take.trace.slice(0, REC_HZ * 30), frames: take.frames, used: false })
        .catch(error => notice('录制没有记入研究记录：' + error.message, true));
      setStatus(`录了一段 ${fmt(seconds)} 秒。点 ☆ 用这一段。`);
      renderInspector();
      return;
    }
    rec = { body, clipId: item.id, start: performance.now(), trace: [], saved: clone(item.frames), live: { ...item.frames[frameIndex] } };
    rec.timer = setInterval(() => {
      if (rec.trace.length >= REC_HZ * 30) return toggleRec(body, item);
      rec.trace.push({ ...rec.live });
      const hint = el('studio_inspector').querySelector('[data-rec-hint]');
      if (hint) hint.textContent = `录制中 ${fmt((performance.now() - rec.start) / 1000)} 秒 · 在调控板上做动作`;
    }, 1000 / REC_HZ);
    renderInspector();
  }
  function useTake(body, item, id) {
    const take = takes[body].find(t => t.id === id);
    if (!take) return;
    takes[body].forEach(t => { if (t.clipId === item.id) t.used = t.id === id; });
    item.frames = clone(take.frames); item.source = 'recorded'; item.take = id; frameIndex = 0;
    post({ action: 'take_use', body, take_id: id, clip_id: item.id }).catch(() => {});
    changed(); renderLanes(); renderInspector();
    previewSingle(body, item);
  }
  async function describe(body, item, input, button) {
    const text = input.value.trim();
    if (!text) { input.focus(); return; }
    button.disabled = true; button.textContent = '…';
    try {
      const { frames } = await post({ action: 'ai_describe', body, text });
      const cur = selectedItem();
      if (cur !== item) return;
      item.frames = frames; item.source = 'ai_draft'; delete item.take; frameIndex = 0;
      changed(); renderLanes(); renderInspector();
      setStatus('已按描述生成草稿，可以继续在调控板上改。');
      previewSingle(body, item);
    } catch (error) { setStatus(error.message); notice(error.message, true); }
    finally { if (button.isConnected) { button.disabled = false; button.textContent = '✨ 草稿'; } }
  }

  // ---------------------------------------------------------------- stage: one play control for both bodies
  const stageFigures = body => figures(body);
  function setPlayhead(t) {
    for (const body of BODIES) {
      const head = el('studio_lanes').querySelector(`[data-lane="${body}"] [data-playhead]`);
      if (!head) continue;
      head.classList.toggle('on', t != null);
      if (t != null) head.style.left = LABEL_W + t * PPS + 'px';
    }
  }
  function stageNow(body, text) {
    const node = el('studio_stage_' + body);
    if (node) { node.textContent = text || '静止'; node.toggleAttribute('data-on', !!text); }
  }
  function renderTransport() {
    const total = stageTotal(draft);
    if (!preview) el('studio_time').textContent = `${fmt(total)}s`;
    for (const b of el('studio_play_mode').querySelectorAll('[data-play-mode]')) {
      b.classList.toggle('active', b.dataset.playMode === playMode); b.setAttribute('aria-pressed', b.dataset.playMode === playMode);
    }
    const runBoth = el('studio_run_both');
    if (runBoth) {
      const anyMotion = BODIES.some(b => hasMotion(draft, b));
      const bothMotion = BODIES.every(b => hasMotion(draft, b));
      runBoth.disabled = studioRunBusy || !anyMotion;
      if (bothMotion) {
        const s = window.workbenchState;
        const rHw = stateBodyIsHardware(s, 'reachy'), gHw = stateBodyIsHardware(s, 'go2');
        runBoth.textContent = rHw && gHw ? '🤖 双机实机运行' : '▶ 双机运行';
      } else {
        const only = BODIES.find(b => hasMotion(draft, b));
        runBoth.textContent = only ? `${bodyIsHardware(only) ? '🤖' : '▶'} ${NAME[only]} ${bodyIsHardware(only) ? '实机运行' : '运行'}` : '▶ 双机运行';
      }
    }
    const runStop = el('studio_run_stop');
    if (runStop) runStop.hidden = !studioRunBusy;
  }
  function poseOnStage(body, t) {
    const item = schedule(draft, body).clips.find(x => t >= x.start && t < x.end);
    const label = item ? clipLabel(body, item.clip) : '';
    drivePose(body, item ? poseAt(body, item, t) : ZERO, label);
    stageNow(body, label);
    highlight(body, item ? item.index : null);
    return item;
  }
  async function playStage() {
    stopPreview();
    const gen = playGen;
    const targets = BODIES.filter(body => hasMotion(draft, body));
    if (!targets.length) { setStatus('先给身体添加动作或声音，再预览。'); return; }
    const design = clone(draft), rate = el('studio_slow').checked ? .5 : 1, total = stageTotal(design);
    const runs = {};
    for (const body of targets) {
      post({ action: 'preview', phase: 'started', body, trigger_text: '', from_clip: 0, ...designRef(design, draftRef()) })
        .then(r => { runs[body] = r.run_id; }).catch(error => notice('预览记录未保存：' + error.message, true));
    }
    el('studio_play').textContent = '■'; el('studio_play').title = '停止'; el('studio_play').setAttribute('aria-label', '停止');
    el('studio_stop').disabled = false;
    const result = await new Promise(resolve => {
      const token = { stopped: false }, played = new Set(), start = performance.now();
      preview = token;
      const tick = now => {
        if (token.stopped) { if (preview === token) preview = null; return resolve('stopped'); }
        const t = (now - start) / 1000 * rate;
        for (const body of BODIES) {
          const local = t - bodyOffset(design, body);
          poseOnStage(body, local);
          for (const s of design.bodies[body].sounds) {
            if (local >= soundAt(design, body, s) && !played.has(s.id)) {
              played.add(s.id); playSound(s.sound);
              const node = el('studio_lanes').querySelector(`.snd[data-sound-body="${body}"][data-index="${design.bodies[body].sounds.indexOf(s)}"]`);
              if (node) { node.classList.add('playing'); setTimeout(() => node.classList.remove('playing'), (sound(s.sound)?.seconds || .5) * 1000 / rate); }
            }
          }
        }
        setPlayhead(t);
        el('studio_time').textContent = `${fmt(Math.min(t, total))} / ${fmt(total)}s`;
        if (t >= total) { if (preview === token) preview = null; return resolve('completed'); }
        requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    });
    for (const body of targets) {
      const send = () => runs[body] && post({ action: 'preview', phase: result, body, run_id: runs[body] }).catch(() => {});
      runs[body] ? send() : setTimeout(send, 600);
    }
    if (gen !== playGen) return;
    resetStage();
    setStatus(result === 'completed' ? '3D 预览完成。' : '已停止。');
  }
  function resetStage() {
    BODIES.forEach(body => { clearPose(body); stageNow(body, ''); highlight(body, null); });
    setPlayhead(null);
    el('studio_play').textContent = '▶'; el('studio_play').title = '在左侧 3D 舞台预览（空格）'; el('studio_play').setAttribute('aria-label', '3D 预览');
    el('studio_stop').disabled = true;
    renderTransport();
  }
  function seek(t) {
    stopPreview();
    BODIES.forEach(body => poseOnStage(body, t - bodyOffset(draft, body)));
    setPlayhead(t);
    el('studio_time').textContent = `${fmt(t)} / ${fmt(stageTotal(draft))}s`;
  }
  function previewSingle(body, item, isSound = false) {
    const single = { ...blankDraft(), bodies: { reachy: blankBody(), go2: blankBody() } };
    if (isSound) single.bodies[body].sounds = [{ ...item, at: 0, anchor: undefined }]; else single.bodies[body].clips = [item];
    stopPreview();
    const gen = playGen;
    el('studio_stop').disabled = false;
    animate(single, body, (active, elapsed, total) => setStatus(`${NAME[body]} · ${clipLabel(body, item.kind ? item : { kind: 'pause' })} · ${fmt(elapsed)} / ${fmt(total)}s`))
      .then(() => {
        if (gen !== playGen) return;
        el('studio_stop').disabled = true;
        clearPose(body);
        const cur = selectedItem();
        if (cur && selected?.body === body && selected?.kind === 'clip' && cur.kind === 'pose' && cur.frames?.[frameIndex]) {
          drivePose(body, { ...ZERO, ...cur.frames[frameIndex] }, clipLabel(body, cur));
        }
      });
  }
  el('studio_play').onclick = () => preview ? (stopPreview(), resetStage()) : playStage();
  el('studio_play_mode').addEventListener('click', event => {
    const b = event.target.closest('[data-play-mode]');
    if (!b || b.dataset.playMode === playMode) return;
    playMode = b.dataset.playMode; stopPreview(); resetStage(); renderLanes();
  });
  el('studio_lane_view')?.addEventListener('click', event => {
    const b = event.target.closest('[data-lane-view]');
    if (!b || b.dataset.laneView === laneView) return;
    laneView = b.dataset.laneView;
    applyLaneView();
  });
  document.addEventListener('keydown', event => {
    if (el('panel_studio').hidden || document.querySelector('dialog[open]')) return;
    if (event.target.closest('input,textarea,select,[contenteditable],[role=slider]')) return;
    if (event.key === ' ' && !event.target.closest('button')) { event.preventDefault(); el('studio_play').click(); }
    if (event.key === 'Escape' && selected) { selected = null; renderLanes(); renderInspector(); }
    if ((event.key === 'Backspace' || event.key === 'Delete') && selected && !event.target.closest('button')) { event.preventDefault(); removeSelected(); }
  });

  // ---------------------------------------------------------------- AI open questions (only after both drafts, only on request)
  function renderAsk() {
    const btn = el('studio_ask_go');
    if (el('studio_ai_toggle')) el('studio_ai_toggle').checked = aiOn();
    if (!btn) return;
    btn.hidden = !aiOn();
    const both = BODIES.every(body => draft.bodies[body].clips.length);
    btn.disabled = !both;
    btn.title = both ? 'AI 只提两个开放问题，不推荐、不评价；调用会记录' : '两个身体都有草稿后才能打开';
  }
  el('studio_ask_go').onclick = async () => {
    const button = el('studio_ask_go'), out = el('studio_ask_out');
    button.disabled = true;
    try {
      const { questions } = await post({ action: 'ai_ask', design: clean(draft) });
      out.innerHTML = questions.map(q => `<li>${escapeHtml(q)}</li>`).join('');
      out.hidden = false;
    } catch (error) { setStatus(error.message); notice(error.message, true); }
    finally { renderAsk(); }
  };
  el('studio_ai_toggle')?.addEventListener('change', async event => {
    try { const res = await post({ action: 'ai_toggle', enabled: event.target.checked }); status.ai = res.ai; renderLanes(); renderInspector(); }
    catch (error) { event.target.checked = !event.target.checked; notice(error.message, true); }
  });

  // ---------------------------------------------------------------- editing events
  el('studio_intent').addEventListener('input', event => { draft.intent = event.target.value; changed(); scheduleRehearsalSync(); });
  el('studio_name').addEventListener('input', event => { draft.name = event.target.value; changed(); scheduleRehearsalSync(); });
  el('studio_moment')?.addEventListener('change', event => { draft.moment = event.target.value; changed(); });
  for (const field of ['continuity', 'alternatives']) {
    el('studio_' + field).addEventListener('input', event => { draft[field] = event.target.value; changed(); });
  }
  el('studio_lanes').addEventListener('toggle', event => {
    const d = event.target;
    if (d?.matches?.('details.lane-texts[data-texts-body]')) laneTextsOpen[d.dataset.textsBody] = d.open;
  }, true);
  el('studio_lanes').addEventListener('input', event => {
    if (event.target.closest('#studio_inspector')) return;
    if (adding && readCardControl(event, adding, adding.card)) return;
    const { notes, tone } = event.target.dataset;
    if (notes) { draft.bodies[notes].notes = event.target.value; changed(); scheduleRehearsalSync(); }
    if (tone) { draft.bodies[tone].tone = event.target.value; changed(); scheduleRehearsalSync(); }
  });
  let suppressSoundClick = false;
  el('studio_lanes').addEventListener('click', event => {
    if (event.target.closest('#studio_inspector')) return;
    const ruler = event.target.closest('[data-ruler]');
    if (ruler) { seek(Math.max(0, (event.clientX - ruler.getBoundingClientRect().left) / PPS)); return; }
    const target = event.target.closest('button');
    if (!target) return;
    if (target.dataset.robotBody) return runLaneOnRobot(target.dataset.robotBody, 0);
    if (target.dataset.palTab && target.dataset.palBody) {
      if (palTab[target.dataset.palBody] !== target.dataset.palTab) {
        palTab[target.dataset.palBody] = target.dataset.palTab;
        if (target.dataset.palTab === 'sound' && adding?.body === target.dataset.palBody) adding = null;
        renderLanes();
      }
      return;
    }
    if (target.hasAttribute('data-cancel-motion-card')) { adding = null; renderLanes(); return; }
    if (target.hasAttribute('data-add-motion-card') && adding) {
      const { body, card, angle, speed, insertAt } = adding;
      return insertClip(body, { id: uid(), kind: 'pose', name: card.name, template: card.id,
        angle, speed, frames: cardFrames(card, angle), return_to_rest: true, amplitude: 1 }, insertAt);
    }
    if (target.dataset.fold) { folded[target.dataset.fold] = !folded[target.dataset.fold]; renderLanes(); return; }
    if (target.dataset.openStudioLibrary) return openStudioLibrary(target.dataset.openStudioLibrary);
    if (target.dataset.dropPose) return dropPose(target.dataset.dropPose);
    if (target.dataset.pickSound) return addSound(target.dataset.body, target.dataset.pickSound);
    if (target.dataset.pick) return addClip(target.dataset.body, target.dataset.pick, target.dataset.preset, target.dataset.pose);
    if (target.classList.contains('clip')) { toggleSelect(target.dataset.body, 'clip', Number(target.dataset.index)); return; }
    if (target.dataset.soundBody) {
      if (suppressSoundClick) return;
      toggleSelect(target.dataset.soundBody, 'sound', Number(target.dataset.index));
      return;
    }
  });
  function toggleSelect(body, kind, index) {
    if (selected && selected.body === body && selected.kind === kind && selected.index === index) { selected = null; renderLanes(); renderInspector(); return; }
    select(body, kind, index);
    const item = selectedItem();
    if (kind === 'sound') playSound(item.sound);
    else if (item.kind === 'gesture' || item.kind === 'pose') previewSingle(body, item);
  }

  // Drag: palette → motion track / sound track; reorder inside the motion track.
  let dragState = null;
  function clearDropIndicators() {
    for (const node of el('studio_lanes').querySelectorAll('.drop-before,.drop-after,.drag-over-end,.drag-over,.dragging')) {
      node.classList.remove('drop-before', 'drop-after', 'drag-over-end', 'drag-over', 'dragging');
    }
  }
  const laneOf = node => node.closest('[data-lane]')?.dataset.lane;
  function dropIndex(chain, x) {
    const items = [...chain.querySelectorAll('.block-item')];
    const i = items.findIndex(li => { const r = li.getBoundingClientRect(); return x < r.left + r.width / 2; });
    return i < 0 ? items.length : i;
  }
  el('studio_lanes').addEventListener('dragstart', event => {
    if (event.target.closest('[data-resize-body]')) { event.preventDefault(); return; }
    const item = event.target.closest('.block-item');
    const pal = event.target.closest('.palette-block[draggable]');
    if (item) {
      dragState = { mode: 'move', body: item.dataset.dragBody, from: Number(item.dataset.dragIndex) };
      item.classList.add('dragging');
    } else if (pal) {
      dragState = { mode: 'add', body: pal.dataset.body, kind: pal.dataset.pick, preset: pal.dataset.preset, pose: pal.dataset.pose, sound: pal.dataset.pickSound };
    } else return;
    event.dataTransfer.effectAllowed = dragState.mode === 'move' ? 'move' : 'copy';
    event.dataTransfer.setData('text/plain', 'block');
  });
  el('studio_lanes').addEventListener('dragover', event => {
    if (!dragState || laneOf(event.target) !== dragState.body) return;
    const inTracks = event.target.closest('.lane-tracks');
    if (!inTracks) return;
    const chain = event.target.closest('.clip-row[data-chain]') || el('studio_lanes').querySelector(`[data-chain="${dragState.body}"]`);
    const strack = event.target.closest('[data-strack]');
    if (dragState.sound) {
      event.preventDefault(); clearDropIndicators();
      (strack || el('studio_lanes').querySelector(`[data-strack="${dragState.body}"]`))?.classList.add('drag-over');
      return;
    }
    if (!chain) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = dragState.mode === 'move' ? 'move' : 'copy';
    for (const node of chain.querySelectorAll('.drop-before,.drop-after')) node.classList.remove('drop-before', 'drop-after');
    chain.classList.remove('drag-over-end');
    const items = [...chain.querySelectorAll('.block-item')], i = dropIndex(chain, event.clientX);
    if (i < items.length) items[i].classList.add('drop-before');
    else if (items.length) items.at(-1).classList.add('drop-after');
    else chain.classList.add('drag-over-end');
  });
  el('studio_lanes').addEventListener('drop', event => {
    if (!dragState) return;
    const payload = dragState, body = laneOf(event.target);
    dragState = null; clearDropIndicators();
    if (body !== payload.body) return;
    event.preventDefault();
    if (payload.sound) {
      const host = el('studio_lanes').querySelector(`[data-strack="${body}"]`);
      return addSound(body, payload.sound, (event.clientX - host.getBoundingClientRect().left) / PPS - bodyOffset(draft, body));
    }
    const chain = event.target.closest('.clip-row[data-chain]') || el('studio_lanes').querySelector(`[data-chain="${body}"]`);
    const targetIndex = dropIndex(chain, event.clientX);
    if (payload.mode === 'move') moveClip(payload.body, payload.from, targetIndex);
    else addClip(payload.body, payload.kind, payload.preset, payload.pose, targetIndex);
  });
  el('studio_lanes').addEventListener('dragend', () => { clearDropIndicators(); dragState = null; });

  // Pointer: drag a block's right edge to change its length; drag a sound to move it (snaps to block edges).
  el('studio_lanes').addEventListener('pointerdown', event => {
    const handle = event.target.closest('[data-resize-body]'), snd = event.target.closest('.snd');
    if (!handle && !snd) return;
    const x0 = event.clientX, pid = event.pointerId;
    if (handle) {
      event.preventDefault(); event.stopPropagation();
      const body = handle.dataset.resizeBody, clip = draft.bodies[body].clips[Number(handle.dataset.resizeIndex)];
      if (!clip) return;
      const before = JSON.stringify(clip), d0 = clipSeconds(body, clip), li = handle.closest('li');
      if (li) li.draggable = false;
      try { handle.setPointerCapture?.(pid); } catch {}
      const move = e => {
        const want = Math.max(.1, d0 + (e.clientX - x0) / PPS);
        if (clip.kind === 'pause') clip.seconds = Math.min(15, Math.max(.1, Math.round(want * 10) / 10));
        else if (clip.kind === 'gesture') clip.repeat = Math.min(catalog.limits.repeat?.[1] ?? 4, Math.max(1, Math.round(want / (gesture(body, clip.preset)?.seconds || 3))));
        else {
          const raw = clip.frames.reduce((a, f) => a + f.seconds, 0), rest = clip.return_to_rest ? catalog.rest_seconds : 0;
          clip.speed = Math.round(Math.min(2, Math.max(.5, raw / Math.max(.1, want - rest))) * 20) / 20;
        }
        if (li) {
          li.style.width = Math.max(MIN_W, clipSeconds(body, clip) * PPS) + 'px';
          const small = li.querySelector('small');
          if (small) small.textContent = clipMeta(body, clip);
        }
      };
      const finish = () => {
        removeEventListener('pointermove', move);
        removeEventListener('pointerup', finish);
        removeEventListener('pointercancel', finish);
        if (li) li.draggable = true;
        try { if (handle.hasPointerCapture?.(pid)) handle.releasePointerCapture(pid); } catch {}
        if (JSON.stringify(clip) !== before) { changed(); setStatus(`「${clipLabel(body, clip)}」改为 ${fmt(clipSeconds(body, clip))} 秒。`); }
        renderLanes(); renderInspector();
      };
      addEventListener('pointermove', move);
      addEventListener('pointerup', finish);
      addEventListener('pointercancel', finish);
      return;
    }
    const body = snd.dataset.soundBody, s = draft.bodies[body].sounds[Number(snd.dataset.index)];
    if (!s) return;
    const t0 = soundAt(draft, body, s), off = bodyOffset(draft, body), guide = snd.closest('.tl-inner').querySelector('[data-guide]');
    let moved = false;
    try { snd.setPointerCapture?.(pid); } catch {}
    const move = e => {
      const dx = e.clientX - x0;
      if (!moved && Math.abs(dx) < 4) return;
      moved = true; snd.classList.add('dragging');
      const snap = snapSound(body, s, t0 + dx / PPS), t = soundAt(draft, body, s);
      snd.style.left = (off + t) * PPS + 'px';
      if (guide) {
        guide.hidden = !snap;
        if (snap) guide.style.left = LABEL_W + (off + t) * PPS + 'px';
      }
    };
    const finish = () => {
      removeEventListener('pointermove', move);
      removeEventListener('pointerup', finish);
      removeEventListener('pointercancel', finish);
      try { if (snd.hasPointerCapture?.(pid)) snd.releasePointerCapture(pid); } catch {}
      snd.classList.remove('dragging');
      if (guide) guide.hidden = true;
      if (!moved) return;
      suppressSoundClick = true;
      setTimeout(() => { suppressSoundClick = false; }, 0);
      const sounds = draft.bodies[body].sounds;
      sounds.sort((a, b) => soundAt(draft, body, a) - soundAt(draft, body, b));
      selected = { body, kind: 'sound', index: sounds.indexOf(s) };
      changed(); renderLanes(); renderInspector();
      const anchorClip = s.anchor ? draft.bodies[body].clips.find(c => c.id === s.anchor) : null;
      setStatus(anchorClip ? `声音对齐到「${clipLabel(body, anchorClip)}」${s.edge === 'end' ? '结束' : '开始'}。` : `声音移到 ${fmt(s.at)} 秒。`);
    };
    addEventListener('pointermove', move);
    addEventListener('pointerup', finish);
    addEventListener('pointercancel', finish);
  });

  function moveClip(body, from, insertAt) {
    const clips = draft.bodies[body].clips;
    if (from < 0 || from >= clips.length) return;
    let to = Math.max(0, Math.min(clips.length, insertAt));
    if (to > from) to -= 1;
    if (to === from) return;
    const [moved] = clips.splice(from, 1);
    clips.splice(to, 0, moved);
    changed();
    select(body, 'clip', to);
    setStatus(`已将「${clipLabel(body, moved)}」移到第 ${to + 1} 块。`);
  }
  function removeSelected() {
    const item = selectedItem();
    if (!item) return;
    const { body, kind, index } = selected, plan = draft.bodies[body];
    if (kind === 'sound') plan.sounds.splice(index, 1);
    else {
      // Resolve anchored timestamps BEFORE removing the clip so layout() still finds the anchor.
      for (const s of plan.sounds) {
        if (s.anchor === item.id) { s.at = soundAt(draft, body, s); delete s.anchor; delete s.edge; }
      }
      plan.clips.splice(index, 1);
    }
    selected = null; changed(); renderLanes(); renderInspector();
    setStatus(`已删除「${kind === 'sound' ? sound(item.sound)?.label : clipLabel(body, item)}」。`);
  }
  function select(body, kind, index) {
    if (rec) toggleRec(rec.body, draft.bodies[rec.body].clips.find(c => c.id === rec.clipId) || selectedItem());
    selected = { body, kind, index }; frameIndex = 0; adding = null; poseMode = 'pose';
    renderLanes(); renderInspector();
    const insp = el('studio_inspector');
    if (insp && !insp.hidden) {
      const r = insp.getBoundingClientRect();
      if (r.bottom > window.innerHeight || r.top < 0) insp.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    }
  }
  function addClip(body, kind, preset, poseId, insertAt = null) {
    if (kind === 'template') {
      if (adding?.body === body && adding.card.id === poseId) { adding = null; renderLanes(); return; }
      const card = motionCard(body, poseId);
      if (!card) return;
      const angle = body === 'go2' ? Math.min(20, card.hardware_max_angle) : catalog.card_angle[0];
      adding = { body, card, angle, speed: body === 'go2' ? catalog.card_speed[0] : 1, insertAt };
      renderLanes();
      el('studio_lanes').querySelector('.motion-add-card [data-card-angle]')?.focus();
      return;
    }
    const pose = kind === 'saved' ? savedPoses(body).find(p => p.id === poseId) : null;
    if (kind === 'saved' && !pose) return;
    const clip = pose ? { id: uid(), kind: 'pose', name: pose.name, frames: clone(pose.frames),
      return_to_rest: pose.return_to_rest ?? true, speed: pose.speed ?? 1, amplitude: pose.amplitude ?? 1 }
      : kind === 'gesture' ? { id: uid(), kind, preset, repeat: 1 }
      : kind === 'pause' ? { id: uid(), kind, seconds: 1 }
      : kind === 'idea' ? { id: uid(), kind: 'pause', seconds: 2, idea: '' }
      : { id: uid(), kind: 'pose', name: '自定义姿态', return_to_rest: true, speed: 1, amplitude: 1, source: 'manual',
          frames: [{ ...Object.fromEntries(axisKeys(body).map(k => [k, 0])), seconds: .8, ...(body === 'reachy' ? { pitch: 12 } : { pitch: 6 }) }] };
    insertClip(body, clip, insertAt);
  }
  function insertClip(body, clip, insertAt) {
    const clips = draft.bodies[body].clips;
    if (clips.length >= catalog.limits.clips) { setStatus(`每个身体最多 ${catalog.limits.clips} 块积木。`); return; }
    const at = insertAt !== null && insertAt !== undefined ? Math.max(0, Math.min(clips.length, insertAt))
      : (selected && selected.body === body && selected.kind === 'clip' ? selected.index + 1 : clips.length);
    clips.splice(at, 0, clip);
    adding = null; changed(); select(body, 'clip', at);
    setStatus(`已为 ${NAME[body]} 加入「${clipLabel(body, clip)}」。`);
    if (clip.kind === 'gesture' || clip.kind === 'pose') previewSingle(body, clip);
  }
  function addSound(body, id = catalog.sounds[0].id, at = null) {
    const sounds = draft.bodies[body].sounds;
    if (sounds.length >= catalog.limits.sounds) { setStatus(`每个身体最多 ${catalog.limits.sounds} 个声音。`); return; }
    const maxAt = catalog.limits.sound_at?.[1] ?? 60;
    const dur = sound(id)?.seconds || 0.5;
    const s = { id: uid(), sound: id, at: 0 };
    if (at === null) {
      const existing = sounds
        .map(x => { const st = soundAt(draft, body, x); return { start: st, end: st + (sound(x.sound)?.seconds || 0.5) }; })
        .sort((a, b) => a.start - b.start);
      const nextFree = start => {
        let t = Math.max(0, Math.round(start * 10) / 10);
        for (let guard = 0; guard < 30; guard++) {
          const hit = existing.find(e => t < e.end - 0.02 && t + dur > e.start + 0.02);
          if (!hit) break;
          t = Math.round((hit.end + 0.1) * 10) / 10;
        }
        return Math.min(maxAt, t);
      };
      if (selected?.body === body && selected.kind === 'sound' && sounds[selected.index]) {
        const cur = sounds[selected.index];
        const curEnd = soundAt(draft, body, cur) + (sound(cur.sound)?.seconds || 0.5);
        s.at = nextFree(curEnd + 0.1);
      } else if (selected?.body === body && selected.kind === 'clip') {
        const item = layout(draft, body)[selected.index];
        if (item) {
          const freeAtClip = !existing.some(e => item.start < e.end - 0.02 && item.start + dur > e.start + 0.02);
          if (freeAtClip) Object.assign(s, { anchor: item.clip.id, edge: 'start', at: Math.round(item.start * 100) / 100 });
          else s.at = nextFree(item.start);
        }
      } else {
        s.at = nextFree(existing.length ? existing.at(-1).end + 0.1 : 0);
      }
    } else snapSound(body, s, at);
    sounds.push(s);
    sounds.sort((a, b) => soundAt(draft, body, a) - soundAt(draft, body, b));
    changed(); select(body, 'sound', sounds.indexOf(s));
    playSound(id);
  }
  el('studio_inspector').addEventListener('click', event => {
    const target = event.target.closest('button');
    const item = selectedItem();
    if (!target || !item) return;
    const { body, kind, index } = selected;
    const list = draft.bodies[body][kind === 'sound' ? 'sounds' : 'clips'];
    const done = () => { changed(); renderLanes(); renderInspector(); };
    if (target.hasAttribute('data-close')) { selected = null; renderLanes(); renderInspector(); return; }
    if (target.hasAttribute('data-run-from-here')) { runLaneOnRobot(body, index); return; }
    if (target.dataset.move) {
      const to = index + Number(target.dataset.move);
      if (to < 0 || to >= list.length) return;
      [list[index], list[to]] = [list[to], list[index]]; selected.index = to; return done();
    }
    if (target.hasAttribute('data-duplicate')) {
      if (list.length >= catalog.limits.clips) return setStatus(`每个身体最多 ${catalog.limits.clips} 块积木。`);
      list.splice(index + 1, 0, { ...clone(item), id: uid() }); changed(); select(body, kind, index + 1); return;
    }
    if (target.hasAttribute('data-remove')) return removeSelected();
    if (target.dataset.repeat) { item.repeat = Math.min(catalog.limits.repeat?.[1] ?? 4, Math.max(1, item.repeat + Number(target.dataset.repeat))); return done(); }
    if (target.hasAttribute('data-listen')) { playSound(item.sound, true); return; }
    if (target.hasAttribute('data-unanchor')) { item.at = soundAt(draft, body, item); delete item.anchor; delete item.edge; return done(); }
    if (target.hasAttribute('data-preview-selected')) { previewSingle(body, item); return; }
    if (target.dataset.needs !== undefined) { if (target.dataset.needs) item.needs = 'human'; else delete item.needs; return done(); }
    if (target.hasAttribute('data-expand-template')) { delete item.template; delete item.angle; frameIndex = 0; return done(); }
    if (item.kind !== 'pose') return;
    if (target.dataset.poseMode) { if (rec) toggleRec(body, item); poseMode = target.dataset.poseMode; renderInspector(); return; }
    if (target.hasAttribute('data-keep-pose')) { keepPose(body, item); return; }
    if (target.hasAttribute('data-describe-go')) { describe(body, item, el('studio_inspector').querySelector('[data-describe]'), target); return; }
    if (target.hasAttribute('data-rec')) { toggleRec(body, item); return; }
    if (target.dataset.takeUse) { useTake(body, item, target.dataset.takeUse); return; }
    if (target.dataset.takePlay) {
      const take = takes[body].find(t => t.id === target.dataset.takePlay);
      if (take) previewSingle(body, { kind: 'pose', frames: take.frames, speed: 1, amplitude: 1, return_to_rest: false });
      return;
    }
    if (target.hasAttribute('data-zero')) { for (const k of axisKeys(body)) item.frames[frameIndex][k] = 0; return done(); }
    if (target.dataset.frame !== undefined) { frameIndex = Number(target.dataset.frame); renderInspector(); return; }
    if (target.hasAttribute('data-frame-add')) {
      if (item.frames.length >= (catalog.limits.frames || 8)) return;
      const fresh = { ...Object.fromEntries(axisKeys(body).map(k => [k, 0])), seconds: .8 };
      item.frames.splice(frameIndex + 1, 0, fresh); frameIndex += 1; return done();
    }
    if (target.hasAttribute('data-frame-copy')) {
      if (item.frames.length >= (catalog.limits.frames || 8)) return;
      item.frames.splice(frameIndex + 1, 0, clone(item.frames[frameIndex])); frameIndex += 1; return done();
    }
    if (target.hasAttribute('data-frame-delete') && item.frames.length > 1) { item.frames.splice(frameIndex, 1); frameIndex = Math.max(0, frameIndex - 1); return done(); }
    if (target.dataset.frameMove) {
      const to = frameIndex + Number(target.dataset.frameMove);
      if (to < 0 || to >= item.frames.length) return;
      [item.frames[frameIndex], item.frames[to]] = [item.frames[to], item.frames[frameIndex]]; frameIndex = to; return done();
    }
  });
  el('studio_inspector').addEventListener('keydown', event => {
    if (event.key === 'Enter' && event.target.matches('[data-describe]')) { event.preventDefault(); el('studio_inspector').querySelector('[data-describe-go]')?.click(); }
  });
  el('studio_inspector').addEventListener('input', event => {
    const item = selectedItem(), target = event.target;
    if (!item) return;
    const output = target.parentElement.querySelector('output');
    if (item.template && readCardControl(event, item, motionCard(selected.body, item.template))) {
      item.frames = cardFrames(motionCard(selected.body, item.template), item.angle);
    } else if (target.hasAttribute('data-frame-seconds')) {
      item.frames[frameIndex].seconds = Number(target.value);
      if (output) output.textContent = fmt(Number(target.value)) + ' 秒';
      const chip = el('studio_inspector').querySelector(`.keyframe[data-frame="${frameIndex}"] small`);
      if (chip) chip.textContent = fmt(Number(target.value)) + 's';
    } else if (target.dataset.field) {
      const field = target.dataset.field;
      if (field === 'return_to_rest') item[field] = target.checked;
      else if (field === 'name' || field === 'idea') item[field] = target.value;
      else if (field === 'key_note') { if (target.value.trim()) item.key_note = target.value; else delete item.key_note; }
      else if (field === 'sound') { item.sound = target.value; playSound(item.sound, true); }
      else {
        const limits = { seconds: [.1, 15], at: [0, catalog.limits.sound_at?.[1] ?? 60], speed: [.5, 2], amplitude: [.25, 1.5] }[field];
        const value = Number(target.value);
        if (!limits || !Number.isFinite(value) || value < limits[0] || value > limits[1]) return;
        item[field] = value;
        if (output) output.textContent = field === 'amplitude' ? Math.round(value * 100) + '%' : field === 'speed' ? value + '×' : fmt(value) + ' 秒';
        if (field === 'at') {  // keep the sound row in time order and the same sound selected
          const sounds = draft.bodies[selected.body].sounds;
          sounds.sort((a, b) => soundAt(draft, selected.body, a) - soundAt(draft, selected.body, b)); selected.index = sounds.indexOf(item);
        }
      }
    } else return;
    changed();
    scheduleLanes();
  });

  // ---------------------------------------------------------------- top actions
  el('studio_stop').onclick = () => { stopPreview(); resetStage(); };
  el('studio_help').onclick = () => el('studio_help_dialog').showModal();
  el('studio_new').onclick = async () => {
    if (dirty && !await askConfirm('当前修改还没有保存为版本，新建会清空编辑区。继续？', { okLabel: '新建' })) return;
    draft = blankDraft(); origin = null; dirty = false; selected = null; adding = null; persist(); renderAll();
    setStatus('新方案：先写下触发时刻或想表达的意思。');
  };
  el('studio_save').onclick = () => saveVersion();
  async function saveVersion() {
    if (!team.group) { openTeam(saveVersion); return; }
    if (!draft.intent.trim()) { el('studio_intent').focus(); setStatus('先写下这段表达的触发时刻或想表达的意思。'); return; }
    let note = '', change_kind = 'design';
    if (origin) {
      const answer = await askSave();
      if (!answer) return;
      ({ note, change_kind } = answer);
    }
    try {
      const result = await post({ action: 'save', design: clean(draft), design_id: origin?.id || null, note, change_kind });
      origin = { id: result.design.id, version: result.design.version }; dirty = false; persist();
      await load(); renderAll(); renderLibrary(); renderAgentBar();
      setStatus(`已保存为 v${origin.version}。作品库里可以看到全部版本。`);
      notice(`「${result.design.name}」已保存为 v${origin.version}。`);
    } catch (error) { setStatus(error.message); notice(error.message, true); }
  }

  // A new version records what changed and whether it was the group's design or a technical substitute.
  function askSave() {
    const dialog = el('save_dialog');
    el('save_note').value = '';
    dialog.querySelector('input[value=design]').checked = true;
    return new Promise(resolve => {
      const done = value => { dialog.close(); resolve(value); };
      el('save_cancel').onclick = () => done(null);
      dialog.oncancel = event => { event.preventDefault(); done(null); };
      el('save_form').onsubmit = event => {
        event.preventDefault();
        done({ note: el('save_note').value.trim(), change_kind: dialog.querySelector('input[name=save_kind]:checked')?.value || 'design' });
      };
      dialog.showModal(); el('save_note').focus();
    });
  }

  // ---------------------------------------------------------------- team
  let afterTeam = null;
  function openTeam(after = null) {
    afterTeam = after;
    el('team_group').value = team.group || (window.workbenchState?.group && window.workbenchState.group !== 'TEST' ? window.workbenchState.group : '');
    el('team_members').value = team.members.join(' ');
    el('team_error').textContent = '';
    el('team_dialog').showModal();
    el('team_group').focus();
  }
  el('team_chip').onclick = () => openTeam();
  el('team_cancel').onclick = () => { afterTeam = null; el('team_dialog').close(); };
  el('team_form').addEventListener('submit', async event => {
    event.preventDefault();
    try {
      team = (await post({ action: 'team', team: { group: el('team_group').value, members: el('team_members').value } })).team;
      el('team_dialog').close(); renderTeam(); renderTop(); renderLibrary(); renderAgentBar();
      const next = afterTeam; afterTeam = null; next?.();
    } catch (error) { el('team_error').textContent = error.message; }
  });
  function renderTeam() {
    el('team_chip_text').textContent = team.group ? team.group + (team.members.length ? ' · ' + team.members.join(' ') : '') : '填写小组与编号';
    el('team_chip').classList.toggle('empty', !team.group);
  }

  // ---------------------------------------------------------------- robot runs (research team confirms)
  function fromClip(design, body, start) {
    if (!start) return design;
    const copy = clone(design), plan = copy.bodies[body];
    const offset = plan.clips.slice(0, start).reduce((sum, clip) => sum + clipSeconds(body, clip), 0);
    plan.clips = plan.clips.slice(start);
    plan.sounds = design.bodies[body].sounds.map(s => ({ ...s, at: soundAt(design, body, s) })).filter(s => s.at >= offset)
      .map(({ anchor, edge, ...s }) => ({ ...s, at: Math.round((s.at - offset) * 100) / 100 }));
    return copy;
  }
  async function executeRobot(target, auto = false) {
    const ref = designRef(target.design, target.ref);
    const payload = { action: 'run', body: target.body, trigger_text: target.trigger || '', from_clip: target.start || 0, ...ref };
    if (!auto) payload.permit = true;
    const result = await post(payload);
    notice(`${NAME[target.body]} ${auto ? '已自动授权并开始执行' : '开始执行'}。需要时点“停止”。`);
    watchRun(target, result.run_id);
  }
  async function selectRobotForRun(body, design) {
    const ws = window.workbenchState;
    if (!design.intent.trim()) throw new Error('请先填写触发时刻或想表达的意思。');
    if (!hasMotion(design, body)) throw new Error(`请先给 ${NAME[body]} 添加动作或声音。`);
    if (!bodyIsHardware(body) || !ws?.bodies?.[body]) {
      throw new Error(`请在「设置与记录」把 ${NAME[body]} 设为「机器人机身」并连接设备。`);
    }
    if (['idle', 'ended', 'paused', 'switching', 'stopping', 'fault'].includes(ws.state)) {
      throw new Error('请先在左侧点「✨ 新场次」建立或恢复场次。');
    }
    if (status?.robot?.busy || status?.robot?.go2_waiting) {
      throw new Error('请先等待动作结束，或在页面顶部确认 Go2 已站稳。');
    }
    if (ws.body !== body) {
      await command('switch', { body, continue: false });
      await refresh();
    }
  }
  function openRobot(body, design, ref, trigger, onDone, start = 0) {
    const ws = window.workbenchState, robot = status?.robot || {};
    const target = { body, design: clone(design), ref, trigger, onDone, start };
    const currentBody = ws?.body ?? robot.current_body;
    const hasSession = ws ? !['idle', 'ended'].includes(ws.state) : !!robot.session;
    const bodyReady = ws?.bodies ? !!ws.bodies[body] : !!robot.ready?.[body];
    const problems = [];
    if (!bodyIsHardware(body)) problems.push(`${NAME[body]} 当前是电脑模拟。请在“设置与记录”页将 ${NAME[body]} 设为“机器人机身”并连接设备。`);
    if (!hasSession) problems.push('还没有建立场次：请先在左侧点“✨ 新场次”。');
    if (currentBody !== body) problems.push(`当前身体是 ${NAME[currentBody] || '无'}。先切到 ${NAME[body]}，再执行。`);
    if (!bodyReady) problems.push(`${NAME[body]} 未连接。`);
    if (robot.busy) problems.push('上一段动作还在执行。');
    if (robot.go2_waiting) problems.push('上一个 Go2 动作还没有确认站稳。');
    if (body === 'go2' && !robot.go2_move_allowed && design.bodies.go2.clips.some(c => c.kind === 'gesture' && gesture('go2', c.preset)?.mapping === 'move')) {
      problems.push('方案包含 Go2 微步位移：请先确认场地空旷并在动作库打开「允许实机微步」开关。');
    }
    if (!hasMotion(design, body)) problems.push(`${NAME[body]} 这一端还没有动作或声音。`);
    if (autoPermitOn()) {
      if (problems.length) {
        const message = problems.join(' ');
        notice(message, true);
        setStatus(message);
        onDone?.('refused');
        return;
      }
      executeRobot(target, true).catch(error => {
        notice(error.message, true);
        setStatus(error.message);
        onDone?.('failed');
      });
      return;
    }
    robotTarget = target;
    el('robot_title').textContent = `在 ${NAME[body]} 上执行`;
    el('robot_summary').textContent = `${design.name || design.intent.slice(0, 24) || '当前方案'}：${start ? `从第 ${start + 1} 段开始 · ` : ''}${summary(fromClip(design, body, start), body)}`;
    const checks = body === 'reachy'
      ? ['Mini 周围没有遮挡，线缆不会被拉扯。', '执行时有人在旁边观察，需要时点“停止”。']
      : ['Go2 四脚站稳，周围约 1.5 米已清空。', '遥控器在手边；Go2 的内置动作一旦开始，停止按钮不能中途打断。', '本次选中的积木将依次执行。检测到回中站稳后自动接下一块。'];
    el('robot_checks').innerHTML = checks.map(text => `<li>${escapeHtml(text)}</li>`).join('');
    el('robot_error').textContent = problems.join(' ');
    el('robot_go').disabled = problems.length > 0;
    el('robot_dialog').showModal();
  }
  function cancelRobotDialog() {
    const target = robotTarget;
    robotTarget = null;
    el('robot_dialog').close();
    target?.onDone?.('cancelled');
  }
  el('robot_cancel').onclick = cancelRobotDialog;
  el('robot_dialog').oncancel = event => { event.preventDefault(); cancelRobotDialog(); };
  el('robot_form').addEventListener('submit', async event => {
    event.preventDefault();
    const target = robotTarget;
    if (!target) return;
    try {
      await executeRobot(target, false);
      el('robot_dialog').close(); robotTarget = null;
    } catch (error) {
      el('robot_error').textContent = error.message;
    }
  });
  let activeRunWatcher = null;
  function watchRun(target, runId) {
    stopPreview();
    if (activeRunWatcher) { clearInterval(activeRunWatcher); activeRunWatcher = null; }
    const startOffset = target.start || 0;
    animate(fromClip(target.design, target.body, startOffset), target.body, active => {
      if (active) highlight(target.body, startOffset + active.index);
    });  // the screen follows along as an illustration
    const timer = activeRunWatcher = setInterval(async () => {
      try { await load(false); } catch { return; }
      renderRunState();
      const run = status.run;
      if (run?.run_id !== runId) return;
      if (run.status === 'running') {
        if (run.step) highlight(target.body, startOffset + run.step - 1);
        return;
      }
      clearInterval(timer);
      if (activeRunWatcher === timer) activeRunWatcher = null;
      stopPreview();
      highlight(target.body, null);
      target.onDone?.(run.status);
      notice(run.status === 'completed' ? `${NAME[target.body]} 执行完成。` : `${NAME[target.body]}：${run.error || run.status}`, run.status !== 'completed');
    }, 400);
  }
  function renderRunState() {
    const run = status?.run, robot = status?.robot;
    for (const body of BODIES) {
      const node = el('studio_lanes').querySelector(`[data-run="${body}"]`);
      if (!node) continue;
      const lines = [];
      if (run && run.body === body && run.mode === 'robot' && run.status === 'running') {
        lines.push(`<span>🤖 ${NAME[body]} 执行中${run.step ? ` · 第 ${run.step}/${run.clips} 段` : ''}</span><button type="button" class="soft" data-run-stop>■ 停止</button>`);
      } else if (run && run.body === body && run.mode === 'robot' && run.status !== 'completed') {
        lines.push(`<span class="warn-text">上次执行：${escapeHtml(run.error || ({ stopped: '已停止', fault: '未完成', refused: '未开始' }[run.status] || run.status))}</span>`);
      }
      if (body === 'go2' && robot?.go2_waiting) {
        lines.push('<span class="warn-text">Go2 上一个动作结果待现场确认：请看页面顶部的确认条</span>');
      }
      node.innerHTML = lines.join('');
      node.hidden = !lines.length;
    }
    const dot = el('dot_studio');
    if (dot) {
      dot.className = 'tab-dot' + (run?.status === 'running' ? ' busy' : robot?.go2_waiting ? ' bad' : '');
      window.workbenchSyncNavDot?.();
    }
    renderTransport();
  }
  document.addEventListener('click', event => {
    if (event.target.closest('[data-run-stop]')) post({ action: 'stop' }).catch(error => notice(error.message, true));
  });

  // ---------------------------------------------------------------- direct Studio robot runs & scenario sync to Live Call
  function lastUserLine() {
    const turns = window.workbenchState?.turns || [];
    return [...turns].reverse().find(t => t.role === 'user' && !t.deleted)?.text || '';
  }
  async function runOneBodyDirect(body, design, ref, start, trigger, previewOnly = false) {
    if (!previewOnly && hasMotion(design, body)) {
      try {
        await selectRobotForRun(body, design);
      } catch (error) {
        setStatus(error.message);
        notice(error.message, true);
        return 'refused';
      }
      if (studioRunAborted) return 'stopped';
      return new Promise(resolve => {
        openRobot(body, design, ref, trigger, result => resolve(result), start);
      });
    }
    if (!hasMotion(design, body)) return 'completed';
    const result = await screenRun(design, body, ref, trigger, start, (active, elapsed, total) => {
      highlight(body, active ? start + active.index : null);
      setStatus(`${NAME[body]} · ${active ? clipLabel(body, active.clip) : '收尾'} · ${fmt(elapsed)} / ${fmt(total)}s（模拟）`);
    });
    highlight(body, null);
    return result;
  }
  async function runLaneOnRobot(body, start = 0) {
    if (studioRunBusy) return;
    if (!hasMotion(draft, body)) { setStatus(`请先给 ${NAME[body]} 添加动作或声音。`); return; }
    studioRunBusy = true; studioRunAborted = false;
    renderLanes(); renderInspector();
    try {
      const hw = bodyIsHardware(body);
      const res = await runOneBodyDirect(body, draft, draftRef(), start, lastUserLine(), !hw);
      if (res === 'completed') setStatus(`${NAME[body]} ${hw ? '实机执行' : '模拟运行'}完成。`);
    } finally {
      studioRunBusy = false;
      renderLanes(); renderInspector();
    }
  }
  el('studio_run_both')?.addEventListener('click', async () => {
    if (studioRunBusy) return;
    const activeBodies = BODIES.filter(b => hasMotion(draft, b));
    if (!activeBodies.length) { setStatus('先为至少一个身体添加动作或声音。'); return; }
    if (activeBodies.length === 1) return runLaneOnRobot(activeBodies[0], 0);
    const state = window.workbenchState;
    const anyHw = activeBodies.some(b => stateBodyIsHardware(state, b));
    if (anyHw && (!state || ['idle', 'ended'].includes(state.state))) {
      const msg = '请先在左侧点击「✨ 新场次」，再进行双机实机运行。';
      setStatus(msg); notice(msg, true); return;
    }
    studioRunBusy = true; studioRunAborted = false;
    renderLanes(); renderInspector();
    const trigger = lastUserLine(), ref = draftRef();
    try {
      const [firstBody, secondBody] = activeBodies;
      const firstResult = await runOneBodyDirect(firstBody, draft, ref, 0, trigger, !stateBodyIsHardware(state, firstBody));
      if (studioRunAborted || firstResult !== 'completed') return;
      if (stateBodyIsHardware(window.workbenchState, secondBody) && window.workbenchState?.body !== secondBody) {
        setStatus(`正在切换到 ${NAME[secondBody]}…`);
        await command('switch', { body: secondBody, continue: false });
        await refresh();
      }
      if (studioRunAborted) return;
      const secondResult = await runOneBodyDirect(secondBody, draft, ref, 0, trigger, !stateBodyIsHardware(window.workbenchState, secondBody));
      if (secondResult === 'completed') setStatus('双机顺序运行完成。');
    } catch (error) {
      setStatus('双机运行失败：' + error.message);
      notice('双机运行失败：' + error.message, true);
    } finally {
      studioRunBusy = false;
      renderLanes(); renderInspector();
    }
  });
  el('studio_run_stop')?.addEventListener('click', () => {
    studioRunAborted = true;
    stopPreview();
    highlight('reachy', null); highlight('go2', null);
    if (activeRunWatcher) post({ action: 'stop' }).catch(() => {});
    studioRunBusy = false;
    renderLanes(); renderInspector();
    setStatus('已停止运行。');
  });

  // The design's scenario intent, per-body notes and tone go to the dialogue model while synced;
  // the words still come from the dialogue.
  async function tellModel(run) {
    try {
      const res = await post(run ? { action: 'rehearsal', active: true, ...designRef(run.design, run.ref) } : { action: 'rehearsal', active: false });
      if (res?.live_refresh === 'failed') {
        notice('当前实时通话刷新情景上下文失败，将在下次重连或换身体后生效。', true);
        return false;
      }
      return true;
    } catch (error) { notice('情景同步失败：' + error.message, true); return false; }
  }
  function scheduleRehearsalSync() {
    if (!rehearsal || !rehearsal.followsDraft) return;
    clearTimeout(rehearsalSyncTimer);
    rehearsalSyncTimer = setTimeout(async () => {
      if (!rehearsal || !rehearsal.followsDraft) return;
      if (!draft.intent.trim()) return;
      rehearsal.design = clone(draft);
      rehearsal.ref = draftRef();
      rehearsal.toneSent = await tellModel(rehearsal);
      renderRehearsal();
    }, 650);
  }
  async function startRehearsal(design, ref, followsDraft = true) {
    if (!design.intent.trim()) { setStatus('先写下触发时刻或表达意图，再同步给通话模型。'); el('studio_intent').focus(); return; }
    if (!BODIES.some(body => hasMotion(design, body) || hasText(design, body))) { setStatus('先为至少一个身体编排动作、声音或语气说明。'); return; }
    rehearsal = { design: clone(design), ref, followsDraft };
    rehearsal.toneSent = await tellModel(rehearsal);
    renderRehearsal();
    if (rehearsal.toneSent) {
      setStatus('已将当前情景、语气与空间说明同步到实时通话。');
      notice('已将情景上下文同步给实时通话模型。');
    }
  }
  async function endRehearsal() {
    clearTimeout(rehearsalSyncTimer);
    rehearsal = null;
    renderRehearsal();
    await tellModel(null);
    setStatus('已取消情景同步。');
  }
  function renderRehearsal() {
    const syncBtn = el('studio_rehearse');
    if (syncBtn) {
      const active = !!rehearsal;
      syncBtn.setAttribute('aria-pressed', String(active));
      syncBtn.textContent = active ? '💬 情景已同步 ✓' : '💬 同步情景';
    }
    const pill = el('rehearsal_pill');
    if (pill) {
      pill.hidden = !rehearsal;
      if (rehearsal) {
        const title = rehearsal.design.name || rehearsal.design.intent.slice(0, 22) || '当前方案';
        const txt = el('rehearsal_pill_text');
        if (txt) {
          txt.textContent = `📌 情景：${title}`;
          txt.title = [rehearsal.design.intent, rehearsal.design.bodies?.reachy?.tone, rehearsal.design.bodies?.go2?.tone].filter(Boolean).join(' · ');
        }
      }
    }
  }
  el('studio_rehearse').onclick = () => rehearsal ? endRehearsal() : startRehearsal(draft, draftRef(), true);
  el('rehearsal_close')?.addEventListener('click', () => endRehearsal());
  window.addEventListener('workbench:state', () => { renderRunState(); renderRehearsal(); renderAgentBar(); });
  window.addEventListener('workbench:audience', () => renderAgentBar());
  window.addEventListener('workbench:action-labels', () => { if (catalog) { renderLanes(); renderInspector(); } });

  // ---------------------------------------------------------------- single-model Agent mode (Qwen3.8 Realtime + Studio library)
  function realtimeSupportsTools() {
    const model = (window.workbenchState?.providers?.realtime_model || '').toLowerCase();
    return !model || model.startsWith('qwen3.8-omni-flash-realtime')
      || model.startsWith('qwen3.5-omni-flash-realtime')
      || model.startsWith('qwen3.5-omni-plus-realtime');
  }
  function activeAgentBody() {
    return window.workbenchState?.body || status?.robot?.current_body || 'reachy';
  }
  let preferredAutonomy = 'presence';
  function renderAgentBar() {
    const bar = el('agent_mode_bar');
    if (!bar || !status?.agent) return;
    const agent = status.agent;
    const level = agent.level || (agent.mode ? 'reactive' : 'manual');
    const on = level !== 'manual';
    if (on) preferredAutonomy = level;
    if (!on && agentAutonomyOpen) {
      agentAutonomyOpen = false;
      window.workbenchDockDrawer?.(null);
    }
    const body = activeAgentBody();
    const rep = agent.by_body?.[body] || agent.repertoire || { eligible: [], excluded: [], blocked_actions: [], hardware: false };
    bar.dataset.agentActive = String(on);
    bar.dataset.autonomyLevel = level;
    el('agent_mode_manual')?.setAttribute('aria-pressed', String(!on));
    el('agent_mode_on')?.setAttribute('aria-pressed', String(on));
    const autoToggle = el('agent_autonomy_toggle');
    if (autoToggle) {
      autoToggle.hidden = !on;
      autoToggle.setAttribute('aria-expanded', String(on && agentAutonomyOpen));
      const lbl = el('agent_autonomy_tab_label');
      if (lbl) lbl.textContent = LEVEL_SHORT[level] || '✨ 自主';
    }
    const strip = el('agent_autonomy_strip');
    if (strip) {
      strip.hidden = !(on && agentAutonomyOpen);
      strip.dataset.autonomyLevel = level;
      for (const btn of strip.querySelectorAll('[data-autonomy-level]')) {
        btn.setAttribute('aria-pressed', String(btn.dataset.autonomyLevel === level));
      }
    }
    const proRow = el('agent_proactive_row');
    if (proRow) {
      proRow.hidden = level !== 'proactive';
      const sel = el('agent_proactive_seconds');
      if (sel && document.activeElement !== sel && agent.proactive_seconds) {
        sel.value = String(agent.proactive_seconds);
      }
    }
    const eligibleCount = rep.eligible?.length || 0;
    const excludedCount = rep.excluded?.length || 0;
    const blockedActCount = rep.blocked_actions?.length || 0;
    const modeTag = rep.hardware ? '实机' : '模拟';
    const summaryEl = el('agent_mode_summary');
    if (summaryEl) {
      summaryEl.textContent = excludedCount ? `${eligibleCount}·⚠${excludedCount}` : String(eligibleCount);
      summaryEl.title = `${LEVEL_LABEL[level]} · ${NAME[body]} ${modeTag} · 可用 ${eligibleCount}` + (excludedCount ? ` · 排除 ${excludedCount}` : '');
    }
    const repToggle = el('agent_repertoire_toggle');
    if (repToggle) {
      repToggle.setAttribute('aria-expanded', String(agentRepOpen));
    }
    const motionTabMeta = el('motion_context_tab_meta');
    if (motionTabMeta) {
      if (on) motionTabMeta.textContent = LEVEL_LABEL[level].slice(0, 4);
      else if (motionTabMeta.textContent.includes('Agent') || Object.values(LEVEL_LABEL).some(l => motionTabMeta.textContent.includes(l))) {
        motionTabMeta.textContent = '未触发';
      }
    }
    const stopBtn = el('agent_expr_stop');
    const robotRunning = !!(status?.run?.status === 'running' && status.run.mode === 'robot');
    if (stopBtn) stopBtn.hidden = !(agentLiveActive || robotRunning);

    const warn = el('agent_model_warn');
    const warnRow = el('agent_model_warn_row');
    if (warn) {
      const badModel = on && !realtimeSupportsTools();
      const noDesign = on && !badModel && !eligibleCount && level === 'reactive';
      const msg = badModel
        ? '⚠ 当前实时模型不支持自主表达，请到「设置与记录 › 本机模型」选 qwen3.8-omni-flash-realtime。'
        : noDesign ? `⚠ ${NAME[body]} 暂无可调用方案，请先保存或切到「✨ 在场」使用内置微动。` : '';
      warn.textContent = msg;
      warn.hidden = !msg;
      if (warnRow) {
        warnRow.hidden = !msg;
        const actions = warnRow.querySelector('.agent-inline-actions');
        if (actions) actions.hidden = !noDesign;
      }
    }

    const repBox = el('agent_repertoire');
    if (repBox) {
      repBox.hidden = !agentRepOpen;
      if (agentRepOpen) {
        el('agent_eligible_title').textContent = `✅ ${NAME[body]} 可调用（${eligibleCount}）`;
        el('agent_eligible_list').innerHTML = eligibleCount
          ? rep.eligible.map(e => `<li><div class="agent-rep-row"><strong>${escapeHtml(e.name)}</strong><span class="agent-pill moment">${MOMENT_LABEL[e.moment || 'reply']}</span><span class="agent-pill ok">${fmt(e.seconds)}s</span>${e.preview_only ? '<span class="agent-pill warn" title="当前处于电脑模拟可预览，切换实机时会自动屏蔽">仅模拟</span>' : ''}</div><small>${escapeHtml(e.intent)}</small></li>`).join('')
          : `<li class="agent-rep-empty">${level === 'presence' || level === 'proactive' ? '尚无作品库方案；「在场 / 主动」将使用内置轻幅微动。' : '暂无可调用方案。'}</li>`;

        const hasRestrictions = excludedCount > 0 || blockedActCount > 0;
        const grid = el('agent_rep_grid');
        const excludedCol = el('agent_excluded_col');
        const safeFoot = el('agent_safe_foot');
        if (grid) grid.classList.toggle('single', !hasRestrictions);
        if (excludedCol) excludedCol.hidden = !hasRestrictions;
        if (safeFoot) {
          safeFoot.hidden = hasRestrictions;
          if (!hasRestrictions) {
            el('agent_safe_foot_text').textContent = `✓ ${NAME[body]} 当前无排除方案或受限动作`;
          }
        }
        if (hasRestrictions) {
          el('agent_excluded_title').textContent = `⚠ 受保护（方案 ${excludedCount} · 动作 ${blockedActCount}）`;
          el('agent_excluded_list').innerHTML = excludedCount
            ? rep.excluded.map(e => `<li><div class="agent-rep-row"><strong>${escapeHtml(e.name)}</strong><span class="agent-pill moment">${MOMENT_LABEL[e.moment || 'reply']}</span>${e.high_risk ? '<span class="agent-pill danger">⚠ 高风险</span>' : e.disabled_by_user ? '<span class="agent-pill muted">已关闭</span>' : '<span class="agent-pill warn">暂不可用</span>'}</div><small class="agent-reason-text">${escapeHtml(e.reasons.join('；'))}</small></li>`).join('')
            : '';
          const blockedHost = el('agent_blocked_actions');
          if (blockedHost) {
            if (blockedActCount) {
              const grouped = {};
              for (const act of rep.blocked_actions) {
                const key = act.risk_label || '不可自动执行';
                (grouped[key] ||= []).push(act.label);
              }
              blockedHost.hidden = false;
              blockedHost.innerHTML = `<p class="agent-blocked-title">🚫 ${NAME[body]} 已隔离动作（${blockedActCount}）：</p>`
                + Object.entries(grouped).map(([label, names]) =>
                  `<p class="agent-blocked-group"><span class="agent-pill danger">${escapeHtml(label)}</span><span>${escapeHtml(names.join('、'))}</span></p>`
                ).join('');
            } else {
              blockedHost.hidden = true;
            }
          }
        }
      }
    }

    const banner = el('agent_live_banner');
    const last = agent.last_run;
    const kindPrefix = kind => ({ listening: '👂 倾听', thinking: '💭 思考', idle: '🌙 在场', proactive: '🌱 主动' }[kind] || '🤖 Agent');
    if (banner) {
      if (agentLiveActive) {
        banner.hidden = false;
        const fig = el('agent_live_figure');
        if (fig && fig.dataset.body !== agentLiveActive.body) {
          fig.dataset.body = agentLiveActive.body;
          fig.innerHTML = `<div data-figure="${agentLiveActive.body}">${FIG[agentLiveActive.body]}</div>`;
        }
        el('agent_live_title').textContent = `${kindPrefix(agentLiveActive.kind)} · ${NAME[agentLiveActive.body]}「${agentLiveActive.name}」`;
        el('agent_live_detail').textContent = agentLiveActive.summary + (agentLiveActive.mode === 'screen' ? '（模拟）' : '（实机）');
      } else if (on && last) {
        banner.hidden = false;
        const fig = el('agent_live_figure');
        if (fig && fig.dataset.body !== last.body) {
          fig.dataset.body = last.body;
          fig.innerHTML = `<div data-figure="${last.body}">${FIG[last.body]}</div>`;
        }
        el('agent_live_title').textContent = `最近 · ${kindPrefix(last.kind)} · ${NAME[last.body]}「${last.name}」`;
        el('agent_live_detail').textContent = `${last.summary}${last.error ? ' · ' + last.error : last.mode === 'screen' ? '（模拟）' : '（实机）'}`;
      } else {
        banner.hidden = true;
      }
    }
  }

  async function setAutonomyLevel(level, proactiveSeconds = null) {
    if (!status?.agent) return;
    const current = status.agent.level || (status.agent.mode ? 'reactive' : 'manual');
    if (level === current && proactiveSeconds === null) return;
    const anyHardware = BODIES.some(b => bodyIsHardware(b));
    if (level !== 'manual' && current === 'manual' && anyHardware) {
      if (actor() !== 'researcher') {
        notice('当前有身体处于机器人实机模式，请切换「研究人员」视图后再开启 Agent 自主模式。', true);
        return;
      }
      const ok = await askConfirm(
        `开启实机「${LEVEL_LABEL[level]}」模式？含高风险位移、大幅律动、起坐伏低或超限角度的方案会被服务端自动隔离，并保留 Go2 遥测站稳与冷却保护；通话中说“别动”立即暂停。`,
        { title: '确认开启 Agent 自主模式', okLabel: `开启${LEVEL_LABEL[level]}` }
      );
      if (!ok) return;
    }
    try {
      const payload = { action: 'agent_mode', level };
      if (proactiveSeconds !== null) payload.proactive_seconds = Number(proactiveSeconds);
      const res = await post(payload);
      if (res.agent) status.agent = res.agent;
      renderAgentBar();
      const notes = {
        manual: '已切回手动演绎模式。',
        reactive: '已开启「🤖 伴随回应」：对话回复时由单模型自主挑选匹配的作品库方案。',
        presence: '已开启「✨ 自主在场」：增加倾听轻点、思考微态与安静呼吸（优先使用作品库对应场景方案）。',
        proactive: `已开启「🌱 主动陪伴」：沉默约 ${status.agent.proactive_seconds} 秒后主动发起一次轻柔陪伴（不打扰）。`,
      };
      notice(notes[level] || '已更新自主表达设置。');
    } catch (error) {
      notice(error.message, true);
    }
  }
  el('agent_mode_manual')?.addEventListener('click', () => setAutonomyLevel('manual'));
  el('agent_mode_on')?.addEventListener('click', () => setAutonomyLevel(preferredAutonomy || 'presence'));
  for (const btn of document.querySelectorAll('[data-autonomy-level]')) {
    btn.addEventListener('click', () => setAutonomyLevel(btn.dataset.autonomyLevel));
  }
  el('agent_proactive_seconds')?.addEventListener('change', event => {
    setAutonomyLevel(status?.agent?.level || 'proactive', Number(event.target.value));
  });
  window.addEventListener('workbench:dock-drawer', event => {
    agentRepOpen = event.detail === 'repertoire';
    agentAutonomyOpen = event.detail === 'autonomy';
    renderAgentBar();
  });
  el('agent_goto_studio')?.addEventListener('click', () => window.workbenchShowTab?.('studio'));
  el('agent_warn_library')?.addEventListener('click', () => window.workbenchShowTab?.('library'));
  el('agent_goto_library')?.addEventListener('click', () => window.workbenchShowTab?.('library'));
  const openBlockedLibrary = () => {
    const body = activeAgentBody();
    const hasBlocked = (catalog?.gestures?.[body] || []).some(g => g.agent_allowed === false);
    openStudioLibrary(body, hasBlocked ? 'agent_blocked' : 'all');
  };
  el('agent_inspect_blocked')?.addEventListener('click', openBlockedLibrary);
  el('agent_safe_inspect')?.addEventListener('click', openBlockedLibrary);
  el('agent_expr_stop')?.addEventListener('click', async () => {
    stopPreview();
    agentLiveActive = null;
    try { await post({ action: 'stop' }); } catch {}
    renderAgentBar();
  });
  window.addEventListener('workbench:agent-status', event => {
    const detail = event.detail;
    if (detail?.message) notice(detail.message);
  });
  window.addEventListener('workbench:agent-expression', async event => {
    const detail = event.detail;
    if (!detail?.design || !detail.body) return;
    agentLiveActive = {
      body: detail.body, name: detail.design.name || '表达方案',
      summary: detail.summary || '', mode: detail.mode, kind: detail.kind || detail.design.moment || 'reply',
    };
    renderAgentBar();
    if (detail.mode === 'screen') {
      stopPreview();
      await animate(detail.design, detail.body);
      agentLiveActive = null;
      try { await load(false); } catch {}
      renderAgentBar();
    } else {
      setTimeout(async () => {
        try { await load(false); } catch {}
        if (status?.run?.status !== 'running') agentLiveActive = null;
        renderAgentBar();
      }, 1500);
    }
  });

  // ---------------------------------------------------------------- library
  for (const button of document.querySelectorAll('[data-library-filter]')) {
    button.onclick = () => { libraryFilter = button.dataset.libraryFilter; renderLibrary(); };
  }
  for (const button of document.querySelectorAll('[data-library-agent-filter]')) {
    button.onclick = () => { libraryAgentFilter = button.dataset.libraryAgentFilter; renderLibrary(); };
  }
  el('library_search').addEventListener('input', () => renderLibrary());
  el('library_export_csv').onclick = () => download('csv');
  el('library_export_json').onclick = () => download('json');
  async function download(format) {
    try {
      const response = await api('studio/export?format=' + format);
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement('a'); link.href = url;
      link.download = (response.headers.get('Content-Disposition')?.match(/filename="([^"]+)"/) || [])[1] || 'studio.' + format;
      link.click(); setTimeout(() => URL.revokeObjectURL(url), 1500);
    } catch (error) { notice(error.message, true); }
  }
  function bodyAgentStatusHtml(item, body) {
    const check = item.agent_check?.[body];
    if (!check) return '';
    if (!hasMotion(item, body)) return '<span class="agent-badge muted">未编排动作</span>';
    if (check.hardware_ok) return '<span class="agent-badge ok">🤖 Agent 实机可执行</span>';
    const cls = check.high_risk ? 'danger' : 'warn';
    const label = check.high_risk ? '⚠ 含高风险动作 · 不可由 Agent 实机执行' : '🔒 暂不可由 Agent 实机执行';
    const reason = (check.reasons || []).join('；');
    return `<span class="agent-badge ${cls}" title="${escapeHtml(reason)}">${label}</span>`
      + (reason ? `<p class="hint agent-block-reason">${escapeHtml(reason)}</p>` : '');
  }
  function renderLibrary() {
    for (const button of document.querySelectorAll('[data-library-filter]')) button.setAttribute('aria-pressed', String(button.dataset.libraryFilter === libraryFilter));
    for (const button of document.querySelectorAll('[data-library-agent-filter]')) button.setAttribute('aria-pressed', String(button.dataset.libraryAgentFilter === libraryAgentFilter));
    const query = el('library_search').value.trim().toLowerCase();
    const list = library.filter(item => {
      if (libraryFilter !== 'all' && team.group && item.group !== team.group) return false;
      if (query && ![item.name, item.intent, item.group, ...item.owners].join(' ').toLowerCase().includes(query)) return false;
      const anyOk = item.agent_enabled !== false && BODIES.some(b => item.agent_check?.[b]?.hardware_ok);
      const anyBlocked = item.agent_enabled === false || BODIES.some(b => hasMotion(item, b) && !item.agent_check?.[b]?.hardware_ok);
      if (libraryAgentFilter === 'agent_ok') return anyOk;
      if (libraryAgentFilter === 'agent_blocked') return anyBlocked;
      return true;
    });
    el('library_count').textContent = list.length + ' 个方案';
    const navBadge = el('nav_library_count');
    if (navBadge) navBadge.textContent = library.length ? String(library.length) : '';
    el('library_list').innerHTML = list.length ? list.map(item => {
      const history = expanded.has(item.id) ? `<ol class="history-list">${[...item.history].reverse().map(h => `<li><strong>v${h.version}</strong><span>${new Date(h.saved_at).toLocaleString('zh-CN', { hour12: false })}</span><span>${h.saved_by === 'researcher' ? '研究人员保存' : '参与者保存'}${h.change_kind === 'technical' ? ' · 技术替代' : ''}</span><span class="grow-min">${escapeHtml(h.change_note || '')}</span><button type="button" class="soft" data-open-version="${item.id}:${h.version}">打开这一版</button></li>`).join('')}</ol>` : '';
      const enabled = item.agent_enabled !== false;
      const momentTag = `<span class="agent-pill moment">${MOMENT_LABEL[item.moment || 'reply']}</span>`;
      return `<article class="design-card">
        <header><div class="grow-min"><h3>${escapeHtml(item.name)}</h3>${item.intent.startsWith(item.name) && item.intent.length <= item.name.length + 2 ? '' : `<p class="intent">${escapeHtml(item.intent)}</p>`}</div>${momentTag}<label class="agent-design-toggle" title="勾选后，在 Agent 自主模式下该方案会提供给单模型或自主在场环路使用（危险动作仍自动受保护）"><input type="checkbox" data-agent-design="${item.id}" ${enabled ? 'checked' : ''}><span>🤖 Agent 调用</span></label><span class="pill subtle">v${item.version}</span></header>
        <p class="owners">${escapeHtml(item.group)} · ${escapeHtml(item.owners.join(' ') || '未填编号')} · ${new Date(item.saved_at).toLocaleString('zh-CN', { hour12: false })}</p>
        <div class="design-bodies">${BODIES.map(body => `<div class="design-body ${body}"><div class="design-body-head"><strong>${NAME[body]}</strong>${bodyAgentStatusHtml(item, body)}</div><p>${escapeHtml(summary(item, body))}</p>${item.bodies[body].tone ? `<p class="hint">语气：${escapeHtml(item.bodies[body].tone)}</p>` : ''}${item.bodies[body].notes ? `<p class="hint">${escapeHtml(item.bodies[body].notes)}</p>` : ''}</div>`).join('')}</div>
        ${item.continuity ? `<p class="hint design-reason">联系与差异：${escapeHtml(item.continuity)}</p>` : ''}
        <div class="row card-actions"><button type="button" class="primary" data-open="${item.id}">打开编辑</button><button type="button" class="soft" data-rehearse="${item.id}">💬 同步到对话</button><button type="button" class="soft" data-history="${item.id}" aria-expanded="${expanded.has(item.id)}">版本记录（${item.history.length}）</button><button type="button" class="soft" data-copy="${item.id}">复制为新方案</button><button type="button" class="soft danger-text" data-archive="${item.id}">归档</button></div>
        ${history}</article>`;
    }).join('') : `<div class="library-empty"><h3>${library.length ? '没有符合条件的方案' : '还没有保存的方案'}</h3><p>在“编排设计”里完成一套表达后，点“保存版本”。</p></div>`;
  }
  el('library_list').addEventListener('change', async event => {
    const box = event.target.closest('input[data-agent-design]');
    if (!box) return;
    const designId = box.dataset.agentDesign;
    const enabled = box.checked;
    try {
      const res = await post({ action: 'agent_design', design_id: designId, enabled });
      const item = library.find(x => x.id === designId);
      if (item) item.agent_enabled = enabled;
      if (res.agent && status) status.agent = res.agent;
      renderLibrary();
      renderAgentBar();
      notice(enabled ? '已允许 Agent 在对话中调用该方案。' : '已从 Agent 可调用清单中移除该方案。');
    } catch (error) {
      box.checked = !enabled;
      notice(error.message, true);
    }
  });
  el('library_list').addEventListener('click', async event => {
    const target = event.target.closest('button');
    if (!target) return;
    const find = id => library.find(item => item.id === id);
    if (target.dataset.history) { expanded.has(target.dataset.history) ? expanded.delete(target.dataset.history) : expanded.add(target.dataset.history); renderLibrary(); return; }
    if (target.dataset.open || target.dataset.openVersion || target.dataset.copy) {
      if (dirty && !await askConfirm('编辑区有未保存的修改，打开会替换它们。继续？', { okLabel: '打开' })) return;
      let item, version;
      if (target.dataset.openVersion) {
        const [id, v] = target.dataset.openVersion.split(':'); version = Number(v);
        item = version === find(id)?.version ? find(id) : await fetchVersion(id, version);
      } else item = find(target.dataset.open || target.dataset.copy);
      if (!item) return;
      draft = clean(item); selected = null; adding = null;
      if (target.dataset.copy) { draft.name = (item.name || '') + '（副本）'; origin = null; dirty = true; }
      else { origin = { id: item.id, version: item.version }; dirty = false; }
      persist(); renderAll(); window.workbenchShowTab?.('studio');
      setStatus(target.dataset.copy ? '已复制为新方案，保存时会成为另一套作品。' : `已打开 v${item.version}。修改后保存会成为新的版本。`);
      return;
    }
    if (target.dataset.rehearse) {
      const item = find(target.dataset.rehearse);
      if (item) {
        await startRehearsal(clean(item), { id: item.id, version: item.version }, false);
        window.workbenchShowTab?.('studio');
      }
      return;
    }
    if (target.dataset.archive) {
      const item = find(target.dataset.archive);
      if (!item || !await askConfirm(`归档「${item.name}」？它会从作品库隐藏，导出的记录里仍保留全部版本。`, { okLabel: '归档', danger: true })) return;
      try { await post({ action: 'archive', design_id: item.id }); await load(); renderLibrary(); renderAgentBar(); } catch (error) { notice(error.message, true); }
    }
  });
  async function fetchVersion(id, version) {
    // Older versions are kept server-side; the full export holds them.
    try {
      const data = await (await api('studio/export?format=json')).json();
      return data.designs.find(item => item.id === id && item.version === version) || null;
    } catch (error) { notice(error.message, true); return null; }
  }

  // ---------------------------------------------------------------- start
  window.addEventListener('workbench:tab', event => {
    if (event.detail === 'library') renderLibrary();
    if (event.detail === 'studio') renderAgentBar();
  });
  (async () => {
    try {
      await load();
      try { const saved = JSON.parse(localStorage.getItem(DRAFT_KEY) || 'null'); if (saved?.draft?.bodies) ({ draft, origin, dirty } = saved); } catch {}
      draft = { ...blankDraft(), ...draft, bodies: { reachy: { ...blankBody(), ...draft.bodies.reachy }, go2: { ...blankBody(), ...draft.bodies.go2 } } };
      if (status.rehearsal) tellModel(null);  // a reload ends an earlier rehearsal's tone
      if (origin && !library.some(item => item.id === origin.id)) { origin = null; dirty = true; }  // another data folder
      renderTeam(); renderAll(); renderRehearsal(); renderLibrary(); renderAgentBar();
    } catch (error) { setStatus('编排设计没有加载：' + error.message); }
    setInterval(async () => { try { await load(false); renderRunState(); renderTeam(); renderAgentBar(); } catch {} }, 1000);
  })();
})();
