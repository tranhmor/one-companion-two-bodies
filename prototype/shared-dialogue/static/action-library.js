"use strict";
// Unified Action Library UI, crisp kinematic vector icons, and universal 104-Mini + 26-Go2
// SVG preview animator. Shared by 动作控制 (console.js) and 编排设计 (studio.js).
(() => {
  const NAME = { reachy: 'Mini', go2: 'Go2' };
  const RAW_LABEL_KEY = 'workbench.showRawActionLabels';
  const fmt = seconds => (Math.round((Number(seconds) || 0) * 10) / 10).toString();
  const esc = text => String(text ?? '').replace(/[&<>"']/g, c => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));

  // ---------- 10 clean linear SVG kinematic icons (replaces repetitive 🙂/🎵 emojis) ----------
  const ICON_PATHS = {
    nod: '<path d="M12 4v16"/><path d="m8 8 4-4 4 4"/><path d="m8 16 4 4 4-4"/>',
    turn: '<path d="M4 12h16"/><path d="m8 8-4 4 4 4"/><path d="m16 8 4 4-4 4"/>',
    tilt: '<path d="M5 15a8 8 0 0 1 14 0"/><path d="m4 11 1 4 4-1"/><path d="m20 11-1 4-4-1"/>',
    translate: '<path d="M5 9h14"/><path d="m15 5 4 4-4 4"/><path d="M19 15H5"/><path d="m9 11-4 4 4 4"/>',
    antenna: '<path d="M8 18 6 7"/><path d="M16 18 18 7"/><circle cx="6" cy="6" r="1.5"/><circle cx="18" cy="6" r="1.5"/><path d="M9 13c1.5-1.5 4.5-1.5 6 0"/>',
    burst: '<path d="M13 3 6 13h5l-1 8 8-11h-5z"/>',
    wave: '<path d="M3 13c2.5-5 5-5 7.5 0s5 5 7.5 0c1.2-2.4 2.1-3.3 3-3.3"/>',
    paw: '<circle cx="8" cy="8.5" r="1.6"/><circle cx="12" cy="6.8" r="1.6"/><circle cx="16" cy="8.5" r="1.6"/><path d="M8 15.5c0-2.5 1.8-4 4-4s4 1.5 4 4c0 1.7-1.4 2.5-4 2.5s-4-.8-4-2.5Z"/>',
    stance: '<path d="M5 18h14"/><path d="M12 5v9"/><path d="m8.5 10.5 3.5 3.5 3.5-3.5"/>',
    step: '<path d="M5 17h11"/><path d="m12 13 4 4-4 4"/><path d="M5 8h7a3 3 0 0 1 3 3v1"/>',
  };

  function iconHtml(iconKey, body) {
    const key = ICON_PATHS[iconKey] ? iconKey : (body === 'go2' ? 'paw' : 'nod');
    return `<span class="action-icon icon-${key}" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">${ICON_PATHS[key]}</svg></span>`;
  }

  // ---------- Robot SVG figures & universal pose engine ----------
  const FIG = {
    reachy: '<svg viewBox="0 0 120 110" class="fig fig-mini"><ellipse cx="60" cy="100" rx="34" ry="5" class="fig-shadow"/>'
      + '<g data-part="body"><path d="M31 97q1-26 29-26t29 26Z" class="fig-shell"/><path d="M34 96q26-5 52 0Z" class="fig-mini-shade"/><rect x="52" y="64" width="16" height="11" rx="5" class="fig-neck"/></g>'
      + '<g data-part="head"><g data-part="ant-l"><path d="M42 28 36 8" class="fig-line"/><path d="M37 22h6m-7-4h6" class="fig-coil"/><circle cx="36" cy="8" r="2.2" class="fig-eye"/></g>'
      + '<g data-part="ant-r"><path d="M78 28 84 8" class="fig-line"/><path d="M77 22h6m-5-4h6" class="fig-coil"/><circle cx="84" cy="8" r="2.2" class="fig-eye"/></g>'
      + '<rect x="20" y="25" width="80" height="45" rx="18" class="fig-shell"/><path d="M28 64q32 5 64 0" class="fig-mini-chin"/>'
      + '<circle cx="44" cy="48" r="13" class="fig-eye-ring"/><circle cx="44" cy="48" r="10.5" class="fig-eye"/>'
      + '<circle cx="76" cy="48" r="13" class="fig-eye-ring"/><circle cx="76" cy="48" r="10.5" class="fig-eye"/>'
      + '<path d="M57 48h6" class="fig-line"/>'
      + '<circle cx="48" cy="44" r="3.4" class="fig-glint"/><circle cx="40.5" cy="52" r="1.4" class="fig-glint-soft"/>'
      + '<circle cx="80" cy="44" r="3.4" class="fig-glint"/><circle cx="72.5" cy="52" r="1.4" class="fig-glint-soft"/></g></svg>',
    go2: '<svg viewBox="0 0 150 108" class="fig fig-go2"><ellipse cx="78" cy="93" rx="52" ry="5" class="fig-go2-shadow"/>'
      + '<g data-part="far-legs">'
      + '<path d="M64 49 72 66" class="fig-go2-far-thigh"/><path d="M72 66 66 86" class="fig-go2-far-shin"/><circle cx="72" cy="66" r="3.2" class="fig-go2-far-joint"/><circle cx="66" cy="87" r="4" class="fig-go2-far-paw"/>'
      + '<path d="M116 49 124 66" class="fig-go2-far-thigh"/><path d="M124 66 118 86" class="fig-go2-far-shin"/><circle cx="124" cy="66" r="3.2" class="fig-go2-far-joint"/><circle cx="118" cy="87" r="4" class="fig-go2-far-paw"/>'
      + '</g>'
      + '<g data-part="torso">'
      + '<path d="M47 49h67l-4 10q-2 3-7 3H56q-5 0-7-3Z" class="fig-go2-belly"/>'
      + '<path d="M42 32q3-4 11-4h58q9 0 14 6l5 8q1 5-4 9l-9 3H44Z" class="fig-go2-shell"/>'
      + '<path d="M45 48h78l-6 5H45Z" class="fig-go2-shade"/>'
      + '<rect x="57" y="26" width="51" height="5.5" rx="2.75" class="fig-go2-saddle"/>'
      + '<rect x="65" y="37" width="32" height="3.2" rx="1.6" class="fig-go2-accent"/>'
      + '<path d="M127 40l2 5" class="fig-go2-taillight"/>'
      + '<path d="M45 31H32q-10 0-13 8l-2 7q0 7 7 9l19 1q4 0 4-5V35q0-4-2-4Z" class="fig-go2-head"/>'
      + '<path d="M21 53q5 9 14 2Z" class="fig-go2-lidar"/><path d="M24 55q3 2.5 7 1" class="fig-go2-lidar-glint"/>'
      + '<rect x="20.5" y="38.5" width="14.5" height="6.2" rx="3.1" class="fig-go2-visor"/><circle cx="24.5" cy="41.4" r="1.5" class="fig-glint"/>'
      + '<path d="M44 32.5v22" class="fig-go2-collar"/>'
      + '</g>'
      + '<g data-part="leg-rear">'
      + '<path d="M115 69 108 87" class="fig-go2-shin"/><circle cx="108" cy="88" r="4.4" class="fig-go2-paw"/><circle cx="115" cy="69" r="3.8" class="fig-go2-knee"/>'
      + '<path d="M102 50q5-5 11 0l6 17q-2 5-8 3l-9-14Z" class="fig-go2-thigh"/>'
      + '<circle cx="107" cy="52" r="6.6" class="fig-go2-hip"/><circle cx="107" cy="52" r="2.8" class="fig-go2-hip-core"/>'
      + '</g>'
      + '<g data-part="paw">'
      + '<path d="M60 69 53 87" class="fig-go2-shin"/><circle cx="53" cy="88" r="4.4" class="fig-go2-paw"/><circle cx="60" cy="69" r="3.8" class="fig-go2-knee"/>'
      + '<path d="M47 50q5-5 11 0l6 17q-2 5-8 3l-9-14Z" class="fig-go2-thigh"/>'
      + '<circle cx="52" cy="52" r="6.6" class="fig-go2-hip"/><circle cx="52" cy="52" r="2.8" class="fig-go2-hip-core"/>'
      + '</g></svg>'
  };

  const ZERO = { pitch: 0, yaw: 0, roll: 0, body_yaw: 0, left: 0, right: 0, paw: 0, shift_x: 0, shift_y: 0, stride: 0 };

  function applyPose(host, body, pose) {
    if (!host) return;
    const p = { ...ZERO, ...pose };
    const set = (part, transform) => { const node = host.querySelector(`[data-part="${part}"]`); if (node) node.style.transform = transform; };
    if (body === 'reachy') {
      const tx = -p.yaw * .35 + p.shift_x;
      const ty = -p.pitch * .45 + p.shift_y;
      set('head', `translate(${tx}px, ${ty}px) rotate(${-p.roll}deg) scale(${1 - Math.abs(p.yaw) * .003}, 1)`);
      set('body', `translateX(${-p.body_yaw * .25}px) scale(${1 - Math.abs(p.body_yaw) * .004}, 1)`);
      set('ant-l', `rotate(${-p.left}deg)`);
      set('ant-r', `rotate(${p.right}deg)`);
    } else {
      const tx = -p.yaw * .45 + p.shift_x;
      const ty = Math.abs(p.roll) * .2 + p.shift_y;
      set('torso', `translate(${tx}px, ${ty}px) rotate(${p.pitch}deg) skewY(${p.roll * .32}deg)`);
      set('paw', `translate(${p.shift_x}px, ${-p.pitch * .32 + p.shift_y * .85}px) rotate(${-p.paw + p.stride}deg)`);
      set('leg-rear', `translate(${p.shift_x}px, ${p.pitch * .32 + p.shift_y * .85}px) rotate(${-p.stride}deg)`);
      set('far-legs', `translate(${p.shift_x}px, ${p.shift_y * .85}px)`);
    }
  }

  function evalKeyframes(frames, t, restSeconds = 0.6) {
    const seq = frames.map(f => ({ seconds: f.seconds || 0.7, pose: f }));
    seq.push({ seconds: restSeconds, pose: ZERO });
    let prev = ZERO, sum = 0;
    for (const frame of seq) {
      if (t <= sum + frame.seconds) {
        const k = Math.min(1, Math.max(0, (t - sum) / Math.max(frame.seconds, .05)));
        const e = k * k * (3 - 2 * k);
        const out = { ...ZERO };
        for (const key of Object.keys(ZERO)) {
          out[key] = (prev[key] || 0) + ((frame.pose[key] || 0) - (prev[key] || 0)) * e;
        }
        return out;
      }
      sum += frame.seconds;
      prev = frame.pose;
    }
    return { ...ZERO };
  }

  function presetPose(body, presetOrItem, t, seconds) {
    const item = typeof presetOrItem === 'object' && presetOrItem ? presetOrItem : null;
    const preset = item ? item.id : presetOrItem;
    const dur = Math.max(seconds || item?.seconds || 3, .1);
    const k = (t % dur) / dur;
    const env = Math.sin(k * Math.PI);
    const s = Math.sin(k * Math.PI * 2);
    const s2 = Math.sin(k * Math.PI * 4);
    const fast = Math.sin(k * Math.PI * 6);

    // Go2 keyframe-backed presets play their exact degree trajectory!
    if (body === 'go2' && item?.keyframes?.length) {
      return evalKeyframes(item.keyframes, t % dur, 0.6);
    }
    // Go2 bounded micro-step presets animate directional shift + leg stride.
    if (body === 'go2' && item?.move) {
      const m = item.move;
      const stride = Math.sin(k * Math.PI * 8) * 14 * env;
      const sx = -Math.sign(m.vx || 0) * 16 * env;
      const sy = Math.sign(m.vy || 0) * 5 * env;
      const yaw = Math.sign(m.vyaw || 0) * 12 * env;
      return { ...ZERO, shift_x: sx, shift_y: Math.abs(stride) * .12, roll: sy, yaw, stride };
    }

    const motifs = {
      simple_nod: { pitch: -11 * fast, left: 10 * fast, right: 10 * fast },
      yeah_nod: { pitch: -10 * Math.max(0, Math.sin(k * Math.PI * 4)), left: 12 * s2, right: 12 * s2 },
      uh_huh_tilt: { pitch: -9 * s2, roll: 12 * s, left: 12 * s, right: -8 * s },
      head_tilt_roll: { roll: 15 * s, left: 12 * s, right: -12 * s },
      cheerful1: { yaw: 14 * fast, roll: 8 * s, body_yaw: 10 * s, left: 22 * fast, right: -22 * fast },
      dance1: { yaw: 12 * s, roll: 10 * fast, pitch: 6 * fast, left: 25 * fast, right: 25 * s },
      no1: { yaw: 18 * s2, left: 12 * s2, right: -12 * s2 },
      side_glance_flick: { yaw: 24 * Math.sin(Math.min(1, k * 1.4) * Math.PI), left: 18 * env, right: -10 * env },
      chin_lead: { pitch: 12 * env, shift_y: -5 * env, left: 20 * env, right: 20 * env },
      neck_recoil: { pitch: -6 * env, shift_y: 5 * env, left: -24 * env, right: -24 * env },
      side_to_side_sway: { shift_x: 11 * s, left: 14 * s, right: -14 * s },
      serenity1: { shift_y: 2 * s, left: 24 * s, right: 24 * s },
      surprised1: { pitch: 12 * env, shift_y: -6 * env, left: 32 * env, right: 32 * env },
      grid_snap: { yaw: 16 * Math.sign(s2), pitch: 10 * Math.sign(s), left: 10 * Math.sign(s), right: -10 * Math.sign(s) },
      // Go2 official & stance motifs
      handshake: { paw: -42 * Math.max(0, env) * (1 + .2 * fast), roll: 3 * s },
      stretch: { pitch: -11 * env, shift_y: 4 * env },
      squat: { pitch: 9 * s },
      sway: { roll: 10 * s, yaw: 6 * s },
      twist: { yaw: 10 * s },
      heart: { paw: -36 * env, pitch: 4 * fast },
      bow: { paw: -22 * Math.max(0, fast), pitch: -4 * env },
      content: { roll: 8 * s2, pitch: 5 * fast, yaw: 7 * s },
      dance2: { roll: 10 * fast, yaw: 10 * s2, pitch: 6 * s, stride: 10 * fast },
      sit_hold: { pitch: 13 * env, shift_y: 8 * env },
      lie_hold: { pitch: -2 * env, shift_y: 16 * env },
    };
    if (preset === 'dance1' && body === 'go2') {
      return { ...ZERO, roll: 9 * s2, pitch: 7 * fast, yaw: 8 * s, paw: -18 * Math.max(0, s2) };
    }
    if (motifs[preset]) return { ...ZERO, ...motifs[preset] };

    // Span-driven synthesizer for ALL remaining Reachy Mini 104 official recordings!
    if (body === 'reachy' && item?.spans) {
      const sp = item.spans;
      const clamp = (v, lim) => Math.min(lim, Math.max(-lim, v));
      const freq = item.icon === 'burst' ? fast : item.icon === 'antenna' ? s : s2;
      const secondary = item.icon === 'wave' ? fast : s;
      return {
        ...ZERO,
        roll: clamp((sp.r || 0) * 0.42, 20) * secondary,
        pitch: clamp((sp.p || 0) * 0.45, 18) * freq,
        yaw: clamp((sp.y || 0) * 0.36, 26) * secondary,
        body_yaw: clamp((sp.by || 0) * 0.30, 22) * s,
        left: clamp((sp.al || 0) * 0.28, 34) * freq,
        right: clamp((sp.ar || 0) * 0.28, 34) * (sp.al === sp.ar ? freq : -secondary),
        shift_x: clamp((sp.ty || 0) * 0.16, 8) * s,
        shift_y: clamp((sp.tz || 0) * 0.14, 7) * env,
      };
    }
    return { ...ZERO, roll: 8 * s };
  }

  // ---------- Raw label preference (researcher only; participant always sees neutral) ----------
  function showRawAllowed() {
    return document.body.dataset.audience !== 'participant';
  }
  function wantsRawLabels() {
    if (!showRawAllowed()) return false;
    try { return localStorage.getItem(RAW_LABEL_KEY) === 'true'; } catch { return false; }
  }
  function setWantsRawLabels(flag) {
    try { localStorage.setItem(RAW_LABEL_KEY, flag ? 'true' : 'false'); } catch {}
  }
  function displayName(body, item, forceNeutral = false) {
    if (!item) return '';
    if (body === 'go2') return item.label || item.neutral_label || item.id;
    const neutral = item.neutral_label || item.label || item.id;
    if (forceNeutral || !wantsRawLabels()) return neutral;
    const raw = item.raw_label || item.label;
    return raw && raw !== neutral ? `${raw} · ${neutral}` : neutral;
  }

  const TIER_INFO = {
    verified: { text: '已实测', cls: 'tier-ok' },
    mcf_untested: { text: '待快测', cls: 'tier-warn' },
    move_bounded: { text: '需空地', cls: 'tier-move' },
  };

  // ---------- Unified Slide-Out Action Library Drawer ----------
  let state = null;   // { mode, body, items, categories, recommended, defaults, selectedSet, ... }
  let previewRaf = null;
  let previewItem = null;
  let addedCount = 0;

  function dialog() { return document.getElementById('action_library_dialog'); }

  function stopDrawerPreview() {
    if (previewRaf) { cancelAnimationFrame(previewRaf); previewRaf = null; }
    previewItem = null;
    const dlg = dialog();
    if (!dlg) return;
    const fig = dlg.querySelector('[data-drawer-figure]');
    if (fig && state) applyPose(fig, state.body, ZERO);
    for (const btn of dlg.querySelectorAll('.al-preview-btn.playing')) {
      btn.classList.remove('playing');
      btn.textContent = '▶';
    }
  }

  function startDrawerPreview(item) {
    if (!state || !item) return;
    if (previewItem?.id === item.id) { stopDrawerPreview(); return; }
    stopDrawerPreview();
    previewItem = item;
    const dlg = dialog();
    const fig = dlg.querySelector('[data-drawer-figure]');
    const caption = dlg.querySelector('[data-drawer-preview-title]');
    const sub = dlg.querySelector('[data-drawer-preview-sub]');
    if (caption) caption.textContent = displayName(state.body, item);
    if (sub) {
      const riskNote = item.agent_allowed === false && item.agent_block_reason ? ` · ⚠ ${item.agent_block_reason}` : '';
      sub.textContent = `${fmt(item.seconds)}s · ${item.detail || item.parts || item.id}${riskNote}`;
    }
    const btn = dlg.querySelector(`.al-preview-btn[data-preview-id="${CSS.escape(item.id)}"]`);
    if (btn) { btn.classList.add('playing'); btn.textContent = '■'; }
    const start = performance.now();
    const duration = Math.min(Math.max(item.seconds || 3, 1.4), 6.0);
    const tick = now => {
      if (!previewItem || previewItem.id !== item.id) return;
      const elapsed = (now - start) / 1000;
      if (elapsed >= duration) { stopDrawerPreview(); return; }
      applyPose(fig, state.body, presetPose(state.body, item, elapsed, item.seconds || duration));
      previewRaf = requestAnimationFrame(tick);
    };
    previewRaf = requestAnimationFrame(tick);
  }

  function matchesDuration(item, filter) {
    const s = Number(item.seconds) || 0;
    if (filter === 'short') return s <= 3.0;
    if (filter === 'medium') return s > 3.0 && s <= 7.0;
    if (filter === 'long') return s > 7.0;
    return true;
  }

  function filteredItems() {
    if (!state) return [];
    const q = state.search.trim().toLowerCase();
    return state.items.filter(item => {
      if (state.onlySelected && !state.selectedSet.has(item.id)) return false;
      if (state.agentFilter === 'agent_ok' && item.agent_allowed === false) return false;
      if (state.agentFilter === 'agent_blocked' && item.agent_allowed !== false) return false;
      if (state.category !== 'all' && item.category !== state.category) return false;
      if (!matchesDuration(item, state.duration)) return false;
      if (!q) return true;
      return [item.neutral_label, item.raw_label, item.label, item.id, item.category, item.parts, item.detail, item.sdk, item.risk_label, item.agent_block_reason]
        .some(v => v && String(v).toLowerCase().includes(q));
    });
  }

  function renderDrawer() {
    const dlg = dialog();
    if (!dlg || !state) return;
    dlg.dataset.body = state.body;
    dlg.dataset.mode = state.mode;
    const isManage = state.mode === 'manage';
    const visible = filteredItems();

    // Header
    dlg.querySelector('#action_library_title').textContent =
      `${NAME[state.body]} 动作库（${state.items.length}）`;
    dlg.querySelector('[data-drawer-subtitle]').textContent = isManage
      ? '勾选加入常用动作面板；点右侧 ▶ 可在上方小窗预览动作轨迹。'
      : '点击卡片或「＋ 拼入」即可连续加入编排轨道；点 ▶ 先预览轨迹。';

    const figHost = dlg.querySelector('[data-drawer-figure]');
    if (figHost.dataset.body !== state.body) {
      figHost.dataset.body = state.body;
      figHost.innerHTML = FIG[state.body];
    }
    if (!previewItem) {
      const sample = visible[0] || state.items[0];
      dlg.querySelector('[data-drawer-preview-title]').textContent = sample ? displayName(state.body, sample) : '选择一个动作预览';
      dlg.querySelector('[data-drawer-preview-sub]').textContent = '点任意卡片上的 ▶ 即可看动作示意';
    }

    // Category tabs
    const catHost = dlg.querySelector('[data-drawer-categories]');
    const counts = { all: state.items.length };
    for (const item of state.items) counts[item.category] = (counts[item.category] || 0) + 1;
    catHost.innerHTML = ['all', ...state.categories].map(cat => {
      const label = cat === 'all' ? '全部' : cat;
      const active = state.category === cat;
      return `<button type="button" class="al-chip${active ? ' active' : ''}" data-al-cat="${esc(cat)}" aria-pressed="${active}">${esc(label)} <b>${counts[cat] || 0}</b></button>`;
    }).join('');

    // Duration pills
    for (const btn of dlg.querySelectorAll('[data-al-dur]')) {
      const active = btn.dataset.alDur === state.duration;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-pressed', String(active));
    }

    // Secondary toolbar controls
    const toolsHost = dlg.querySelector('[data-drawer-quick]');
    const rawOn = wantsRawLabels();
    const parts = [];
    const blockedCount = state.items.filter(i => i.agent_allowed === false).length;
    if (blockedCount > 0) {
      const okCount = state.items.length - blockedCount;
      parts.push(`<button type="button" class="al-tool${state.agentFilter === 'agent_ok' ? ' active' : ''}" data-al-agent="agent_ok" aria-pressed="${state.agentFilter === 'agent_ok'}">🤖 Agent 可用（${okCount}）</button>`);
      parts.push(`<button type="button" class="al-tool al-tool-risk${state.agentFilter === 'agent_blocked' ? ' active' : ''}" data-al-agent="agent_blocked" aria-pressed="${state.agentFilter === 'agent_blocked'}">⚠ 不可 Agent 执行（${blockedCount}）</button>`);
    }
    if (isManage) {
      parts.push(`<button type="button" class="al-tool${state.onlySelected ? ' active' : ''}" data-al-only-selected aria-pressed="${state.onlySelected}">仅看已选（${state.selectedSet.size}）</button>`);
      if (state.recommended?.length) {
        parts.push(`<button type="button" class="al-tool" data-al-recommended>推荐精选（${state.recommended.length}）</button>`);
      }
      parts.push(`<button type="button" class="al-tool" data-al-select-visible>全选当前（${visible.length}）</button>`);
      parts.push(`<button type="button" class="al-tool" data-al-clear-visible>取消当前</button>`);
    }
    if (state.body === 'reachy' && showRawAllowed()) {
      parts.push(`<label class="al-toggle"><input type="checkbox" data-al-raw-toggle ${rawOn ? 'checked' : ''}><span>附带原始名</span></label>`);
    }
    if (state.body === 'go2' && showRawAllowed() && state.onMoveAllowed) {
      parts.push(`<label class="al-toggle al-toggle-move" title="微步移动仅在空旷场地解锁；电脑模拟下始终可预览"><input type="checkbox" data-al-move-toggle ${state.go2MoveAllowed ? 'checked' : ''}><span>允许实机微步（需空地）</span></label>`);
    }
    toolsHost.innerHTML = parts.join('');
    toolsHost.hidden = !parts.length;

    // Cards list
    const grid = dlg.querySelector('[data-drawer-grid]');
    if (!visible.length) {
      grid.innerHTML = '<div class="al-empty"><p>没有匹配的动作，换个关键词或清空筛选试试。</p></div>';
    } else {
      grid.innerHTML = visible.map(item => {
        const checked = isManage && state.selectedSet.has(item.id);
        const playing = previewItem?.id === item.id;
        const title = displayName(state.body, item);
        const highRisk = item.risk === 'high_risk';
        const agentBlocked = item.agent_allowed === false;
        const riskBadge = highRisk
          ? `<span class="al-risk risk-high" title="${esc(item.agent_block_reason || '高风险动作，禁止 Agent 实机自动触发')}">⚠ ${esc(item.risk_label || '高风险')}</span>`
          : agentBlocked
            ? `<span class="al-risk risk-untested" title="${esc(item.agent_block_reason || '暂不可由 Agent 实机自动触发')}">🔒 不可Agent</span>`
            : '';
        const tier = !riskBadge && state.body === 'go2' && item.tier && TIER_INFO[item.tier]
          ? `<span class="al-tier ${TIER_INFO[item.tier].cls}">${TIER_INFO[item.tier].text}</span>` : '';
        const meta = [item.seconds ? fmt(item.seconds) + 's' : '', item.parts || item.category].filter(Boolean).join(' · ');
        const blockLine = agentBlocked && item.agent_block_reason
          ? `<small class="al-block-note">${esc(item.agent_block_reason)}</small>` : '';
        const leftBadge = isManage
          ? `<span class="al-check${checked ? ' checked' : ''}" aria-hidden="true">${checked ? '✓' : ''}</span>`
          : '';
        const rightAction = isManage
          ? ''
          : `<span class="al-pick-tag">＋ 拼入</span>`;
        const cls = `al-card${checked ? ' selected' : ''}${playing ? ' previewing' : ''}${highRisk ? ' high-risk' : agentBlocked ? ' agent-blocked' : ''}`;
        const tip = [item.detail || item.id, item.agent_block_reason].filter(Boolean).join(' · ');
        return `<div class="${cls}" data-al-card="${esc(item.id)}" role="button" tabindex="0" aria-pressed="${isManage ? checked : false}" title="${esc(tip)}">`
          + `${leftBadge}${iconHtml(item.icon, state.body)}`
          + `<div class="al-card-body"><div class="al-card-head"><strong>${esc(title)}</strong>${riskBadge}${tier}</div><small>${esc(meta)}</small>${blockLine}</div>`
          + `${rightAction}`
          + `<button type="button" class="al-preview-btn${playing ? ' playing' : ''}" data-preview-id="${esc(item.id)}" aria-label="预览 ${esc(title)}" title="在顶部小窗预览动作">${playing ? '■' : '▶'}</button>`
          + `</div>`;
      }).join('');
    }

    // Footer
    const footStatus = dlg.querySelector('[data-drawer-status]');
    if (isManage) {
      footStatus.textContent = `已选 ${state.selectedSet.size} / ${state.items.length} 个常用动作${state.saving ? ' · 保存中…' : state.dirty ? ' · 已更新' : ''}`;
    } else {
      footStatus.textContent = addedCount
        ? `本次已拼入 ${addedCount} 块积木到 ${NAME[state.body]} 轨道`
        : `共 ${visible.length} 个可选动作 · 点卡片即可连续拼入`;
    }
    const resetBtn = dlg.querySelector('[data-al-reset]');
    resetBtn.hidden = !isManage || !state.defaults?.length;
  }

  async function commitSelection() {
    if (!state || state.mode !== 'manage' || !state.onSaveFeatured) return;
    const list = state.items.map(i => i.id).filter(id => state.selectedSet.has(id));
    state.saving = true;
    renderDrawer();
    try {
      await state.onSaveFeatured(list);
      state.dirty = true;
    } catch (error) {
      if (typeof notice === 'function') notice(error.message, true);
    } finally {
      if (state) {
        state.saving = false;
        renderDrawer();
      }
    }
  }

  function handleCardActivate(id, cardNode) {
    if (!state) return;
    const item = state.items.find(i => i.id === id);
    if (!item) return;
    if (state.mode === 'manage') {
      if (state.selectedSet.has(id)) state.selectedSet.delete(id);
      else state.selectedSet.add(id);
      renderDrawer();
      commitSelection();
    } else if (state.onPick) {
      const ok = state.onPick(item);
      if (ok !== false) {
        addedCount += 1;
        if (cardNode) {
          cardNode.classList.add('just-added');
          const tag = cardNode.querySelector('.al-pick-tag');
          if (tag) tag.textContent = '✓ 已拼入';
          setTimeout(() => {
            cardNode.classList.remove('just-added');
            if (tag) tag.textContent = '＋ 拼入';
          }, 700);
        }
        const footStatus = dialog()?.querySelector('[data-drawer-status]');
        if (footStatus) footStatus.textContent = `本次已拼入 ${addedCount} 块积木到 ${NAME[state.body]} 轨道`;
      }
    }
  }

  function bindDrawerOnce() {
    const dlg = dialog();
    if (!dlg || dlg.dataset.bound) return;
    dlg.dataset.bound = 'true';

    dlg.querySelector('[data-drawer-close]').onclick = () => close();
    dlg.querySelector('[data-al-done]').onclick = () => close();
    dlg.addEventListener('close', () => { stopDrawerPreview(); state?.onClose?.(); state = null; });
    dlg.addEventListener('click', event => { if (event.target === dlg) close(); });

    const searchInput = dlg.querySelector('[data-drawer-search]');
    searchInput.addEventListener('input', () => {
      if (!state) return;
      state.search = searchInput.value;
      renderDrawer();
    });

    dlg.addEventListener('click', event => {
      if (!state) return;
      const previewBtn = event.target.closest('[data-preview-id]');
      if (previewBtn) {
        event.stopPropagation();
        const item = state.items.find(i => i.id === previewBtn.dataset.previewId);
        startDrawerPreview(item);
        return;
      }
      const catBtn = event.target.closest('[data-al-cat]');
      if (catBtn) { state.category = catBtn.dataset.alCat; renderDrawer(); return; }
      const durBtn = event.target.closest('[data-al-dur]');
      if (durBtn) { state.duration = durBtn.dataset.alDur; renderDrawer(); return; }
      const agentBtn = event.target.closest('[data-al-agent]');
      if (agentBtn) {
        const next = agentBtn.dataset.alAgent;
        state.agentFilter = state.agentFilter === next ? 'all' : next;
        renderDrawer();
        return;
      }
      if (event.target.closest('[data-al-only-selected]')) {
        state.onlySelected = !state.onlySelected; renderDrawer(); return;
      }
      if (event.target.closest('[data-al-recommended]')) {
        state.selectedSet = new Set(state.recommended || []);
        renderDrawer(); commitSelection(); return;
      }
      if (event.target.closest('[data-al-select-visible]')) {
        for (const item of filteredItems()) state.selectedSet.add(item.id);
        renderDrawer(); commitSelection(); return;
      }
      if (event.target.closest('[data-al-clear-visible]')) {
        for (const item of filteredItems()) state.selectedSet.delete(item.id);
        renderDrawer(); commitSelection(); return;
      }
      if (event.target.closest('[data-al-reset]')) {
        state.selectedSet = new Set(state.defaults || []);
        renderDrawer(); commitSelection(); return;
      }
      const card = event.target.closest('[data-al-card]');
      if (card) handleCardActivate(card.dataset.alCard, card);
    });

    dlg.addEventListener('keydown', event => {
      if (event.key !== 'Enter' && event.key !== ' ') return;
      const card = event.target.closest('[data-al-card]');
      if (!card || event.target.closest('button')) return;
      event.preventDefault();
      handleCardActivate(card.dataset.alCard, card);
    });

    dlg.addEventListener('change', async event => {
      if (!state) return;
      if (event.target.matches('[data-al-raw-toggle]')) {
        setWantsRawLabels(event.target.checked);
        renderDrawer();
        window.dispatchEvent(new CustomEvent('workbench:action-labels'));
      } else if (event.target.matches('[data-al-move-toggle]')) {
        const enabled = event.target.checked;
        state.go2MoveAllowed = enabled;
        try { await state.onMoveAllowed?.(enabled); }
        catch (error) {
          state.go2MoveAllowed = !enabled;
          if (typeof notice === 'function') notice(error.message, true);
        }
        renderDrawer();
      }
    });
  }

  function open(options) {
    bindDrawerOnce();
    const dlg = dialog();
    if (!dlg) return;
    stopDrawerPreview();
    addedCount = 0;
    state = {
      mode: options.mode || 'pick',
      body: options.body || 'reachy',
      items: options.items || [],
      categories: options.categories || [],
      recommended: options.recommended || [],
      defaults: options.defaults || [],
      selectedSet: new Set(options.selected || []),
      go2MoveAllowed: !!options.go2MoveAllowed,
      onSaveFeatured: options.onSaveFeatured || null,
      onMoveAllowed: options.onMoveAllowed || null,
      onPick: options.onPick || null,
      onClose: options.onClose || null,
      search: '',
      category: 'all',
      duration: 'all',
      agentFilter: options.agentFilter || 'all',
      onlySelected: false,
      saving: false,
      dirty: false,
    };
    const searchInput = dlg.querySelector('[data-drawer-search]');
    if (searchInput) searchInput.value = '';
    renderDrawer();
    if (!dlg.open) dlg.showModal();
    searchInput?.focus();
  }

  function close() {
    const dlg = dialog();
    if (dlg?.open) dlg.close();
  }

  window.ActionLibrary = {
    FIG,
    ZERO,
    ICON_PATHS,
    TIER_INFO,
    iconHtml,
    applyPose,
    presetPose,
    displayName,
    wantsRawLabels,
    setRawLabels: setWantsRawLabels,
    open,
    close,
  };
})();
