"use strict";
// 自定义姿态的调控板，仿 Reachy Mini 桌面 App 的 Controller：朝向摇杆、侧倾滑杆、天线 / 身体旋钮。
// 只负责绘制与指针交互；数值方向与 catalog.axes 一致（正值 = 轴标签里的第一个方向）。
(() => {
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  const SWEEP = 135;  // 满量程时旋钮指针转到 ±135°

  // pad: 两轴；slider: 单轴；dials: 一组旋钮。flip 让“向左拖 = 正值”与屏幕上的方向一致。
  const LAYOUT = {
    reachy: [
      { type: 'pad', area: 'pad', title: '头部朝向', x: 'yaw', y: 'pitch', names: ['转头', '抬头'], flipX: true, labels: ['抬头', '低头', '左', '右'] },
      { type: 'slider', area: 'roll', title: '歪头', key: 'roll', flip: true, ends: ['左', '右'] },
      { type: 'dials', area: 'dials', dials: [{ key: 'left', label: '左天线', flip: true }, { key: 'right', label: '右天线' }, { key: 'body_yaw', label: '身体', flip: true }] },
    ],
    go2: [
      { type: 'pad', area: 'pad', title: '机身朝向', x: 'yaw', y: 'pitch', names: ['转向', '俯仰'], flipX: true, labels: ['前端抬起', '压低', '左转', '右转'] },
      { type: 'slider', area: 'roll', title: '侧倾', key: 'roll', ends: ['狗的左', '狗的右'] },
    ],
  };
  const range = (catalog, body, key) => {
    const axis = catalog.axes[body].find(a => a.key === key);
    return axis ? [axis.min, axis.max] : [-10, 10];
  };
  const tip = (catalog, body, key) => catalog.axes[body].find(a => a.key === key)?.label || '';

  function html(body, catalog) {
    const cells = LAYOUT[body].map(cell => {
      if (cell.type === 'pad') {
        const [t, b, l, r] = cell.labels;
        return `<div class="rc-cell rc-area-${cell.area}"><h5><span>${cell.title}</span><output data-rc-out="${cell.x}|${cell.y}" data-rc-names="${(cell.names || []).join('|')}"></output></h5>
          <div class="rc-pad" tabindex="0" role="slider" aria-label="${cell.title}（方向键微调，双击回中）" title="拖动调整，双击回中" data-rc-pad data-x="${cell.x}" data-y="${cell.y}" data-flipx="${cell.flipX ? 1 : 0}">
          <span class="ax t">${t}</span><span class="ax b">${b}</span><span class="ax l">${l}</span><span class="ax r">${r}</span><i class="knob"></i></div></div>`;
      }
      if (cell.type === 'slider') {
        const [lo, hi] = range(catalog, body, cell.key);
        return `<div class="rc-cell rc-area-${cell.area}"><h5><span title="${tip(catalog, body, cell.key)}">${cell.title}</span><output data-rc-out="${cell.key}"></output></h5>
          <input type="range" min="${lo}" max="${hi}" step="1" data-rc-slider="${cell.key}" data-flip="${cell.flip ? 1 : 0}" aria-label="${cell.title}">
          <div class="rc-scale"><span>${cell.ends[0]}</span><span>${cell.ends[1]}</span></div></div>`;
      }
      return `<div class="rc-cell rc-area-${cell.area}"><div class="rc-dials">${cell.dials.map(d =>
        `<div class="rc-dial-wrap"><div class="rc-dial" tabindex="0" role="slider" aria-label="${d.label}（方向键微调，双击回中）" title="${tip(catalog, body, d.key)} · 拖动旋转，双击回中" data-rc-dial="${d.key}" data-flip="${d.flip ? 1 : 0}"></div><span>${d.label}<output data-rc-out="${d.key}"></output></span></div>`).join('')}</div></div>`;
    }).join('');
    return `<div class="rc-grid rc-${body}">${cells}</div>`;
  }

  // 把姿态写回控件（不触发事件）
  function sync(root, body, catalog, pose) {
    const val = key => Math.round(pose[key] || 0);
    root.querySelectorAll('[data-rc-pad]').forEach(pad => {
      const { x, y } = pad.dataset, [xl, xh] = range(catalog, body, x), [yl, yh] = range(catalog, body, y);
      let fx = (val(x) - xl) / (xh - xl);
      if (pad.dataset.flipx === '1') fx = 1 - fx;
      const knob = pad.querySelector('.knob');
      knob.style.left = (fx * 100).toFixed(1) + '%';
      knob.style.top = ((1 - (val(y) - yl) / (yh - yl)) * 100).toFixed(1) + '%';
    });
    root.querySelectorAll('[data-rc-slider]').forEach(input => {
      input.value = (input.dataset.flip === '1' ? -1 : 1) * val(input.dataset.rcSlider);
      input.style.setProperty('--fill', ((input.value - input.min) / (input.max - input.min) * 100).toFixed(2) + '%');
    });
    root.querySelectorAll('[data-rc-dial]').forEach(dial => {
      const key = dial.dataset.rcDial, [lo, hi] = range(catalog, body, key);
      const a = val(key) * (dial.dataset.flip === '1' ? -1 : 1) / Math.max(Math.abs(lo), Math.abs(hi)) * SWEEP;
      dial.style.setProperty('--a', a + 'deg');
      dial.style.setProperty('--pos', Math.max(0, a) + 'deg');
      dial.style.setProperty('--neg', Math.max(0, -a) + 'deg');
    });
    root.querySelectorAll('[data-rc-out]').forEach(out => {
      const names = (out.dataset.rcNames || '').split('|');
      out.innerHTML = out.dataset.rcOut.split('|').map((k, i) => `<span>${names[i] ? `<i>${names[i]}</i>` : ''}${val(k)}°</span>`).join('');
    });
  }

  // onChange(patch, final)：拖动中 final=false，松手时 final=true
  function bind(root, body, catalog, onChange) {
    const drag = (node, move) => node.addEventListener('pointerdown', event => {
      event.preventDefault();
      try { node.setPointerCapture(event.pointerId); } catch {}
      node.classList.add('active');
      move(event);
      const onMove = e => move(e);
      const onUp = () => {
        node.classList.remove('active');
        node.removeEventListener('pointermove', onMove);
        node.removeEventListener('pointerup', onUp);
        node.removeEventListener('pointercancel', onUp);
        onChange({}, true);
      };
      node.addEventListener('pointermove', onMove);
      node.addEventListener('pointerup', onUp);
      node.addEventListener('pointercancel', onUp);
    });
    root.querySelectorAll('[data-rc-pad]').forEach(pad => {
      const { x, y } = pad.dataset, flipX = pad.dataset.flipx === '1';
      const [xl, xh] = range(catalog, body, x), [yl, yh] = range(catalog, body, y);
      drag(pad, event => {
        const box = pad.getBoundingClientRect();
        let fx = clamp((event.clientX - box.left) / box.width, 0, 1);
        if (flipX) fx = 1 - fx;
        const fy = 1 - clamp((event.clientY - box.top) / box.height, 0, 1);
        onChange({ [x]: Math.round(xl + fx * (xh - xl)), [y]: Math.round(yl + fy * (yh - yl)) }, false);
      });
      pad.addEventListener('dblclick', () => onChange({ [x]: 0, [y]: 0 }, true));
      pad.addEventListener('keydown', event => {
        const dir = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] }[event.key];
        if (!dir) return;
        event.preventDefault();
        const step = event.shiftKey ? 5 : 1;
        onChange({ __nudge: { [x]: dir[0] * step * (flipX ? -1 : 1), [y]: dir[1] * step } }, true);
      });
    });
    root.querySelectorAll('[data-rc-slider]').forEach(input => {
      const key = input.dataset.rcSlider, sign = input.dataset.flip === '1' ? -1 : 1;
      input.addEventListener('input', () => onChange({ [key]: Number(input.value) * sign }, false));
      input.addEventListener('change', () => onChange({}, true));
    });
    root.querySelectorAll('[data-rc-dial]').forEach(dial => {
      const key = dial.dataset.rcDial, sign = dial.dataset.flip === '1' ? -1 : 1;
      const [lo, hi] = range(catalog, body, key), max = Math.max(Math.abs(lo), Math.abs(hi));
      drag(dial, event => {
        const box = dial.getBoundingClientRect();
        const dx = event.clientX - (box.left + box.width / 2), dy = event.clientY - (box.top + box.height / 2);
        const deg = clamp(Math.atan2(dx, -dy) * 180 / Math.PI, -SWEEP, SWEEP);
        onChange({ [key]: clamp(Math.round(deg / SWEEP * max * sign), lo, hi) }, false);
      });
      dial.addEventListener('dblclick', () => onChange({ [key]: 0 }, true));
      dial.addEventListener('keydown', event => {
        const d = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 }[event.key];
        if (!d) return;
        event.preventDefault();
        onChange({ __nudge: { [key]: d * (event.shiftKey ? 5 : 1) * sign } }, true);
      });
    });
  }

  // 合并 __nudge 增量并夹在实测范围内
  function apply(pose, patch, body, catalog) {
    const next = { ...pose };
    const set = (key, v) => { const [lo, hi] = range(catalog, body, key); next[key] = clamp(Math.round(v), lo, hi); };
    for (const [key, v] of Object.entries(patch)) {
      if (key === '__nudge') for (const [k, d] of Object.entries(v)) set(k, (next[k] || 0) + d);
      else set(key, v);
    }
    return next;
  }

  window.MiniController = { html, sync, bind, apply };
})();
