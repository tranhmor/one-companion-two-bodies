"use strict";
// 动作控制: both bodies' voice and gestures on one page. Every button calls the same
// /api/workshop/console endpoint the agent calls. Motion control is either 'agent' (operator
// gesture buttons locked) or 'woz' (manual); switching never touches the dialogue or a live call.
// Permissions stay with the operator: the Mini switch is a page toggle, and each Go2 gesture
// asks for an on-site "allow once".
(() => {
  const el = id => document.getElementById(id);
  const cards = { reachy: document.querySelector('.body-card[data-body=reachy]'),
                  go2: document.querySelector('.body-card[data-body=go2]') };
  if (!cards.reachy || !cards.go2) return;  // the classic page has no console tab
  const PHRASES = 'workbench.consolePhrases';
  const name = body => body === 'go2' ? 'Go2' : 'Mini';
  let info = null, reading = false, busy = false, changingControl = false, permit = null, motionKey = '', contextKey = '';
  const manual = () => info?.motion?.control === 'woz';
  // Workshop mode (default): the Agent never chooses gestures; people decide when expressions happen.
  const agentAllowed = () => info?.motion?.agent_allowed !== false;
  const AL = () => window.ActionLibrary;
  const labelOf = (body, g) => AL()?.displayName ? AL().displayName(body, g) : (g?.neutral_label || g?.label || g?.id || '');

  async function post(path, data) {
    const response = await api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) });
    return response.json();
  }
  const bodyMode = body => info?.bodies?.[body]?.output_mode || (info?.output_mode === 'preview' ? 'preview' : 'hardware');
  const gesture = (body, id) => info?.bodies[body]?.gestures.find(g => g.id === id);

  function describe(payload, result) {
    const who = name(result.body), parts = [], mode = bodyMode(result.body);
    if (result.switched) parts.push('已切到 ' + who);
    const move = payload.motion ? labelOf(result.body, gesture(result.body, payload.motion)) || payload.motion : '';
    if (payload.say) parts.push(who + ' 说：“' + payload.say + '”' + (move ? '，开始出声时做「' + move + '」' : ''));
    else parts.push(who + (mode === 'preview' ? ' 模拟预演「' : ' 已提交「') + move + '」');
    if (mode === 'preview' && payload.motion) parts.push(who + ' 当前为电脑模拟，可在设备页将其设为机器人机身以执行实机动作');
    if (result.body === 'go2' && payload.motion && mode === 'hardware' && !info?.motion?.auto_permit) parts.push('执行后请在顶部确认条记录本次结果');
    return parts.join('；') + '。';
  }

  async function act(payload) {
    if (busy) return;
    busy = true; render();
    try {
      if (payload.say) {  // a new line replaces the current one; a gesture alone leaves the voice alone
        if (typeof stopPlayback === 'function') stopPlayback();
        if (typeof stopRecording === 'function') stopRecording(true);
      }
      const result = await post('console', payload);
      notice(describe(payload, result));
      if (payload.say) { el('console_say_text').value = ''; el('console_say_motion').value = ''; }  // each line picks its own gesture
      if (typeof refresh === 'function') await refresh();
    } catch (error) { notice(error.message, true); }
    finally { busy = false; await read(); }
  }

  // ---------- Go2: an explicit "allow once" before each gesture ----------
  function go2PermitState() {
    const state = window.workbenchState;
    if (changingControl || !manual() || !info.session || info.current_body !== 'go2' || bodyMode('go2') !== 'hardware' || info.motion?.auto_permit) return null;
    const stateGo2Mode = state?.body_modes?.go2 || state?.output_mode;
    return state?.body === 'go2' && stateGo2Mode === 'hardware' ? state : null;
  }
  function permitIsCurrent() {
    const state = go2PermitState();
    return state && state.session_id === permit.sessionId && state.body_epoch === permit.bodyEpoch;
  }
  function dismissPermit() {
    permit = null;
    el('console_go2_permit').hidden = true;
  }
  function clearStalePermit() {
    if (permit && !permitIsCurrent()) dismissPermit();
  }
  function askPermit(payload) {
    const state = go2PermitState();
    if (busy || !state) return;
    const g = gesture('go2', payload.motion);
    permit = { payload, sessionId: state.session_id, bodyEpoch: state.body_epoch };
    el('console_go2_permit_text').textContent = '确认 Go2 已站稳、周围已清空、遥控器在手边？允许「' + (g?.label || payload.motion) + '」执行一次'
      + (payload.say ? '，并让 Go2 说出这句。' : '。');
    el('console_go2_permit').hidden = false;
    el('console_go2_permit_go').focus();
  }
  el('console_go2_permit_cancel').onclick = dismissPermit;
  el('console_go2_permit_go').onclick = () => {
    clearStalePermit();
    if (!permit) return;
    const { payload } = permit;
    dismissPermit();
    return act({ ...payload, body: 'go2', allow_go2_once: true });
  };
  window.addEventListener('workbench:state', clearStalePermit);
  async function motionAction(data, message) {
    try { await post('motion', data); if (message) notice(message); }
    catch (error) { notice(error.message, true); }
    await read();
  }
  el('console_go2_observed').onclick = () => motionAction({ action: 'go2_confirm', observed: true }, '已记录：Go2 动作完整完成且已站稳。');
  el('console_go2_unobserved').onclick = () => motionAction({ action: 'go2_clear_unobserved', not_observed: true }, '已记录为未观察；Go2 动作许可已收回。');
  el('console_mini_arm').onchange = () => motionAction({ action: 'arm', enabled: el('console_mini_arm').checked });

  // ---------- gestures ----------
  const statusText = { ready: '', needs_permission: '', blocked: '暂不可用', unavailable: '未接入' };
  const fmtSec = seconds => seconds ? (Math.round(seconds * 10) / 10) + 's' : '';

  function openBodyLibrary(body) {
    if (!info || !AL()) return;
    const data = info.bodies[body];
    if (!data) return;
    AL().open({
      mode: 'manage',
      body,
      items: data.gestures,
      categories: data.categories || [],
      recommended: data.recommended || [],
      defaults: data.defaults || [],
      selected: data.gestures.filter(g => g.featured !== false).map(g => g.id),
      go2MoveAllowed: !!info.motion?.go2_move_allowed,
      onSaveFeatured: async presets => {
        await post('motion', { action: 'set_featured', body, presets });
        const keep = new Set(presets);
        for (const action of data.gestures) action.featured = keep.has(action.id);
        render();
        await read();
      },
      onMoveAllowed: body === 'go2' ? async enabled => {
        await post('motion', { action: 'go2_move_allowed', enabled });
        info.motion.go2_move_allowed = enabled;
        notice(enabled ? '已解锁 Go2 实机微步位移（请确认周围空旷无网线缠绕）。' : '已关闭 Go2 实机微步位移。');
        await read();
      } : null,
      onClose: () => { render(); },
    });
  }

  function tap(body, g) {
    if (busy || changingControl) return;
    if (!manual()) { notice(agentAllowed() ? '动作现在由 Agent 控制：先打开“WoZ 人工”再手动触发。' : '动作控制状态未就绪，请稍候再试。'); el('motion_control_woz')?.focus(); return; }
    if (g.status === 'ready') return act({ motion: g.id });
    if (g.status === 'needs_permission' && body === 'go2') return askPermit({ motion: g.id });
    if (g.status === 'needs_permission') { notice('先打开“允许本场 Mini 实机动作”，再点动作。'); el('console_mini_arm').focus(); return; }
    notice((g.reason || '这个动作现在不能执行'), true);
  }
  function renderGestures(body, data) {
    const grid = cards[body].querySelector('[data-role=gestures]');
    const visible = data.gestures.filter(g => g.featured !== false);
    const countEl = cards[body].querySelector('[data-role=featured-count]');
    if (countEl) countEl.textContent = `常用动作 · ${visible.length} / ${data.gestures.length}`;
    const manageBtn = cards[body].querySelector('[data-open-library]');
    if (manageBtn) manageBtn.textContent = `⚙ 管理动作库（${data.gestures.length}）`;
    const mode = bodyMode(body);
    const rawFlag = !!AL()?.wantsRawLabels?.();
    const key = JSON.stringify([visible, busy, mode, info.motion.auto_permit, info.motion.go2_move_allowed, info.session, manual(),
      data.call_permission, rawFlag]);
    if (grid.dataset.key === key) return;
    grid.dataset.key = key;
    function card(g) {
      const button = document.createElement('button');
      button.type = 'button'; button.className = 'gesture ' + g.status; button.dataset.gesture = g.id;
      const unavailable = g.status === 'unavailable';
      button.disabled = busy || unavailable;
      if (!manual()) button.className += ' locked';
      if (g.risk === 'high_risk') button.className += ' high-risk';
      const title = labelOf(body, g);
      const iconWrap = document.createElement('div');
      iconWrap.className = 'gesture-icon-wrap';
      iconWrap.innerHTML = AL()?.iconHtml ? AL().iconHtml(g.icon, body) : `<span class="emoji">${g.emoji}</span>`;
      const label = document.createElement('strong'); label.textContent = title;
      const small = document.createElement('small');
      const statusLabel = (unavailable || info.session)
        ? (g.status === 'needs_permission'
            ? (!manual() ? (data.call_permission ? '通话已允许' : '需通话许可') : body === 'go2' ? '单次许可' : '需许可')
            : statusText[g.status])
        : '';
      const subText = statusLabel || fmtSec(g.seconds) || g.parts || '';
      small.textContent = g.risk === 'high_risk' ? `⚠ ${subText || g.risk_label || '高风险'}` : subText;
      const how = g.status === 'ready' ? (mode === 'preview' ? '电脑模拟，不发实机动作' : '点一下就做')
        : g.status === 'needs_permission' && body === 'go2' ? '点一下后现场允许一次' : '';
      button.title = [g.detail || g.meaning, g.sdk, g.agent_block_reason, !info.session && !unavailable ? '先建立场次' : g.reason || how].filter(Boolean).join(' · ');
      button.append(iconWrap, label, small);
      button.onclick = () => tap(body, g);
      return button;
    }
    if (!visible.length) {
      const empty = document.createElement('p');
      empty.className = 'hint gesture-empty';
      empty.textContent = '尚未选择常用动作，点右上角「⚙ 管理动作库」勾选。';
      grid.replaceChildren(empty);
    } else {
      grid.replaceChildren(...visible.map(card));
    }
  }

  // ---------- say box ----------
  function renderSay() {
    const body = info.current_body, data = body && info.bodies[body];
    el('console_say_target').textContent = body ? '让 ' + name(body) + ' 说' : '先建立场次';
    el('console_say_send').disabled = busy || !info.session || !body;
    const select = el('console_say_motion');
    const options = data && manual() ? data.gestures.filter(g => g.status !== 'unavailable' && g.featured !== false) : [];
    select.disabled = !manual();
    select.title = manual() ? '' : 'Agent 控制动作时，人工说话不带动作';
    const key = body + JSON.stringify(options.map(g => [g.id, labelOf(body, g), g.status]));
    if (key !== motionKey) {
      motionKey = key;
      const keep = select.value;
      select.replaceChildren(new Option('不带动作', ''), ...options.map(g => {
        const suffix = g.status === 'needs_permission' ? (body === 'go2' ? ' · 单次许可' : ' · 需许可') : g.status === 'blocked' ? ' · 暂不可用' : '';
        return new Option(labelOf(body, g) + suffix, g.id);
      }));
      select.value = options.some(g => g.id === keep) ? keep : '';
    }
  }
  el('console_say_form').addEventListener('submit', event => {
    event.preventDefault();
    const text = el('console_say_text').value.trim();
    if (!text) { notice('先写下要说的话。', true); return; }
    const motion = el('console_say_motion').value;
    const payload = motion ? { say: text, motion } : { say: text };
    const g = motion && gesture(info?.current_body, motion);
    if (g && g.status === 'needs_permission' && info.current_body === 'go2') return askPermit(payload);
    if (g && g.status !== 'ready' && g.status !== 'needs_permission') { notice(g.reason || '这个动作现在不能执行', true); return; }
    act(payload);
  });
  el('console_say_text').addEventListener('keydown', event => {
    if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) { event.preventDefault(); el('console_say_form').requestSubmit(); }
  });

  // ---------- who controls gestures: Agent or WoZ (manual) ----------
  async function setControl(mode) {
    if (!info || changingControl || info.motion.control === mode) return;
    dismissPermit();
    changingControl = true;
    try {
      const motion = await post('motion', { action: 'control', mode });
      info.motion.control = motion.control;
      render();
      notice(mode === 'woz' ? '已切到 WoZ 人工控制动作；对话和实时通话不受影响。' : '动作交回 Agent；人工动作按钮已锁定。');
    } catch (error) { notice(error.message, true); }
    await read();
    changingControl = false;
  }
  for (const button of document.querySelectorAll('[data-control]')) button.onclick = () => setControl(button.dataset.control);
  function renderControl() {
    const mode = info.motion.control || 'agent';
    document.body.dataset.motionControl = mode;
    const frozen = !agentAllowed();
    el('motion_control_switch').hidden = frozen;
    for (const button of document.querySelectorAll('[data-role=call-permit]')) button.hidden = frozen;
    for (const button of document.querySelectorAll('[data-control]')) button.setAttribute('aria-pressed', String(button.dataset.control === mode));
    const note = el('motion_control_note');
    if (note) note.textContent = frozen
      ? '工作坊模式：动作由现场人工触发，Agent 不自主选择动作（启动时加 --agent-motion 可恢复）。'
      : mode === 'woz'
      ? '🎭 WoZ 人工控制：点动作卡直接触发，Agent 的动作调用会被拒绝。对话与实时通话照常。'
      : 'Agent 根据实时对话选择动作。请为需要参与的身体开启通话动作。';
    const badge = el('stage_motion_woz');
    if (badge) badge.hidden = mode !== 'woz' || frozen;
  }

  // ---------- quick phrases (this browser only) ----------
  function phrases() { try { const list = JSON.parse(localStorage.getItem(PHRASES) || '[]'); return Array.isArray(list) ? list.filter(p => typeof p === 'string') : []; } catch { return []; } }
  function savePhrases(list) { try { localStorage.setItem(PHRASES, JSON.stringify(list.slice(0, 12))); } catch {} renderPhrases(); }
  function renderPhrases() {
    const list = phrases();
    el('console_phrases').replaceChildren(...list.map((text, index) => {
      const chip = document.createElement('span'); chip.className = 'phrase';
      const use = document.createElement('button'); use.type = 'button'; use.textContent = text; use.title = '填入上面的输入框';
      use.onclick = () => { el('console_say_text').value = text; el('console_say_text').focus(); };
      const remove = document.createElement('button'); remove.type = 'button'; remove.className = 'remove'; remove.textContent = '✕'; remove.title = '删除这条快捷句';
      remove.setAttribute('aria-label', '删除快捷句：' + text);
      remove.onclick = () => savePhrases(list.filter((_, i) => i !== index));
      chip.append(use, remove); return chip;
    }));
  }
  el('console_save_phrase').onclick = () => {
    const text = el('console_say_text').value.trim();
    if (!text) { notice('先写下要存的话。', true); return; }
    savePhrases([text, ...phrases().filter(p => p !== text)]);
    notice('已存为快捷句（只保存在这台电脑的浏览器里）。');
  };

  // ---------- body cards ----------
  function renderCard(body) {
    const data = info.bodies[body], card = cards[body];
    const permitButton = card.querySelector('[data-role=call-permit]');
    permitButton.setAttribute('aria-pressed', String(data.call_permission));
    permitButton.disabled = manual() || !info.session;
    permitButton.textContent = data.call_permission ? '通话动作已允许' : '允许通话动作';
    card.classList.toggle('current', data.current);
    card.querySelector('[data-role=where]').textContent = data.current ? '当前身体' : data.ready ? '可以切换过来' : '未就绪';
    const switchButton = card.querySelector('[data-role=switch]');
    switchButton.hidden = data.current;
    switchButton.disabled = busy || !data.ready || !info.session || ['switching', 'stopping', 'idle', 'ended'].includes(info.state);
    const voice = card.querySelector('[data-role=voice]'), link = card.querySelector('[data-role=link]');
    voice.textContent = '🔊 ' + data.voice.label; voice.className = data.voice.ready ? 'ok' : 'bad';
    link.textContent = '🎭 ' + data.motion_link.label; link.className = data.motion_link.ready ? 'ok' : 'bad';
    renderGestures(body, data);
  }
  for (const body of ['reachy', 'go2']) {
    const card = cards[body];
    card.querySelector('[data-role=call-permit]').onclick = () => motionAction({
      action: 'call_permission', body, enabled: !info.bodies[body].call_permission
    });
    const openBtn = card.querySelector('[data-open-library]');
    if (openBtn) openBtn.onclick = () => openBodyLibrary(body);
    cards[body].querySelector('[data-role=switch]').onclick = () => el(body)?.click();  // same as the body chips
  }
  window.addEventListener('workbench:action-labels', () => { if (info) render(); });

  // Read-only strip in the chat dock: what the current body can do and what last moved.
  // The realtime call reads the same catalog; running actions stays in 动作控制.
  const actorText = { operator: '人工', agent: 'Agent', dialogue: '随回复' };
  function gestureLabel(snapshot, body, id) {
    const g = snapshot?.bodies?.[body]?.gestures.find(x => x.id === id);
    return g ? labelOf(body, g) : id;
  }
  function renderLastAction(snapshot) {
    const last = snapshot?.last_action, node = el('motion_context_last');
    if (!node) return;
    const action = last && [last.body && name(last.body), gestureLabel(snapshot, last.body, last.preset),
                            actorText[last.actor] || last.actor].filter(Boolean).join(' · ');
    const text = action ? '最近动作 ' + action : snapshot ? '还没有触发动作' : '动作记录暂不可用';
    if (node.textContent !== text) node.textContent = node.title = text;
    node.classList.toggle('fresh', !!last);
    const tabMeta = el('motion_context_tab_meta');
    if (tabMeta) {
      const studioAgent = el('agent_mode_bar')?.dataset?.agentActive === 'true';
      const short = last ? gestureLabel(snapshot, last.body, last.preset) : (studioAgent ? 'Agent' : '未触发');
      tabMeta.textContent = short || '未触发';
      tabMeta.title = text;
    }
  }
  function renderMotionContext(snapshot) {
    el('motion_context_agent').textContent = snapshot?.motion?.agent_allowed === false
      ? '工作坊模式：动作由现场人工触发，Agent 不自主选择动作。'
      : snapshot?.agent_note || '开启身体的通话动作后，Agent 会结合对话选择动作。';
    renderLastAction(snapshot);
    const control = el('motion_context_control');
    if (control) {
      const woz = snapshot?.motion?.control === 'woz';
      control.textContent = snapshot ? (snapshot.motion.agent_allowed === false ? '人工' : woz ? 'WoZ 人工' : 'Agent') : '';
      control.className = 'mc-chip' + (woz ? ' woz' : '');
    }
    const body = snapshot?.current_body;
    const data = snapshot?.bodies[body];
    const list = el('motion_context_actions');
    const gestures = data?.gestures.filter(g => g.status !== 'unavailable' && g.featured !== false) || [];
    const mode = data?.output_mode || snapshot?.output_mode;
    const key = JSON.stringify([body, data?.motion_link, data?.permission, gestures, mode, snapshot?.motion.auto_permit, snapshot?.motion.busy]);
    if (contextKey === key) return;
    contextKey = key;

    el('motion_context_title').textContent = '动作上下文' + (data ? ' · ' + (body === 'reachy' ? 'Reachy Mini' : 'Go2') : '');
    el('motion_context_status').hidden = !data;
    const empty = el('motion_context_empty');
    empty.hidden = gestures.length > 0;
    empty.textContent = !snapshot ? '暂时无法读取动作状态。'
      : !data ? '当前没有活动身体。'
      : '当前身体暂无启用的动作。';
    list.hidden = !gestures.length;
    if (data) {
      const link = el('motion_context_link');
      link.textContent = data.motion_link.label;
      link.className = data.motion_link.ready ? 'ok' : 'bad';
      const permitStatus = el('motion_context_permission');
      const { armed, armed_preset, awaiting_observation } = data.permission;
      if (data.call_permission && snapshot.motion.control === 'agent') {
        permitStatus.textContent = '本次通话已授权';
      } else if (mode === 'preview') {
        permitStatus.textContent = '电脑模拟 · 无需许可';
      } else if (awaiting_observation) {
        permitStatus.textContent = snapshot.motion.busy ? 'Go2 动作处理中' : '上一个 Go2 动作结果未确认';
      } else if (snapshot.motion.auto_permit) {
        permitStatus.textContent = body === 'go2' ? '自动授权中（保留遥测站稳检查）' : '自动授权中（免逐次确认）';
      } else if (body === 'reachy') {
        permitStatus.textContent = armed ? '本场已允许 Mini 实机动作' : '本场尚未允许 Mini 实机动作';
      } else {
        const permitted = data.gestures.find(g => g.id === armed_preset);
        permitStatus.textContent = permitted ? '已单次授权「' + permitted.label + '」' : 'Go2 每个动作须现场单次授权';
      }
      permitStatus.className = '';
    }
    const labels = { ready: mode === 'preview' ? '可模拟' : '可执行',
                     needs_permission: '需现场许可', blocked: '当前不可用' };
    list.replaceChildren(...gestures.map(g => {
      const item = document.createElement('li');
      item.className = g.status;
      const label = document.createElement('strong');
      label.textContent = labelOf(body, g);
      const status = document.createElement('small');
      status.textContent = [labels[g.status], g.reason].filter(Boolean).join(' · ');
      item.title = status.textContent;
      item.append(label, status);
      return item;
    }));
  }

  function render() {
    if (!info) return;
    clearStalePermit();
    const modeLabel = info.output_mode === 'mixed' ? '混合模式' : info.output_mode === 'hardware' ? '机器人机身' : '电脑排练';
    el('console_summary').textContent = modeLabel + ' · 当前 '
      + (info.current_body ? name(info.current_body) : '无')
      + (info.motion.auto_permit ? ' · 自动授权' : '')
      + (info.live_call.active ? ' · 实时通话中' : '');
    renderControl();
    renderCard('reachy'); renderCard('go2'); renderSay();
    renderMotionContext(info);
    el('console_mini_arm').checked = !!(info.motion.auto_permit || info.bodies.reachy.permission.armed);
    el('console_mini_arm').disabled = !!info.motion.auto_permit;
    const armLabel = el('console_mini_arm').closest('label');
    armLabel.hidden = !manual();
    const armText = armLabel.querySelector('span');
    if (armText) armText.textContent = info.motion.auto_permit ? '已开启顶部自动授权（Mini 免逐次确认）' : '允许本场 Mini 实机动作';
    const waiting = !!info.bodies.go2.permission.awaiting_observation && !info.motion.busy;
    el('console_go2_observe').hidden = !waiting;
    if (waiting) {
      const last = gesture('go2', info.bodies.go2.permission.last_preset);
      el('console_go2_observe_text').textContent = '请检查 Go2 本次「' + (last?.label || '动作') + '」的执行结果。确认前暂停发送动作。';
    }
    const dot = el('dot_console');
    if (dot) {
      dot.className = 'tab-dot' + (waiting || info.motion.status === 'fault' ? ' bad' : info.motion.busy ? ' busy' : manual() ? ' woz' : '');
      window.workbenchSyncNavDot?.();
    }
  }

  async function read() {
    if (reading) return;
    reading = true;
    try { info = await (await api('console')).json(); render(); }
    catch { dismissPermit(); renderMotionContext(null); }
    finally { reading = false; }
  }
  renderPhrases();
  read();
  setInterval(read, 800);
})();
