"""Execute Go2 standing-attitude gestures, paired stances, and bounded micro-steps."""
import asyncio
import json

from .go2_catalog import GO2_POSES


async def send_sport(bus, api_id, parameters, *, timeout=3):
    request = asyncio.create_task(bus.publish_request_new(
        'rt/api/sport/request', {'api_id': api_id, 'parameter': json.dumps(parameters)}))
    request.add_done_callback(lambda future: future.exception() if not future.cancelled() else None)
    reply = await asyncio.wait_for(asyncio.shield(request), timeout=timeout)
    status = reply.get('data', {}).get('header', {}).get('status', {})
    code = status.get('code')
    if type(code) is not int or code != 0:
        raise ValueError(f'Go2 姿态接口 {api_id} 返回 {code}')
    return status


async def play_keyframes(bus, targets, cancel, sleep, check_pose=None, step=.08):
    """Participant keyframes on the same path as the tested poses: BalanceStand, then small
    Euler steps (radians, x roll / y pitch / z yaw) toward each target, always back to neutral."""
    neutral = {'x': 0.0, 'y': 0.0, 'z': 0.0}
    current = dict(neutral)
    if cancel.is_set():
        return None
    try:
        await send_sport(bus, 1002, {})
        await sleep(.5)
        for target, seconds in targets:
            count = max(1, round(seconds / step))
            start = dict(current)
            for index in range(1, count + 1):
                if cancel.is_set():
                    return None
                if check_pose is not None:
                    check_pose()
                fraction = index / count
                current = {axis: round(start[axis] + (target[axis] - start[axis]) * fraction, 4) for axis in neutral}
                await send_sport(bus, 1007, current)
                await sleep(step)
    finally:
        status = await send_sport(bus, 1007, neutral)
    return status


async def play_pose(bus, preset, cancel, sleep, check_pose=None):
    send = lambda api_id, parameters: send_sport(bus, api_id, parameters)
    axes = ('x', 'y', 'z')
    neutral = dict.fromkeys(axes, 0.0)
    amplitude = GO2_POSES[preset]
    previous = 0.0
    if cancel.is_set():
        return None
    try:
        await send(1002, {})
        await sleep(.5)
        for target in (1.0, -1.0, 0.0):
            for index in range(1, 18):
                if cancel.is_set():
                    return None
                if check_pose is not None:
                    check_pose()
                fraction = min(index / 8, 1)
                value = previous + (target - previous) * fraction
                await send(1007, {axis: round(value * peak, 4) for axis, peak in zip(axes, amplitude)})
                await sleep(.08)
            previous = target
    finally:
        status = await send(1007, neutral)
    return status


async def play_stance(bus, enter_api, recover_api, hold_seconds, cancel, sleep):
    """Enter a low/sitting stance, hold briefly, and always send the paired recovery back to stand."""
    if cancel.is_set():
        return None
    entered = False
    try:
        await send_sport(bus, enter_api, {}, timeout=12)
        entered = True
        await sleep(hold_seconds)
    finally:
        if entered:
            status = await send_sport(bus, recover_api, {}, timeout=12)
        else:
            status = None
    return status


async def play_move_step(bus, vx, vy, vyaw, seconds, cancel, sleep, check_fresh=None, interval=.1):
    """Bounded low-speed velocity burst (Move 1008) followed unconditionally by 3x StopMove (1003)."""
    if cancel.is_set():
        return None
    steps = max(1, round(seconds / interval))
    payload = {'x': round(float(vx), 3), 'y': round(float(vy), 3), 'z': round(float(vyaw), 3)}
    status = None
    try:
        for _ in range(steps):
            if cancel.is_set():
                break
            if check_fresh is not None:
                check_fresh()
            await send_sport(bus, 1008, payload, timeout=2)
            await sleep(interval)
    finally:
        for _ in range(3):
            status = await send_sport(bus, 1003, {}, timeout=3)
            await sleep(.05)
    return status
