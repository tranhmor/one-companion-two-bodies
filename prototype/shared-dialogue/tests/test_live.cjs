'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const script = name => fs.readFileSync(path.resolve(__dirname, '../static', name), 'utf8');
const settle = () => new Promise(resolve => setImmediate(resolve));

function browser({ getMedia, loadWorklet = async () => {}, realtimeUrl = 'wss://example.test', savedOptions = {} } = {}) {
  const elements = new Map();
  const windowEvents = new Map();
  const sockets = [];
  const notices = [];
  const timers = new Set();
  const resources = { stopped: 0, closed: 0, permissionRequests: 0 };
  const stream = { getTracks: () => [{ stop() { resources.stopped++; } }] };
  function el(id) {
    if (!elements.has(id)) {
      elements.set(id, {
        dataset: {}, classList: { toggle() {} },
        addEventListener(event, callback) { this[event] = callback; }
      });
    }
    return elements.get(id);
  }
  const modes = ['live', 'ptt'].map(mode => el('mode_' + mode));
  for (const button of modes) button.dataset.voiceMode = modes[0] === button ? 'live' : 'ptt';
  const window = {
    workbenchState: { state: 'ready', providers: { qwen_configured: true, realtime_url: realtimeUrl } },
    MotionUI: { payload: () => ({ motion_preset: 'simple_nod' }) },
    addEventListener(event, callback) { windowEvents.set(event, callback); }
  };
  class WebSocket {
    constructor() {
      this.readyState = 1;
      this.sent = [];
      sockets.push(this);
    }
    send(data) { this.sent.push(JSON.parse(data)); }
    close() { this.readyState = 3; }
    receive(message) { this.onmessage({ data: JSON.stringify(message) }); }
    disconnect(code = 1006) {
      this.close();
      this.onclose({ code });
    }
  }
  class AudioContext {
    constructor() { this.audioWorklet = { addModule: loadWorklet }; }
    createMediaStreamSource() { return { connect() {} }; }
    createAnalyser() { return {}; }
    createGain() { return { gain: {}, connect() {} }; }
    async close() { resources.closed++; }
  }
  class AudioWorkletNode {
    constructor() { this.port = {}; }
    connect() {}
  }
  vm.runInNewContext(script('live.js'), {
    window, WebSocket, AudioContext, AudioWorkletNode, token: 'local-test-token',
    document: { getElementById: el, querySelectorAll: () => modes },
    navigator: { mediaDevices: { async getUserMedia() {
      resources.permissionRequests++;
      return getMedia ? getMedia(stream) : stream;
    } } },
    location: { protocol: 'http:', host: '127.0.0.1' },
    localStorage: {
      getItem: key => key === 'workbench.liveOptions' ? JSON.stringify(savedOptions) : null,
      setItem() {}
    },
    performance: { now: () => 1000 },
    setInterval() {},
    setTimeout(callback) { timers.add(callback); return callback; },
    clearTimeout(timer) { timers.delete(timer); },
    notice(message) { notices.push(message); }
  });
  return { el, sockets, notices, resources, window, windowEvents, timers };
}

async function openCall(page) {
  page.el('live_call').click();
  await settle();
  const socket = page.sockets.at(-1);
  assert.ok(socket);
  socket.onopen();
  return socket;
}

function acknowledge(socket) {
  socket.receive({ type: 'status', active: false, phase: 'off' });
}

function activate(socket) {
  acknowledge(socket);
  socket.receive({ type: 'status', active: true, phase: 'listening' });
}

test('opening or switching to the realtime panel does not reserve a socket', () => {
  const page = browser();
  page.el('mode_ptt').click();
  page.el('mode_live').click();
  assert.equal(page.sockets.length, 0);
});

test('requires a realtime endpoint before opening the call', () => {
  const page = browser({ realtimeUrl: '' });
  assert.equal(page.el('live_call').disabled, true);
  assert.match(page.el('live_status').textContent, /实时通话地址/);
});

test('sends hello first and waits for the server status before starting', async () => {
  const page = browser();
  const socket = await openCall(page);
  assert.deepEqual(socket.sent, [{ type: 'hello', token: 'local-test-token' }]);
  acknowledge(socket);
  assert.deepEqual(socket.sent.map(event => event.type), ['hello', 'start']);
  assert.equal(page.resources.stopped, 0);
  socket.receive({ type: 'status', active: true, phase: 'listening' });
  assert.equal(page.window.workbenchLive.active, true);
  assert.equal(page.timers.size, 0);
});

test('realtime starts with motion context and sends no motion preset', async () => {
  const page = browser({ savedOptions: { barge: true, silence_ms: 800, motion_preset: 'stretch' } });
  const socket = await openCall(page);
  activate(socket);
  assert.deepEqual(socket.sent.at(-1), {
    type: 'start', barge: true, silence_ms: 800,
    vad_type: 'semantic_vad', vad_threshold: 0.7, noise_gate: 20,
    motion_context_only: true
  });

  page.el('live_silence').value = '1000';
  page.el('live_silence').change();
  assert.deepEqual(socket.sent.at(-1), {
    type: 'options', barge: true, silence_ms: 1000,
    vad_type: 'semantic_vad', vad_threshold: 0.7, noise_gate: 20
  });

  page.el('live_vad_type').value = 'server_vad';
  page.el('live_vad_type').change();
  page.el('live_threshold').value = '0.85';
  page.el('live_threshold').change();
  page.el('live_noise_gate').value = '35';
  page.el('live_noise_gate').change();
  assert.deepEqual(socket.sent.at(-1), {
    type: 'options', barge: true, silence_ms: 1000,
    vad_type: 'server_vad', vad_threshold: 0.85, noise_gate: 35
  });

  const count = socket.sent.length;
  page.el('dialogue_preset').change?.();
  page.el('dialogue_link').change?.();
  assert.equal(socket.sent.length, count);
});

test('the Mac realtime mode does not forward stored push-to-talk presets', () => {
  const elements = new Map();
  const el = id => {
    if (!elements.has(id)) elements.set(id, { dataset: {} });
    return elements.get(id);
  };
  const panel = el('panel_chat');
  const state = { body: 'reachy' };
  const window = {};
  let classic = false;
  vm.runInNewContext(script('motion.js'), {
    window, state,
    document: { getElementById: id => classic && id === 'panel_chat' ? null : el(id) },
    api: () => new Promise(() => {}),
    setInterval() {}
  });
  panel.dataset.voice = 'ptt';
  el('dialogue_link').checked = true;
  el('dialogue_preset').value = 'simple_nod';
  el('dialogue_preset').onchange();
  state.body = 'go2';
  el('dialogue_preset').value = 'stretch';
  el('dialogue_preset').onchange();

  assert.equal(window.MotionUI.payload().motion_preset, 'stretch');
  panel.dataset.voice = 'live';
  assert.equal(Object.keys(window.MotionUI.payload()).length, 0);
  assert.equal(Object.keys(window.MotionUI.payload('reachy')).length, 0);
  panel.dataset.voice = 'ptt';
  assert.equal(window.MotionUI.payload('reachy').motion_preset, 'simple_nod');

  classic = true;
  assert.equal(window.MotionUI.payload('reachy').motion_preset, 'simple_nod');
});

function consolePage() {
  const elements = new Map();
  const events = new Map();
  const posts = [];
  function element(tag) {
    return {
      tag, dataset: {}, attributes: {}, children: [], value: '', hidden: true, classList: { toggle() {} },
      append(...children) { this.children.push(...children); },
      replaceChildren(...children) { this.children = children; },
      addEventListener() {},
      setAttribute(name, value) { this.attributes[name] = value; },
      closest() { return this; },
      focus() {},
      querySelector
    };
  }
  function querySelector(id) {
    if (!elements.has(id)) elements.set(id, element());
    return elements.get(id);
  }
  const reachy = {
    voice: { ready: true, label: '机身扬声器' },
    motion_link: { ready: true, label: 'Reachy 本机服务已就绪' },
    permission: { armed: false },
    categories: ['点头与前后探缩', '低幅缓动与天线'],
    recommended: ['simple_nod'],
    defaults: ['simple_nod'],
    gestures: [
      { id: 'simple_nod', emoji: '🤖', icon: 'nod', label: '点头', neutral_label: '点头', category: '点头与前后探缩', featured: true, seconds: 1.82, status: 'needs_permission' },
      { id: 'attentive1', emoji: '🤖', icon: 'antenna', label: '专注倾听', neutral_label: '缓慢抬头与天线微动', category: '低幅缓动与天线', featured: false, seconds: 2.3, status: 'needs_permission' }
    ]
  };
  const go2 = {
    voice: { ready: true, label: '本机音箱' },
    motion_link: { ready: false, label: 'Go2 未连接' },
    permission: {},
    categories: ['内置全身与前脚', '受控微步与转向'],
    recommended: ['stretch', 'handshake'],
    defaults: ['stretch', 'handshake'],
    gestures: [
      { id: 'stretch', emoji: '🙆', icon: 'stance', label: '伸展身体', neutral_label: '伸展身体', category: '内置全身与前脚', featured: true, sdk: 'Stretch', status: 'blocked', reason: '动作链路未就绪' },
      { id: 'handshake', emoji: '👋', icon: 'paw', label: '抬前脚摆动', neutral_label: '抬前脚摆动', category: '内置全身与前脚', featured: true, sdk: 'Hello', status: 'needs_permission' },
      { id: 'sway', emoji: '〰️', icon: 'tilt', label: '左右摆身', neutral_label: '左右摆身', category: '内置全身与前脚', featured: true, sdk: null, status: 'unavailable' }
    ]
  };
  const snapshot = {
    bodies: { reachy, go2 }, current_body: 'reachy', session: true, state: 'ready',
    output_mode: 'hardware', live_call: { active: true }, motion: { busy: false, go2_move_allowed: false }
  };
  const state = { session_id: 'test-session', body: 'reachy', body_epoch: 1, output_mode: 'hardware' };
  const controls = ['agent', 'woz'].map(control => Object.assign(querySelector('control_' + control), { dataset: { control } }));
  const miniGrid = querySelector('mini-grid');
  const openButtons = { reachy: element('button'), go2: element('button') };
  const openedLibraries = [];
  for (const body of ['reachy', 'go2']) {
    const card = querySelector('.body-card[data-body=' + body + ']');
    card.querySelectorAll = () => [];
    card.querySelector = selector => {
      if (selector === '[data-open-library]') return openButtons[body];
      if (body === 'reachy' && selector === '[data-role=gestures]') return miniGrid;
      return querySelector(selector);
    };
  }
  let poll;
  let connected = true;
  const actionLibraryStub = {
    iconHtml: () => '<svg></svg>',
    displayName: (_body, item) => item.neutral_label || item.label || item.id,
    wantsRawLabels: () => false,
    open: opts => { openedLibraries.push(opts); },
  };
  vm.runInNewContext(script('console.js'), {
    window: { workbenchState: state, ActionLibrary: actionLibraryStub, addEventListener: (event, callback) => events.set(event, callback) },
    document: { getElementById: querySelector, querySelector, createElement: element, querySelectorAll: () => controls, body: { dataset: {} } },
    api: async (path, options) => {
      if (options?.method === 'POST') {
        const payload = JSON.parse(options.body);
        posts.push({ path, payload });
        if (path === 'motion' && payload.action === 'control') snapshot.motion.control = payload.mode;
        return { json: async () => ({ control: snapshot.motion.control, body: snapshot.current_body }) };
      }
      assert.equal(path, 'console');
      if (!connected) throw Error('disconnected');
      return { json: async () => snapshot };
    },
    notice() {},
    Option: class {},
    setInterval: callback => { poll = callback; }
  });
  return {
    querySelector, snapshot, state, go2, posts, poll, miniGrid, openButtons, openedLibraries,
    stateChanged: () => events.get('workbench:state')?.(),
    disconnect: () => { connected = false; }
  };
}

test('Action Library drawer manages featured sets for both Mini and Go2 and toggles Go2 micro-steps', async () => {
  const { posts, miniGrid, openButtons, openedLibraries } = consolePage();
  await settle();
  assert.deepEqual(Array.from(miniGrid.children, card => card.dataset.gesture), ['simple_nod']);

  openButtons.reachy.onclick();
  assert.equal(openedLibraries.length, 1);
  assert.equal(openedLibraries[0].mode, 'manage');
  assert.equal(openedLibraries[0].body, 'reachy');
  await openedLibraries[0].onSaveFeatured(['simple_nod', 'attentive1']);
  assert.deepEqual(posts.shift(), {
    path: 'motion',
    payload: { action: 'set_featured', body: 'reachy', presets: ['simple_nod', 'attentive1'] }
  });
  assert.deepEqual(Array.from(miniGrid.children, card => card.dataset.gesture), ['simple_nod', 'attentive1']);

  openButtons.go2.onclick();
  assert.equal(openedLibraries.length, 2);
  assert.equal(openedLibraries[1].body, 'go2');
  await openedLibraries[1].onMoveAllowed(true);
  assert.deepEqual(posts.shift(), {
    path: 'motion',
    payload: { action: 'go2_move_allowed', enabled: true }
  });
});

test('ActionLibrary exposes neutral labels in participant view, SVG icons, and span-driven pose synthesis', () => {
  const store = new Map();
  const body = { dataset: { audience: 'participant' } };
  const window = { dispatchEvent() {} };
  vm.runInNewContext(script('action-library.js'), {
    window,
    CustomEvent: class { constructor(type) { this.type = type; } },
    document: { getElementById: () => null, body },
    localStorage: { getItem: k => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) }
  });
  const AL = window.ActionLibrary;
  assert.ok(AL);
  assert.match(AL.iconHtml('nod', 'reachy'), /<svg /);
  const item = { id: 'furious1', label: '生气', neutral_label: '快速低头顿挫', spans: { p: 18, y: 12, r: 5, al: 30, ar: 25, by: 6 } };
  AL.setRawLabels(true);
  // Participant view always enforces neutral labels
  assert.equal(AL.displayName('reachy', item), '快速低头顿挫');
  // Researcher view respects raw label toggle (shows raw label alongside neutral description)
  body.dataset.audience = 'researcher';
  assert.equal(AL.displayName('reachy', item), '生气 · 快速低头顿挫');
  // Span synthesizer produces non-zero motion for any of the 104 Mini moves
  const pose = AL.presetPose('reachy', item, 0.45, 3.0);
  assert.ok(Math.abs(pose.pitch) + Math.abs(pose.yaw) + Math.abs(pose.left) > 1);
  // Go2 keyframe evaluator works for new Euler presets
  const go2Pose = AL.presetPose('go2', {
    id: 'dip_hold',
    seconds: 3.1,
    keyframes: [{ pitch: -9, seconds: 0.7 }, { pitch: -9, seconds: 0.9 }]
  }, 0.6, 3.1);
  assert.ok(go2Pose.pitch < -4);
});

test('the action context presents mapped Go2 actions and follows the current permission', async () => {
  const { querySelector, snapshot, go2, poll, disconnect } = consolePage();
  await settle();
  assert.equal(querySelector('motion_context_title').textContent, '动作上下文 · Reachy Mini');
  const list = querySelector('motion_context_actions');
  assert.equal(list.children[0].tag, 'li');
  assert.match(list.children[0].children[1].textContent, /需现场许可/);

  snapshot.current_body = 'go2';
  await poll();
  assert.equal(querySelector('motion_context_title').textContent, '动作上下文 · Go2');
  assert.equal(querySelector('motion_context_link').textContent, 'Go2 未连接');
  assert.equal(list.children.length, 2);
  assert.match(list.children[0].children[0].textContent, /伸展身体/);
  assert.match(list.children[0].children[1].textContent, /动作链路未就绪/);
  assert.match(list.children[1].children[0].textContent, /抬前脚摆动/);
  assert.match(list.children[1].children[1].textContent, /需现场许可/);

  go2.permission.armed_preset = 'stretch';
  go2.gestures[0].status = 'ready';
  go2.gestures[0].reason = null;
  await poll();
  assert.match(querySelector('motion_context_permission').textContent, /已单次授权/);
  assert.equal(list.children[0].children[1].textContent, '可执行');

  assert.equal(querySelector('motion_context_control').textContent, 'Agent');
  assert.equal(querySelector('motion_context_last').textContent, '还没有触发动作');
  snapshot.motion.control = 'woz';
  snapshot.last_action = { preset: 'simple_nod', body: 'reachy', actor: 'operator', utc: 't1' };
  await poll();
  assert.equal(querySelector('motion_context_control').textContent, 'WoZ 人工');
  assert.match(querySelector('motion_context_last').textContent, /最近动作 Mini · .*点头 · 人工/);

  disconnect();
  await poll();
  assert.equal(list.hidden, true);
  assert.match(querySelector('motion_context_empty').textContent, /无法读取/);
});

test('Go2 observation controls appear only after a request stops with an unresolved outcome', async () => {
  const { querySelector, snapshot, go2, poll } = consolePage();
  await settle();
  snapshot.current_body = 'go2';
  snapshot.motion.busy = true;
  go2.permission.awaiting_observation = true;
  go2.permission.last_preset = 'stretch';
  await poll();
  assert.equal(querySelector('console_go2_observe').hidden, true);
  assert.equal(querySelector('motion_context_permission').textContent, 'Go2 动作处理中');

  snapshot.motion.busy = false;
  snapshot.motion.status = 'fault';
  await poll();
  assert.equal(querySelector('console_go2_observe').hidden, false);
  assert.match(querySelector('motion_context_permission').textContent, /动作结果未确认/);
});

test('Go2 confirmations expire on control and session changes and submit once in the current session', async () => {
  const { querySelector, snapshot, state, go2, posts, poll, stateChanged } = consolePage();
  await settle();
  snapshot.motion.control = 'woz';
  snapshot.current_body = state.body = 'go2';
  go2.gestures[0].status = 'needs_permission';
  await poll();

  const prompt = querySelector('console_go2_permit');
  const confirm = querySelector('console_go2_permit_go');
  const ask = () => querySelector('[data-role=gestures]').children[0].onclick();
  ask();
  assert.equal(prompt.hidden, false);

  const switchToAgent = querySelector('control_agent').onclick();
  assert.equal(prompt.hidden, true);
  await switchToAgent;
  await confirm.onclick();
  assert.deepEqual(posts.splice(0), [{ path: 'motion', payload: { action: 'control', mode: 'agent' } }]);

  snapshot.motion.control = 'woz';
  await poll();
  ask();
  state.session_id = 'next-session';
  stateChanged();
  assert.equal(prompt.hidden, true);
  await confirm.onclick();
  assert.deepEqual(posts, []);

  ask();
  state.body = 'reachy';
  stateChanged();
  assert.equal(prompt.hidden, true);
  await confirm.onclick();
  assert.deepEqual(posts, []);

  state.body = 'go2';
  ask();
  await confirm.onclick();
  assert.deepEqual(posts, [{ path: 'console', payload: { motion: 'stretch', body: 'go2', allow_go2_once: true } }]);
});

test('permission denial does not claim the server connection', async () => {
  const page = browser({ getMedia() {
    const error = new Error('permission denied');
    error.name = 'NotAllowedError';
    throw error;
  } });
  await page.el('live_call').click();
  assert.equal(page.sockets.length, 0);
  assert.match(page.notices.at(-1), /没有麦克风权限/);
});

test('worklet failure releases the granted microphone and audio context', async () => {
  const page = browser({ loadWorklet: async () => { throw new Error('worklet failed'); } });
  await page.el('live_call').click();
  assert.equal(page.resources.stopped, 1);
  assert.equal(page.resources.closed, 1);
  assert.equal(page.sockets.length, 0);
  assert.match(page.notices.at(-1), /worklet failed/);
});

test('switching to push-to-talk cancels a pending microphone permission request', async () => {
  let grant;
  const page = browser({ getMedia: stream => new Promise(resolve => { grant = () => resolve(stream); }) });
  const attempt = page.el('live_call').click();
  await settle();
  page.el('mode_ptt').click();
  grant();
  await attempt;
  assert.equal(page.resources.stopped, 1);
  assert.equal(page.resources.closed, 0);
  assert.equal(page.sockets.length, 0);
});

test('server rejection releases the microphone and the socket before a call is active', async () => {
  const page = browser();
  const socket = await openCall(page);
  acknowledge(socket);
  socket.receive({ type: 'error', message: '模型配置失效' });
  assert.equal(page.resources.stopped, 1);
  assert.equal(page.resources.closed, 1);
  assert.equal(socket.readyState, 3);
  assert.match(page.el('live_status').textContent, /模型配置失效/);
});

test('an error during an active call leaves the connection open', async () => {
  const page = browser();
  const socket = await openCall(page);
  activate(socket);
  socket.receive({ type: 'error', message: '联动动作未执行' });
  assert.equal(page.window.workbenchLive.active, true);
  assert.equal(page.resources.stopped, 0);
  assert.equal(socket.readyState, 1);
});

test('hanging up releases microphone and socket immediately', async () => {
  const page = browser();
  const socket = await openCall(page);
  activate(socket);
  await page.el('live_call').click();
  assert.equal(socket.sent.at(-1).type, 'stop');
  assert.equal(page.resources.stopped, 1);
  assert.equal(page.resources.closed, 1);
  assert.equal(socket.readyState, 3);
  assert.equal(page.window.workbenchLive.active, false);
});

test('socket loss releases the microphone without scheduling another connection', async () => {
  const page = browser();
  const socket = await openCall(page);
  activate(socket);
  socket.disconnect();
  assert.equal(page.resources.stopped, 1);
  assert.equal(page.resources.closed, 1);
  assert.equal(page.window.workbenchLive.active, false);
  assert.equal(page.timers.size, 0);
});

test('server ending and page navigation each release their own socket', async () => {
  const page = browser();
  const first = await openCall(page);
  activate(first);
  first.receive({ type: 'ended', active: false, message: '会话已断开' });
  assert.equal(first.readyState, 3);
  assert.equal(page.resources.stopped, 1);
  assert.match(page.el('live_status').textContent, /会话已断开/);

  const second = await openCall(page);
  activate(second);
  page.windowEvents.get('pagehide')();
  assert.equal(second.readyState, 3);
  assert.equal(page.resources.stopped, 2);
  assert.equal(page.resources.closed, 2);
});
