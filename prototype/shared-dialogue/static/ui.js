"use strict";
// Control-panel chrome: minimal menu navigation, body chips, badges, dock drawers.
(() => {
  const el = id => document.getElementById(id);
  const navBtn = el('nav_menu_btn'), navMenu = el('nav_menu_popover'), navWrap = el('nav_menu_wrap');
  const navItems = [...document.querySelectorAll('#nav_menu_popover [data-tab]')];
  const NAV_LABELS = { studio: '工作台', library: '作品库', console: '动作控制', settings: '设置与记录' };
  const KEY = 'workbench.tab';
  const visible = item => !item.hidden;
  let current = 'studio';

  function setMenuOpen(open) {
    if (!navMenu || !navBtn) return;
    navMenu.hidden = !open;
    navBtn.setAttribute('aria-expanded', String(open));
  }
  window.workbenchSyncNavDot = () => {};

  function show(name, focus = false) {
    if (name === 'chat') name = 'studio';
    if (!navItems.some(item => item.dataset.tab === name && visible(item))) name = 'studio';
    current = name;
    for (const item of navItems) {
      const active = item.dataset.tab === name;
      if (active) item.setAttribute('aria-current', 'page'); else item.removeAttribute('aria-current');
      const panel = el(item.getAttribute('aria-controls'));
      if (panel) panel.hidden = !active;
      if (active && focus) item.focus();
    }
    if (el('nav_menu_label')) el('nav_menu_label').textContent = NAV_LABELS[name] || '工作台';
    setMenuOpen(false);
    try { localStorage.setItem(KEY, name); } catch {}
    window.dispatchEvent(new CustomEvent('workbench:tab', { detail: name }));
  }
  window.workbenchShowTab = show;

  navBtn?.addEventListener('click', event => {
    event.stopPropagation();
    setMenuOpen(navMenu.hidden);
  });
  document.addEventListener('click', event => {
    if (navMenu && !navMenu.hidden && !navWrap?.contains(event.target)) setMenuOpen(false);
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && navMenu && !navMenu.hidden) { setMenuOpen(false); navBtn?.focus(); }
  });
  navMenu?.addEventListener('keydown', event => {
    const step = event.key === 'ArrowDown' ? 1 : event.key === 'ArrowUp' ? -1 : 0;
    if (!step) return;
    event.preventDefault();
    const shown = navItems.filter(visible);
    const idx = shown.indexOf(document.activeElement);
    shown[(idx + step + shown.length) % shown.length]?.focus();
  });
  for (const item of navItems) {
    item.addEventListener('click', () => show(item.dataset.tab));
  }
  for (const back of document.querySelectorAll('[data-back-workspace]')) {
    back.addEventListener('click', () => show('studio'));
  }
  // 设置与记录: in-page jumps (the address hash carries the token, so no anchor links).
  for (const button of document.querySelectorAll('[data-jump]')) {
    button.addEventListener('click', () => el(button.dataset.jump)?.scrollIntoView({ behavior: 'smooth', block: 'start' }));
  }

  document.body.dataset.audience = 'researcher';
  let first = 'studio';
  try {
    let saved = localStorage.getItem(KEY);
    if (saved === 'chat') saved = 'studio';
    if (['devices', 'model', 'log'].includes(saved)) saved = 'settings';
    if (saved === 'sequence') saved = 'console';
    if (navItems.some(t => t.dataset.tab === saved)) first = saved;
  } catch {}
  show(first);

  let lastMode = null, sequenceBusy = false;
  function dot(id, kind) {
    const node = el(id); if (!node) return;
    node.className = 'tab-dot' + (kind ? ' ' + kind : '');
    syncNavDot();
  }
  function deviceLabel(body, device, simulation) {
    const name = body === 'reachy' ? 'Mini' : 'Go2';
    if (simulation) return [name + ' · 模拟', ''];
    if (!device) return [name + ' · 未知', ''];
    if (device.state === 'fault') return [name + ' · 异常', 'bad'];
    if (device.state === 'connecting') return [name + ' · 连接中', ''];
    if (!device.connected) return [name + ' · 未连', ''];
    const how = body === 'go2' && device.config?.audio_path === 'speaker' ? '音箱' : body === 'reachy' ? 'USB' : '喇叭';
    return [name + ' · ' + how, 'on'];
  }

  window.addEventListener('workbench:state', ({ detail: s }) => {
    if (!s) return;
    document.body.dataset.state = s.state || '';
    for (const body of ['reachy', 'go2']) el(body).classList.toggle('current', s.body === body);
    const bodyModes = s.body_modes || { reachy: s.simulation ? 'preview' : 'hardware', go2: s.simulation ? 'preview' : 'hardware' };
    const mode = s.output_mode || (s.simulation ? 'preview' : 'hardware');
    el('stage_mode').textContent = mode === 'mixed' ? '混合' : mode === 'hardware' ? '实机' : '排练';
    el('stage_mode').classList.toggle('hw', mode === 'hardware');
    el('stage_mode').classList.toggle('mixed', mode === 'mixed');
    el('stage_woz').hidden = s.mode !== 'woz';
    const dots = el('stage_devices');
    const rows = ['reachy', 'go2'].map(body => deviceLabel(body, s.devices?.[body], bodyModes[body] === 'preview'));
    const signature = JSON.stringify(rows);
    if (dots.dataset.signature !== signature) {
      dots.dataset.signature = signature;
      dots.replaceChildren(...rows.map(([text, kind]) => { const span = document.createElement('span'); span.textContent = text; if (kind) span.className = kind; return span; }));
    }
    // Dialogue takeover fold (in 动作控制): open on entering takeover, not during a sequence's scripted lines.
    if (el('woz_badge')) el('woz_badge').hidden = s.mode !== 'woz';
    if (s.mode === 'woz' && lastMode !== 'woz' && !sequenceBusy && el('woz_fold')) el('woz_fold').open = true;
    lastMode = s.mode;
    renderLast(s);
    const hwDevices = ['reachy', 'go2'].filter(b => bodyModes[b] === 'hardware').map(b => s.devices?.[b]).filter(Boolean);
    dot('dot_devices', hwDevices.some(d => d.state === 'fault') ? 'bad' : hwDevices.some(d => d.connected) ? 'on' : '');
  });
  window.addEventListener('workbench:motion', ({ detail: info }) => {
    if (!info) return;
    const running = info.status === 'running' || info.busy;
    sequenceBusy = running && info.kind === 'sequence';
    dot('dot_sequence', sequenceBusy ? 'busy' : '');
    if (sequenceBusy && el('sequence_fold')) el('sequence_fold').open = true;
  });

  // Latest line under the waveform; the full transcript opens in a drawer.
  const dialog = el('history_dialog'), strip = el('last_turn');
  let lastKey = '';
  function renderLast(s) {
    const live = window.workbenchLive;
    if (live && live.captionAt && performance.now() - live.captionAt < 2500) return;  // live caption on screen
    const turns = (s.turns || []).filter(t => !t.deleted), last = turns[turns.length - 1];
    el('new')?.classList.toggle('needs-session', s.state === 'idle');
    el('last_count').textContent = turns.length ? turns.length + ' 条 ›' : '全部 ›';
    el('history_count').textContent = '同一份共享记忆 · ' + turns.length + ' 条 · 场次 ' + (s.session_id || '').slice(0, 10);
    const tally = { all: turns.length, user: 0, reachy: 0, go2: 0 };
    for (const turn of turns) tally[turn.role === 'user' ? 'user' : (turn.body || 'reachy')] += 1;
    for (const key of Object.keys(tally)) el('count_' + key).textContent = tally[key];
    if (!last) {
      delete strip.dataset.role; delete strip.dataset.body;
      el('last_meta').textContent = '💬';
      el('last_text').textContent = s.state === 'idle' ? '还没有对话' : '还没有对话，说一句试试';
      lastKey = ''; return;
    }
    strip.dataset.role = last.role; strip.dataset.body = last.body || '';
    el('last_meta').textContent = (last.role === 'user' ? '🙂' : last.body === 'go2' ? '🐕' : '🤖') + (last.source === 'woz' ? ' WoZ' : '');
    el('last_text').textContent = last.text;
    const key = last.id + '|' + last.text;
    if (lastKey && key !== lastKey) { strip.classList.remove('fresh'); void strip.offsetWidth; strip.classList.add('fresh'); }
    lastKey = key;
  }
  strip.addEventListener('click', () => {
    if (typeof dialog.showModal === 'function') dialog.showModal(); else dialog.setAttribute('open', '');
    chat.scrollTop = chat.scrollHeight;
  });
  el('history_close').addEventListener('click', () => dialog.close());
  for (const button of document.querySelectorAll('.history-filter button')) {
    button.addEventListener('click', () => {
      for (const other of document.querySelectorAll('.history-filter button')) other.classList.toggle('active', other === button);
      chat.dataset.filter = button.dataset.filter;
      chat.scrollTop = chat.scrollHeight;
    });
  }
  dialog.addEventListener('click', event => { if (event.target === dialog) dialog.close(); });
  // Keep the newest chat bubble in view.
  const chat = el('turns');
  new MutationObserver(() => { chat.scrollTop = chat.scrollHeight; }).observe(chat, { childList: true });

  // Sync custom filled track for every range slider across the app (including dynamic studio sliders).
  function syncRange(input) {
    if (!input || input.tagName !== 'INPUT' || input.type !== 'range') return;
    const min = Number(input.min || 0), max = Number(input.max || 100), val = Number(input.value || 0);
    const pct = max > min ? Math.max(0, Math.min(100, ((val - min) / (max - min)) * 100)) : 0;
    input.style.setProperty('--fill', pct.toFixed(2) + '%');
  }
  const syncAllRanges = root => root?.querySelectorAll?.('input[type=range]').forEach(syncRange);
  document.addEventListener('input', event => syncRange(event.target));
  document.addEventListener('change', event => syncRange(event.target));
  syncAllRanges(document);
  new MutationObserver(records => {
    for (const record of records) for (const node of record.addedNodes) {
      if (node.nodeType === 1) { syncRange(node); syncAllRanges(node); }
    }
  }).observe(document.body, { childList: true, subtree: true });

  // Mutually exclusive drawers in the chat dock footer (autonomy / repertoire / audio opts / motion context).
  let openDockDrawer = null;
  function setDockDrawer(name) {
    openDockDrawer = name || null;
    for (const btn of document.querySelectorAll('[data-dock-drawer]')) {
      btn.setAttribute('aria-expanded', String(btn.dataset.dockDrawer === openDockDrawer));
    }
    const autonomy = el('agent_autonomy_strip');
    const rep = el('agent_repertoire');
    const opts = el('live_opts_fold');
    const motion = el('motion_context');
    if (autonomy) autonomy.hidden = openDockDrawer !== 'autonomy';
    if (rep) rep.hidden = openDockDrawer !== 'repertoire';
    if (opts) { opts.open = openDockDrawer === 'opts'; if (opts.open) syncAllRanges(opts); }
    if (motion) motion.open = openDockDrawer === 'motion';
    window.dispatchEvent(new CustomEvent('workbench:dock-drawer', { detail: openDockDrawer }));
  }
  window.workbenchDockDrawer = setDockDrawer;
  for (const btn of document.querySelectorAll('[data-dock-drawer]')) {
    btn.addEventListener('click', () => {
      const target = btn.dataset.dockDrawer;
      setDockDrawer(openDockDrawer === target ? null : target);
    });
  }
  window.addEventListener('workbench:audience', ({ detail }) => {
    if (detail !== 'researcher' && (openDockDrawer === 'opts' || openDockDrawer === 'motion')) setDockDrawer(null);
  });
})();
