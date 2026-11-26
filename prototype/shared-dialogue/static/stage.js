// Designer-toy 3D stage: soft satin-matte Reachy Mini & Unitree Go2 + warm companion orb.
// Blends warm storybook charm with sleek sculpted 3D craft, and mirrors live Studio previews.
import * as THREE from '/static/three.module.min.js';

const host = document.getElementById('stage');
const bubble = document.getElementById('stage_bubble');
const previewTag = document.getElementById('stage_preview_tag');
const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
const DEG = Math.PI / 180;

const studioOverride = { reachy: null, go2: null };
function syncPreviewTag() {
  if (!previewTag) return;
  const parts = [];
  if (studioOverride.reachy?.label) parts.push('Mini · ' + studioOverride.reachy.label);
  if (studioOverride.go2?.label) parts.push('Go2 · ' + studioOverride.go2.label);
  previewTag.textContent = parts.length ? '▶ ' + parts.join('  /  ') : '';
  previewTag.hidden = !parts.length;
}
window.workbenchStage = {
  setPreviewPose(body, pose, label = '') {
    if (body !== 'reachy' && body !== 'go2') return;
    studioOverride[body] = { pose: { ...(pose || {}) }, label: label || '', at: performance.now() };
    syncPreviewTag();
  },
  clearPreviewPose(body) {
    if (body !== 'reachy' && body !== 'go2') return;
    studioOverride[body] = null;
    syncPreviewTag();
  },
  clearAllPreview() {
    studioOverride.reachy = null;
    studioOverride.go2 = null;
    syncPreviewTag();
  },
};

function start() {
  if (!host) return;
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'high-performance' });
  renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 2));
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  if ('outputColorSpace' in renderer && THREE.SRGBColorSpace) {
    renderer.outputColorSpace = THREE.SRGBColorSpace;
  }
  host.prepend(renderer.domElement);
  host.classList.add('ready');

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(29, 1, 0.1, 100);
  const look = new THREE.Vector3(0, 0.86, 0.08);

  // Bright, sunny studio lighting (no ACES desaturation, no dark env-map greying)
  scene.add(new THREE.HemisphereLight(0xffffff, 0xffcaa0, 1.35));
  const key = new THREE.DirectionalLight(0xfffaf2, 1.45);
  key.position.set(2.8, 7.2, 5.4);
  key.castShadow = true;
  key.shadow.mapSize.set(1024, 1024);
  Object.assign(key.shadow.camera, { left: -4.6, right: 4.6, top: 4.6, bottom: -4.6, near: 1, far: 20 });
  key.shadow.radius = 5;
  key.shadow.bias = -0.0004;
  scene.add(key);

  const fill = new THREE.DirectionalLight(0xfff4e6, 0.55);
  fill.position.set(-4.2, 4.0, 3.5);
  scene.add(fill);

  const rim = new THREE.DirectionalLight(0xffdfb8, 0.5);
  rim.position.set(0.0, 4.0, -5.0);
  scene.add(rim);

  // Luminous soft-satin vinyl toy material (pure vivid colors, soft milky highlights)
  const vinyl = (color, shininess = 28, emissive = 0x000000, emissiveIntensity = 0, extra = {}) =>
    new THREE.MeshPhongMaterial({ color, specular: 0x443b35, shininess, emissive, emissiveIntensity, ...extra });
  const mesh = (geometry, material, cast = true, receive = true) => {
    const m = new THREE.Mesh(geometry, material);
    m.castShadow = cast;
    m.receiveShadow = receive;
    return m;
  };
  const superBox = (w, h, d, e = 0.5) => {
    const g = new THREE.SphereGeometry(0.5, 52, 34), pos = g.attributes.position;
    const f = v => Math.sign(v) * Math.pow(Math.abs(v), e);
    for (let i = 0; i < pos.count; i++) {
      pos.setXYZ(i, f(pos.getX(i) * 2) * w / 2, f(pos.getY(i) * 2) * h / 2, f(pos.getZ(i) * 2) * d / 2);
    }
    g.computeVertexNormals();
    return g;
  };

  // Bright warm apricot-orange circular floor (matches the signature sunny orange base!)
  const floor = new THREE.Mesh(
    new THREE.CircleGeometry(4.6, 72),
    new THREE.MeshLambertMaterial({ color: 0xffd7b0, emissive: 0xffc690, emissiveIntensity: 0.28 })
  );
  floor.rotation.x = -Math.PI / 2;
  floor.receiveShadow = true;
  scene.add(floor);
  const dots = new THREE.Group();
  for (let i = 0; i < 26; i++) {
    const a = i / 26 * Math.PI * 2;
    const d = new THREE.Mesh(new THREE.CircleGeometry(0.048, 12), new THREE.MeshBasicMaterial({ color: 0xffb778 }));
    d.rotation.x = -Math.PI / 2;
    d.position.set(Math.cos(a) * 4.05, 0.006, Math.sin(a) * 4.05);
    dots.add(d);
  }
  scene.add(dots);

  const MINI_X = -1.42, DOG_X = 1.40;

  // Crisp vibrant orange & blue floor pads
  function glowPad(color, x, z, inner, outer) {
    const r = new THREE.Mesh(
      new THREE.RingGeometry(inner, outer, 64),
      new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.3, depthWrite: false })
    );
    r.rotation.x = -Math.PI / 2;
    r.position.set(x, 0.012, z);
    scene.add(r);
    return r;
  }
  const pads = {
    reachy: glowPad(0xff7f2a, MINI_X, 0.20, 0.62, 0.78),
    go2: glowPad(0x4585f4, DOG_X, 0.14, 0.96, 1.13),
  };

  // =========================================================================
  // Reachy Mini: bright creamy-white porcelain shell, warm cocoa hinge, glossy
  // bridged eyes, subtle rosy blush & delicate spring-coil antennae
  // =========================================================================
  const creamBody = vinyl(0xffffff, 34, 0xfff3e6, 0.16);
  const warmAccent = vinyl(0xf2dfd0, 20, 0xffebd6, 0.10);
  const charcoal = vinyl(0x473a34, 24, 0x1a1310, 0.08);
  const darkJoint = vinyl(0x342924, 30);
  const lensBlack = vinyl(0x14100e, 110, 0x000000, 0, { specular: 0x999999 });
  const lensBezel = vinyl(0x3c322d, 32);
  const whiteGlint = new THREE.MeshBasicMaterial({ color: 0xffffff });
  const blushMat = new THREE.MeshBasicMaterial({ color: 0xff9a80, transparent: true, opacity: 0.44, depthWrite: false });

  const mini = new THREE.Group();
  mini.position.set(MINI_X, 0, 0.20);
  mini.rotation.y = 0.26;
  mini.scale.setScalar(0.70);
  scene.add(mini);

  const miniBody = new THREE.Group();
  mini.add(miniBody);

  // Smooth sculpted curved bell body resting directly on y=0
  const bellPts = [
    new THREE.Vector2(0.0, 0.0),
    new THREE.Vector2(0.56, 0.0),
    new THREE.Vector2(0.61, 0.05),
    new THREE.Vector2(0.62, 0.17),
    new THREE.Vector2(0.56, 0.38),
    new THREE.Vector2(0.45, 0.56),
    new THREE.Vector2(0.36, 0.64),
    new THREE.Vector2(0.28, 0.66),
    new THREE.Vector2(0.0, 0.66),
  ];
  miniBody.add(mesh(new THREE.LatheGeometry(bellPts, 56), creamBody));
  const baseRing = mesh(new THREE.TorusGeometry(0.612, 0.014, 12, 56), warmAccent, false, false);
  baseRing.rotation.x = Math.PI / 2;
  baseRing.position.y = 0.14;
  miniBody.add(baseRing);
  const collarWell = mesh(new THREE.CylinderGeometry(0.26, 0.29, 0.03, 36), darkJoint, false, true);
  collarWell.position.y = 0.655;
  miniBody.add(collarWell);

  // Cute compact articulated neck hinge
  const neckStem = mesh(new THREE.CylinderGeometry(0.11, 0.14, 0.26, 28), charcoal);
  neckStem.position.set(0, 0.77, -0.01);
  miniBody.add(neckStem);
  const neckPivot = mesh(new THREE.CylinderGeometry(0.068, 0.068, 0.21, 22), charcoal);
  neckPivot.rotation.z = Math.PI / 2;
  neckPivot.position.set(0, 0.77, 0.04);
  miniBody.add(neckPivot);

  // Plush wide rounded-capsule head
  const HEAD_Y = 1.15;
  const head = new THREE.Group();
  head.position.set(0, HEAD_Y, 0.02);
  miniBody.add(head);

  const HEAD = { w: 1.32, h: 0.88, d: 0.82 };
  head.add(mesh(superBox(HEAD.w, HEAD.h, HEAD.d, 0.52), creamBody));

  // Expressive curved obsidian lens eyes + subtle rosy cheeks
  const miniEyes = [];
  for (const side of [-1, 1]) {
    const eye = new THREE.Group();
    eye.position.set(side * 0.285, 0.01, HEAD.d / 2 - 0.01);
    head.add(eye);
    const bezel = mesh(new THREE.CylinderGeometry(0.215, 0.222, 0.036, 40), lensBezel, false, false);
    bezel.rotation.x = Math.PI / 2;
    eye.add(bezel);
    const lens = mesh(new THREE.SphereGeometry(0.192, 32, 24), lensBlack, false, false);
    lens.scale.set(1, 1, 0.28);
    lens.position.z = 0.014;
    eye.add(lens);
    const glint = new THREE.Mesh(new THREE.CircleGeometry(0.056, 20), whiteGlint);
    glint.position.set(0.064, 0.072, 0.070);
    eye.add(glint);
    const glint2 = new THREE.Mesh(new THREE.CircleGeometry(0.024, 14), whiteGlint);
    glint2.position.set(-0.064, -0.066, 0.070);
    eye.add(glint2);
    eye.userData.shine = [glint, glint2];
    miniEyes.push(eye);

    const cheek = new THREE.Mesh(new THREE.CircleGeometry(0.085, 20), blushMat);
    cheek.scale.set(1.25, 0.72, 1);
    cheek.position.set(side * 0.45, -0.17, HEAD.d / 2 - 0.015);
    cheek.rotation.y = side * 0.34;
    head.add(cheek);
  }
  const bridge = mesh(new THREE.CapsuleGeometry(0.015, 0.16, 6, 12), lensBezel, false, false);
  bridge.rotation.z = Math.PI / 2;
  bridge.position.set(0, 0.015, HEAD.d / 2 + 0.004);
  head.add(bridge);

  // Refined delicate spring-coil antennae (iconic charm + crisp 3D craft)
  class Coil extends THREE.Curve {
    getPoint(t, target = new THREE.Vector3()) {
      const a = t * Math.PI * 2 * 5.5;
      return target.set(Math.cos(a) * 0.036, t * 0.14, Math.sin(a) * 0.036);
    }
  }
  const antennas = [];
  for (const [side, baseTilt] of [[-1, 0.15], [1, -0.20]]) {
    const pivot = new THREE.Group();
    pivot.position.set(side * 0.38, HEAD.h / 2 - 0.04, -0.06);
    pivot.rotation.z = baseTilt;
    head.add(pivot);
    const mount = mesh(new THREE.CylinderGeometry(0.042, 0.056, 0.055, 20), charcoal);
    mount.position.y = 0.025;
    pivot.add(mount);
    const coil = mesh(new THREE.TubeGeometry(new Coil(), 80, 0.010, 8), darkJoint, false, false);
    coil.position.y = 0.05;
    pivot.add(coil);
    const rod = mesh(new THREE.CylinderGeometry(0.018, 0.022, 0.78, 16), creamBody);
    rod.position.y = 0.19 + 0.39;
    pivot.add(rod);
    const tip = mesh(new THREE.CapsuleGeometry(0.028, 0.085, 8, 16), charcoal);
    tip.position.y = 0.19 + 0.78;
    pivot.add(tip);
    antennas.push({ pivot, side, base: baseTilt });
  }

  // =========================================================================
  // Unitree Go2: bright crisp white + vivid periwinkle-blue saddle & thighs +
  // cheerful sky-blue collar + cute glowing aqua-blue eyes on Go2 faceplate
  // =========================================================================
  const go2White = vinyl(0xffffff, 36, 0xf0f6ff, 0.18);
  const go2Saddle = vinyl(0x5b76a6, 28, 0x26395c, 0.16);
  const go2Joint = vinyl(0x45587a, 32, 0x1a253a, 0.12);
  const go2Trim = vinyl(0x9ec0f5, 48, 0x4c7ad6, 0.12);
  const go2Dark = vinyl(0x2d384c, 34, 0x111722, 0.10);
  const go2Paw = vinyl(0x2d3544, 18);
  const go2Collar = vinyl(0x3d8bfd, 42, 0x226be6, 0.26);
  const go2EyeMat = new THREE.MeshBasicMaterial({ color: 0x8be8ff });

  const dog = new THREE.Group();
  dog.position.set(DOG_X, 0, 0.14);
  dog.rotation.y = -0.62;
  dog.scale.setScalar(1.14);
  scene.add(dog);

  const dogRoot = new THREE.Group();
  dog.add(dogRoot);

  const TORSO_Y = 0.76;
  const torso = new THREE.Group();
  torso.position.set(0, TORSO_Y, 0);
  dogRoot.add(torso);

  // Streamlined pearl-white plush chassis
  torso.add(mesh(superBox(0.58, 0.34, 1.16, 0.56), go2White));
  // Soft rounded slate-blue dorsal saddle (friendly silhouette, no sharp box!)
  const saddle = mesh(superBox(0.44, 0.10, 0.76, 0.48), go2Saddle);
  saddle.position.set(0, 0.15, -0.06);
  torso.add(saddle);
  // Signature cheerful sky-blue Unitree neck/chest collar ring
  const collar = mesh(new THREE.TorusGeometry(0.245, 0.028, 14, 40), go2Collar, false, false);
  collar.scale.set(1.12, 0.74, 1);
  collar.position.set(0, 0.0, 0.43);
  torso.add(collar);
  // Clean dark-slate underbelly
  const belly = mesh(superBox(0.45, 0.13, 0.84, 0.46), go2Dark);
  belly.position.set(0, -0.125, -0.02);
  torso.add(belly);

  // Sleek recessed Go2 front faceplate combining authentic camera lens + cute glowing LED eyes
  const dogFace = new THREE.Group();
  dogFace.position.set(0, -0.005, 0.555);
  torso.add(dogFace);
  const visor = mesh(superBox(0.38, 0.19, 0.095, 0.44), go2Dark);
  dogFace.add(visor);
  // Centered glossy Go2 main lens
  const camRing = mesh(new THREE.TorusGeometry(0.044, 0.007, 12, 28), go2Trim, false, false);
  camRing.position.set(0, -0.015, 0.048);
  dogFace.add(camRing);
  const camLens = mesh(new THREE.SphereGeometry(0.039, 22, 16), lensBlack, false, false);
  camLens.scale.set(1, 1, 0.45);
  camLens.position.set(0, -0.015, 0.045);
  dogFace.add(camLens);
  const camGlint = new THREE.Mesh(new THREE.CircleGeometry(0.011, 12), whiteGlint);
  camGlint.position.set(0.012, -0.003, 0.066);
  dogFace.add(camGlint);
  // Two cute glowing pill eyes on upper corners of the Go2 visor (gives Go2 living charm!)
  const dogEyes = [];
  for (const side of [-1, 1]) {
    const e = new THREE.Mesh(new THREE.CapsuleGeometry(0.017, 0.018, 8, 12), go2EyeMat);
    e.position.set(side * 0.105, 0.022, 0.048);
    dogFace.add(e);
    dogEyes.push(e);
  }

  // Optional Bluetooth speaker pod (only shown when configured)
  const speaker = new THREE.Group();
  speaker.position.set(0, 0.255, -0.08);
  speaker.add(mesh(superBox(0.28, 0.13, 0.22, 0.40), vinyl(0xff8a3d, 28, 0xd45b12, 0.15)));
  speaker.visible = false;
  torso.add(speaker);

  // 4 sculpted articulated legs (pearl-white housings + slate-blue joints + silver-blue trim + cute rubber paws)
  const legs = [];
  for (const [sx, sz] of [[-1, 1], [1, 1], [-1, -1], [1, -1]]) {
    const hip = new THREE.Group();
    hip.position.set(sx * 0.30, TORSO_Y - 0.025, sz * 0.39);
    dogRoot.add(hip);

    const hipHousing = mesh(new THREE.CylinderGeometry(0.115, 0.115, 0.11, 28), go2White);
    hipHousing.rotation.z = Math.PI / 2;
    hipHousing.position.x = -sx * 0.02;
    hip.add(hipHousing);
    const hipDrum = mesh(new THREE.CylinderGeometry(0.092, 0.092, 0.135, 28), go2Saddle);
    hipDrum.rotation.z = Math.PI / 2;
    hipDrum.position.x = sx * 0.015;
    hip.add(hipDrum);
    const hipTrim = mesh(new THREE.TorusGeometry(0.068, 0.009, 10, 24), go2Trim, false, false);
    hipTrim.rotation.y = Math.PI / 2;
    hipTrim.position.x = sx * 0.084;
    hip.add(hipTrim);

    // Sculpted upper thigh (slate-blue accent matching saddle)
    const thigh = mesh(new THREE.CapsuleGeometry(0.058, 0.27, 8, 18), go2Saddle);
    thigh.position.set(sx * 0.036, -0.17, -0.055);
    thigh.rotation.x = 0.32;
    hip.add(thigh);

    // Cylindrical knee joint
    const knee = new THREE.Group();
    knee.position.set(sx * 0.036, -0.34, -0.11);
    hip.add(knee);
    const kneeDrum = mesh(new THREE.CylinderGeometry(0.064, 0.064, 0.094, 24), go2Joint);
    kneeDrum.rotation.z = Math.PI / 2;
    knee.add(kneeDrum);

    // Crisp pearl-white lower shin
    const shin = mesh(new THREE.CapsuleGeometry(0.044, 0.30, 8, 18), go2White);
    shin.position.set(0, -0.175, 0.055);
    shin.rotation.x = -0.30;
    knee.add(shin);

    // Cute rounded dark rubber paw planted neatly on y=0
    const paw = mesh(new THREE.SphereGeometry(0.068, 18, 14), go2Paw);
    paw.scale.set(0.98, 0.76, 1.16);
    paw.position.set(0, -0.345, 0.105);
    knee.add(paw);

    legs.push({ hip, knee, sx, sz, isFrontRight: sx === 1 && sz === 1, diag: sx * sz });
  }

  // =========================================================================
  // Warm golden companion orb (radiant amber glow hovering in-frame)
  // =========================================================================
  const orb = new THREE.Group();
  scene.add(orb);
  orb.add(new THREE.Mesh(new THREE.SphereGeometry(0.10, 24, 16), new THREE.MeshBasicMaterial({ color: 0xffd362 })));
  const glowCanvas = document.createElement('canvas');
  glowCanvas.width = glowCanvas.height = 128;
  const g = glowCanvas.getContext('2d');
  const grad = g.createRadialGradient(64, 64, 0, 64, 64, 64);
  grad.addColorStop(0, 'rgba(255,216,108,0.96)');
  grad.addColorStop(0.38, 'rgba(255,190,88,0.48)');
  grad.addColorStop(1, 'rgba(255,170,80,0)');
  g.fillStyle = grad;
  g.fillRect(0, 0, 128, 128);
  const glow = new THREE.Sprite(new THREE.SpriteMaterial({
    map: new THREE.CanvasTexture(glowCanvas), transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
  }));
  glow.scale.set(0.96, 0.96, 1);
  orb.add(glow);
  const orbLight = new THREE.PointLight(0xffc668, 1.35, 3.2);
  orb.add(orbLight);

  const anchor = {
    reachy: new THREE.Vector3(MINI_X + 0.02, 1.84, 0.20),
    go2: new THREE.Vector3(DOG_X, 1.72, 0.14),
    none: new THREE.Vector3(0, 1.58, 0.26),
  };
  let wb = window.workbenchState || null, motion = null;
  let current = 'none', from = anchor.none.clone(), flight = 1, sleep = 0;
  orb.position.copy(anchor.none);

  window.addEventListener('workbench:state', e => { wb = e.detail; });
  window.addEventListener('workbench:motion', e => { motion = e.detail; });

  // Gentle cursor parallax
  const tilt = { x: 0, y: 0 }, aim = { x: 0, y: 0 };
  host.addEventListener('pointermove', e => {
    const r = host.getBoundingClientRect();
    aim.x = ((e.clientX - r.left) / r.width - 0.5);
    aim.y = ((e.clientY - r.top) / r.height - 0.5);
  });
  host.addEventListener('pointerleave', () => { aim.x = aim.y = 0; });

  function resize() {
    const w = host.clientWidth, h = host.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.fov = w / h < 1.3 ? 36 : w / h > 2.1 ? 26 : 30;
    camera.updateProjectionMatrix();
  }
  new ResizeObserver(resize).observe(host);
  resize();

  const thinking = new Set(['generating', 'transcribing', 'synthesizing']);
  const labels = { speaking: '♪ 说话中', paused: '💤 暂停', fault: '⚠️ 需处理', switching: '✨ 换身体', stopping: '⏹ 停止中', ended: '👋 已结束' };
  const v = new THREE.Vector3();
  const clock = new THREE.Clock();
  const ease = x => x < 0.5 ? 2 * x * x : 1 - Math.pow(-2 * x + 2, 2) / 2;
  const lerp = (a, b, f) => a + (b - a) * f;

  // Smooth interpolation state for live Studio preview & dialogue animation
  const mCur = { hx: 0, hy: 0, hz: 0, by: 0, lx: 0, ly: HEAD_Y, al: antennas[0].base, ar: antennas[1].base, ax: 0 };
  const gCur = { py: 0, pz: 0, rx: 0, ry: 0, rz: 0, paw: 0, stride: 0 };

  renderer.setAnimationLoop(() => {
    const dt = Math.min(clock.getDelta(), 0.05), t = clock.elapsedTime, k = reduce ? 0 : 1;
    const s = wb?.state || 'idle', body = wb?.body || 'none';
    const target = anchor[body] ? body : 'none';
    if (target !== current) { from = orb.position.clone(); current = target; flight = reduce ? 1 : 0; }

    // Companion orb flight
    if (flight < 1) {
      flight = Math.min(1, flight + dt / 0.88);
      const p = ease(flight), to = anchor[current];
      orb.position.lerpVectors(from, to, p);
      orb.position.y += Math.sin(p * Math.PI) * 0.92;
    } else {
      orb.position.copy(anchor[current]);
      orb.position.y += Math.sin(t * 2.0) * 0.055 * k;
      orb.position.x += Math.cos(t * 1.35) * 0.04 * k;
    }
    const live = window.workbenchLive?.active ? window.workbenchLive : null;
    const busy = thinking.has(s) || live?.phase === 'thinking';
    const speaking = s === 'speaking' || live?.phase === 'speaking';
    const moving = motion && (motion.status === 'running' || motion.busy);
    const pulse = speaking ? 1 + Math.sin(t * 16) * 0.17 * k : busy ? 1 + Math.sin(t * 6) * 0.11 * k : 1;
    glow.scale.setScalar(0.96 * pulse * (current === 'none' ? 0.8 : 1));
    orbLight.intensity = s === 'fault' ? 0.45 : current === 'none' ? 0.8 : 1.38;
    glow.material.color.set(s === 'fault' ? 0xff8a8a : 0xffffff);

    const miniOn = current === 'reachy', dogOn = current === 'go2';
    const miniPreview = studioOverride.reachy;
    const go2Preview = studioOverride.go2;
    const smooth = Math.min(1, dt * 16);

    // ----- Reachy Mini -----
    sleep += ((miniOn || miniPreview ? 0 : 1) - sleep) * Math.min(1, dt * 4);
    let mTarget;
    if (miniPreview) {
      const p = miniPreview.pose;
      mTarget = {
        hx: -(p.pitch || 0) * DEG,
        hy: -(p.yaw || 0) * DEG,
        hz: (p.roll || 0) * DEG,
        by: -(p.body_yaw || 0) * DEG,
        lx: -(p.shift_x || 0) * 0.015,
        ly: HEAD_Y - (p.shift_y || 0) * 0.015,
        al: antennas[0].base + (p.left || 0) * DEG,
        ar: antennas[1].base - (p.right || 0) * DEG,
        ax: 0,
      };
    } else {
      const miniTalk = miniOn && speaking ? Math.sin(t * 13) * 0.025 : 0;
      mTarget = {
        hx: 0.25 * sleep + (miniOn && speaking ? Math.sin(t * 6.5) * 0.075 : 0) * k,
        hy: (miniOn && !sleep ? Math.sin(t * 0.9) * 0.08 : 0) * k,
        hz: (miniOn && moving ? Math.sin(t * 4) * 0.2 : busy && miniOn ? 0.11 : Math.sin(t * 0.7) * 0.028) * k,
        by: 0,
        lx: 0,
        ly: HEAD_Y - 0.075 * sleep + Math.sin(t * 1.6) * 0.016 * k * (1 - sleep) + miniTalk * k,
        al: antennas[0].base + 0.38 * sleep + Math.sin(t * (miniOn && (speaking || moving) ? 9 : 1.5) - 1) * (miniOn ? 0.11 : 0.02) * k,
        ar: antennas[1].base - 0.38 * sleep + Math.sin(t * (miniOn && (speaking || moving) ? 9 : 1.5) + 1) * (miniOn ? 0.11 : 0.02) * k,
        ax: -0.48 * sleep,
      };
    }
    for (const kName of Object.keys(mCur)) mCur[kName] = lerp(mCur[kName], mTarget[kName], smooth);
    miniBody.rotation.y = mCur.by;
    head.position.set(mCur.lx, mCur.ly, 0.02);
    head.rotation.set(mCur.hx, mCur.hy, mCur.hz);
    antennas[0].pivot.rotation.set(mCur.ax, 0, mCur.al);
    antennas[1].pivot.rotation.set(mCur.ax, 0, mCur.ar);
    for (const eye of miniEyes) for (const spot of eye.userData.shine) spot.visible = sleep < 0.5 || !!miniPreview;

    // ----- Unitree Go2 -----
    let gTarget;
    if (go2Preview) {
      const p = go2Preview.pose;
      gTarget = {
        py: -(p.shift_y || 0) * 0.011,
        pz: -(p.shift_x || 0) * 0.012,
        rx: -(p.pitch || 0) * DEG,
        ry: (p.yaw || 0) * DEG,
        rz: -(p.roll || 0) * DEG,
        paw: (p.paw || 0) * DEG,
        stride: (p.stride || 0) * DEG,
      };
    } else {
      gTarget = {
        py: Math.sin(t * 1.8) * 0.011 * k * (dogOn ? 1 : 0.35),
        pz: 0,
        rx: (dogOn && speaking ? Math.sin(t * 6.5) * 0.055 : 0) * k,
        ry: (dogOn ? Math.sin(t * 0.85) * 0.08 : 0) * k,
        rz: (dogOn && moving ? Math.sin(t * 5) * 0.08 : 0) * k,
        paw: 0,
        stride: (dogOn && moving ? Math.sin(t * 6) * 0.14 : 0) * k,
      };
    }
    for (const kName of Object.keys(gCur)) gCur[kName] = lerp(gCur[kName], gTarget[kName], smooth);
    dogRoot.position.set(0, gCur.py, gCur.pz);
    dogRoot.rotation.y = gCur.ry;
    torso.rotation.set(gCur.rx, 0, gCur.rz);
    const crouchBend = Math.max(0, -gCur.py) * 2.1;
    for (const leg of legs) {
      if (leg.isFrontRight && Math.abs(gCur.paw) > 0.01) {
        leg.hip.rotation.x = gCur.paw * 1.45;
        leg.hip.rotation.z = Math.sin(t * 9) * 0.14 * Math.min(1, Math.abs(gCur.paw) * 2);
        leg.knee.rotation.x = -gCur.paw * 0.55;
      } else {
        leg.hip.rotation.x = gCur.stride * leg.diag + crouchBend * 0.45;
        leg.hip.rotation.z = 0;
        leg.knee.rotation.x = -crouchBend * 0.85;
      }
    }
    // Gentle adorable eye blink on Go2 when active
    const blink = (dogOn || go2Preview) && (t % 4.6) > 4.46 ? 0.18 : 1;
    for (const e of dogEyes) e.scale.y = blink;
    go2EyeMat.color.set((dogOn || go2Preview) ? 0x8be8ff : 0x6780a8);
    speaker.visible = wb?.devices?.go2?.config?.audio_path === 'speaker';

    // Pad glow
    pads.reachy.material.opacity = (miniOn || miniPreview) ? 0.68 + Math.sin(t * 3) * 0.14 * k : 0.24;
    pads.go2.material.opacity = (dogOn || go2Preview) ? 0.68 + Math.sin(t * 3) * 0.14 * k : 0.24;

    // Camera parallax — balanced framing so golden orb + Mini antennae + larger Go2 all fit comfortably
    tilt.x += (aim.x - tilt.x) * 0.06;
    tilt.y += (aim.y - tilt.y) * 0.06;
    camera.position.set(tilt.x * 1.0 * k, 2.7 - tilt.y * 0.42 * k, 8.2);
    camera.lookAt(look);
    renderer.render(scene, camera);

    // Floating status bubble
    const liveLabels = { connecting: '📞 接通中…', listening: '👂 在听', user_speaking: '🗣 你在说…', thinking: '💭 想一想…', speaking: '♪ 说话中' };
    let text = live ? (liveLabels[live.phase] || '') : (labels[s] || (busy ? '💭 想一想…' : ''));
    if (!wb || s === 'idle') text = '';
    if (miniPreview || go2Preview) text = '';
    if (text) {
      v.copy(orb.position);
      v.y += 0.30;
      v.project(camera);
      bubble.style.left = ((v.x + 1) / 2 * host.clientWidth) + 'px';
      bubble.style.top = Math.max(40, (1 - v.y) / 2 * host.clientHeight) + 'px';
      if (bubble.textContent !== text) bubble.textContent = text;
    }
    bubble.hidden = !text;
  });
}

try { start(); } catch (error) { console.warn('3D stage unavailable; showing the simple fallback.', error); }
