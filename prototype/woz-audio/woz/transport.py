"""Persistent audio transports. No locomotion, posture, or motor APIs."""
import asyncio
from array import array
import contextlib
import ipaddress
import json
from pathlib import Path
import re
import time

from .audio import BLOCK, RATE, SAMPLES, make_track
from .network import pin_sdp_to_ipv4, routed_local_ipv4, connection_profile


class Transport:
    def __init__(self, sources, selected, emit, failed):
        self.sources, self.selected = sources, selected
        self.emit, self.failed = emit, failed
        self.mode = None
        self.connected = False
        self.tasks = []
        self.peers = []
        self.tracks = []
        self.conn = self.hub = self.output = None
        self.megaphone = False
        self.closing = False
        self.stats = {"received_frames": 0, "nonzero_frames": 0, "peak": 0}
        self.local_ready = False
        self.volume = None
        self.volume_lock = asyncio.Lock()

    async def _vui_volume(self, api_id, parameters):
        if self.mode != "go2" or not self.connected or not self.conn:
            raise ValueError("请先连接 Go2，再调整机身音量")
        try:
            response = await asyncio.wait_for(
                self.conn.datachannel.pub_sub.publish_request_new("rt/api/vui/request",
                    {"api_id": api_id, "parameter": json.dumps(parameters)}), timeout=3)
            data = response["data"]
            code = data["header"]["status"]["code"]
            if code != 0:
                raise ValueError(f"机器狗拒绝音量操作（{code}）")
            body = data.get("data") or "{}"
            return json.loads(body) if isinstance(body, str) else body
        except (asyncio.TimeoutError, KeyError, TypeError, json.JSONDecodeError) as exc:
            self.volume = None
            raise ValueError("未收到有效的音量确认，请重新读取") from exc

    async def _read_volume(self):
        # IDs match the robot's installed official Go2 VuiClient, not AudioHub.
        body = await self._vui_volume(1004, {})
        level = body.get("volume") if isinstance(body, dict) else None
        if type(level) is not int or not 0 <= level <= 10:
            self.volume = None
            raise ValueError("机器狗返回的音量无效")
        self.volume = level
        return level

    async def get_volume(self):
        async with self.volume_lock:
            return await self._read_volume()

    async def set_volume(self, level):
        if type(level) is not int or not 0 <= level <= 10:
            raise ValueError("机身音量须为 0–10 的整数")
        async with self.volume_lock:
            await self._vui_volume(1003, {"volume": level})
            # Firmware acknowledges before the new level becomes readable.
            for _ in range(10):
                await asyncio.sleep(0.2)
                actual = await self._read_volume()
                if actual == level:
                    return actual
            raise ValueError(f"音量尚未确认：请求 {level}，设备读回 {actual}，请重新读取")

    async def connect(self, settings):
        self.closing = False
        self.mode = settings["mode"]
        try:
            if self.mode == "loopback":
                await self._loopback()
            elif self.mode == "local":
                await self._local()
            elif self.mode == "go2":
                await self._go2(settings)
                # Desktop/digital output is optional during dog-only bring-up.
                try:
                    await self._local()
                except Exception as exc:
                    self.emit("local_output_unavailable", error_type=type(exc).__name__)
            else:
                raise ValueError("未知输出方式")
            self.connected = True
        except BaseException:
            await self.close()
            raise

    def ready_for(self, target):
        if not self.connected:
            return False
        return self.mode == "loopback" or self.mode == "local" or target == "dog" or self.local_ready

    async def _loopback(self):
        from aiortc import RTCPeerConnection, RTCConfiguration
        tx = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        rx = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.peers.extend([tx, rx])
        transport = self

        class RoutedSource:
            def render(self):
                return transport.sources[transport.selected()].render()

        track = make_track(RoutedSource())
        self.tracks.append(track)
        tx.addTrack(track)

        @rx.on("track")
        def receive(remote):
            async def drain():
                import av
                resampler = av.AudioResampler(format="s16", layout="mono", rate=RATE)
                try:
                    while True:
                        frame = await remote.recv()
                        for output in resampler.resample(frame):
                            pcm = bytes(output.planes[0])[:output.samples * 2]
                            peak = max((abs(x) for x in array("h", pcm)), default=0)
                            self.stats["received_frames"] += 1
                            self.stats["nonzero_frames"] += int(peak > 30)
                            self.stats["peak"] = peak
                except Exception:
                    if not self.closing:
                        self.connected = False
                        self.failed("loopback_receive_ended")
            self.tasks.append(asyncio.create_task(drain()))

        await tx.setLocalDescription(await tx.createOffer())
        await rx.setRemoteDescription(tx.localDescription)
        await rx.setLocalDescription(await rx.createAnswer())
        await tx.setRemoteDescription(rx.localDescription)
        await self._wait_connected(tx)
        self.tasks.append(asyncio.create_task(self._monitor(tx)))

    async def _wait_connected(self, peer):
        deadline = time.monotonic() + 15
        while peer.connectionState != "connected":
            if peer.connectionState in {"failed", "closed"} or time.monotonic() > deadline:
                raise ConnectionError("音频传输未连接；请检查网络、固件和设备占用")
            await asyncio.sleep(0.05)

    async def _monitor(self, peer):
        while not self.closing:
            await asyncio.sleep(0.1)
            if peer.connectionState != "connected" or peer.iceConnectionState in {"failed", "disconnected", "closed"}:
                if not self.closing:
                    self.connected = False
                    self.failed("transport_disconnected")
                return

    async def _go2(self, settings):
        # Import the driver before using aiortc: upstream compatibility setup.
        try:
            from unitree_webrtc_connect import UnitreeWebRTCConnection, WebRTCConnectionMethod
            from unitree_webrtc_connect.unitree_auth import send_sdp_to_local_peer
        except ImportError as exc:
            raise RuntimeError("请先安装 requirements-go2.txt 中的机器狗驱动依赖") from exc
        key = None
        if settings.get("key_file"):
            key = Path(settings["key_file"]).expanduser().read_text(encoding="utf-8-sig").strip()
            if not re.fullmatch(r"[a-fA-F0-9]{32}", key):
                raise ValueError("设备密钥文件须包含 32 位十六进制字符")
        mode, peer_ip = connection_profile(settings.get("network", "ap"), settings.get("ip", ""))
        emit = self.emit

        class NonBlockingConnection(UnitreeWebRTCConnection):
            async def get_answer_from_local_peer(self, pc, ip):
                # Upstream uses synchronous HTTP here; move only that call to a
                # worker so the stop button and UI remain responsive while connecting.
                # Go2 may select an unreachable VPN/Wi-Fi candidate on hosts
                # with several interfaces. Keep both sides on the actual LAN.
                pin_route = not ipaddress.IPv4Address(ip).is_loopback
                local = routed_local_ipv4(ip) if pin_route else None
                offer_sdp = (pin_sdp_to_ipv4(pc.localDescription.sdp, local)
                             if pin_route else pc.localDescription.sdp)
                if pin_route:
                    emit("network_route_selected", local_ip=local, peer_ip=ip)
                payload = {"id": "" if mode == "ap" else "STA_localNetwork",
                           "sdp": offer_sdp,
                           "type": pc.localDescription.type, "token": self.token}
                response = await asyncio.to_thread(send_sdp_to_local_peer, ip,
                    json.dumps(payload), aes_128_key=self.aes_128_key)
                if response and pin_route:
                    answer = json.loads(response)
                    if answer.get("sdp") != "reject":
                        answer["sdp"] = pin_sdp_to_ipv4(answer["sdp"], ip)
                    response = json.dumps(answer)
                return response

        method = WebRTCConnectionMethod.LocalAP if mode == "ap" else WebRTCConnectionMethod.LocalSTA
        self.conn = NonBlockingConnection(method, ip=peer_ip, aes_128_key=key)
        await asyncio.wait_for(self.conn.connect(), timeout=35)
        await self._wait_connected(self.conn.pc)
        track = make_track(self.sources["dog"])
        self.tracks.append(track)
        # Reuse the sendrecv audio transceiver negotiated by the fixed driver.
        sender = next((t.sender for t in self.conn.pc.getTransceivers()
                       if t.kind == "audio" and t.currentDirection in {"sendrecv", "sendonly"}), None)
        if sender is None:
            raise RuntimeError("固件未协商可发送的音轨")
        sender.replaceTrack(track)
        if settings.get("megaphone", False):
            from unitree_webrtc_connect.webrtc_audiohub import WebRTCAudioHub
            self.hub = WebRTCAudioHub(self.conn)
            # Attempt cleanup even when the reply times out after robot execution.
            self.megaphone = True
            await asyncio.wait_for(self.hub.enter_megaphone(), timeout=5)
        self.tasks.append(asyncio.create_task(self._monitor(self.conn.pc)))

    async def _local(self):
        import sounddevice as sd
        # A dedicated, low-latency PCM stream also supports an external USB speaker.
        self.output = await asyncio.to_thread(sd.RawOutputStream, samplerate=RATE,
            channels=1, dtype="int16", blocksize=SAMPLES, latency="low")
        await asyncio.to_thread(self.output.start)
        self.local_ready = True

        async def pump():
            try:
                while True:
                    # Local mode is a speaker rehearsal, including the dog phase.
                    target = self.selected() if self.mode == "local" else "local"
                    pcm = self.sources[target].render()
                    underflow = await asyncio.to_thread(self.output.write, pcm)
                    if underflow:
                        self.emit("local_output_underflow")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.local_ready = False
                self.failed("local_output_failed", error_type=type(exc).__name__)
        self.tasks.append(asyncio.create_task(pump()))

    async def close(self):
        self.closing, self.connected, self.local_ready = True, False, False
        self.volume = None
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks.clear()
        for track in self.tracks:
            track.stop()
        self.tracks.clear()
        if self.output:
            with contextlib.suppress(Exception):
                await asyncio.to_thread(self.output.abort)
                await asyncio.to_thread(self.output.close)
            self.output = None
        if self.megaphone and self.hub:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.hub.exit_megaphone(), timeout=3)
            self.megaphone = False
        if self.conn:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.conn.disconnect(), timeout=5)
            self.conn = self.hub = None
        await asyncio.gather(*(pc.close() for pc in self.peers), return_exceptions=True)
        self.peers.clear()
