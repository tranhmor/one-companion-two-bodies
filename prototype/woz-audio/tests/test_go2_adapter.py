"""Exercise the installed real driver against a local media peer.

Only LAN signaling and robot data-channel validation are substituted. This does
not validate robot authentication, firmware, AudioHub, or a physical speaker.
"""
import asyncio
import contextlib
import io
import json
import unittest
from unittest.mock import AsyncMock, patch

from woz.audio import PCMSource, test_tone
from woz.transport import Transport


class Go2AdapterIntegration(unittest.IsolatedAsyncioTestCase):
    async def test_real_driver_negotiated_sender_receives_repeated_pcm(self):
        try:
            from unitree_webrtc_connect.webrtc_datachannel import WebRTCDataChannel
        except ImportError:
            self.skipTest("Optional Go2 driver not installed")
        from aiortc import RTCPeerConnection, RTCSessionDescription, RTCConfiguration
        import av
        from array import array
        loop = asyncio.get_running_loop()
        peer = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        decoded = {"nonzero": 0}
        reader = None

        @peer.on("track")
        def on_track(track):
            nonlocal reader
            if track.kind != "audio":
                return
            async def receive():
                resampler = av.AudioResampler(format="s16", layout="mono", rate=48000)
                try:
                    while True:
                        frame = await track.recv()
                        for out in resampler.resample(frame):
                            peak = max(abs(x) for x in array("h", bytes(out.planes[0])[:out.samples*2]))
                            if peak > 30:
                                decoded["nonzero"] += 1
                except Exception:
                    pass
            reader = asyncio.create_task(receive())

        async def answer(payload):
            await peer.setRemoteDescription(RTCSessionDescription(payload["sdp"], "offer"))
            await peer.setLocalDescription(await peer.createAnswer())
            return json.dumps({"type": peer.localDescription.type, "sdp": peer.localDescription.sdp})

        def signal(ip, sdp, aes_128_key=None):
            self.assertEqual(ip, "127.0.0.1")
            return asyncio.run_coroutine_threadsafe(answer(json.loads(sdp)), loop).result(timeout=8)

        events = []
        sources = {name: PCMSource(lambda event, **kw: events.append(event)) for name in ("local", "dog")}
        transport = Transport(sources, lambda: "dog", lambda *a, **k: None,
                              lambda *a, **k: None)
        try:
            with patch("unitree_webrtc_connect.unitree_auth.send_sdp_to_local_peer", side_effect=signal), \
                 patch.object(WebRTCDataChannel, "wait_datachannel_open", new=AsyncMock()), \
                 patch.object(transport, "_local", new=AsyncMock()), \
                 contextlib.redirect_stdout(io.StringIO()):
                await transport.connect({"mode":"go2", "network":"sta", "ip":"127.0.0.1"})
                self.assertTrue(transport.connected)
                conn = transport.conn
                sources["dog"].play(test_tone(), "first")
                for _ in range(120):
                    if decoded["nonzero"] >= 5:
                        break
                    await asyncio.sleep(0.025)
                self.assertGreaterEqual(decoded["nonzero"], 5)
                sources["dog"].stop()
                await asyncio.sleep(0.6)
                before = decoded["nonzero"]
                sources["dog"].play(test_tone(), "second")
                for _ in range(120):
                    if decoded["nonzero"] >= before + 5:
                        break
                    await asyncio.sleep(0.025)
                self.assertGreaterEqual(decoded["nonzero"], before + 5)
                self.assertIs(conn, transport.conn)
                await transport.close()
        finally:
            with contextlib.redirect_stdout(io.StringIO()):
                await transport.close()
            if reader:
                reader.cancel()
                await asyncio.gather(reader, return_exceptions=True)
            await peer.close()


if __name__ == "__main__":
    unittest.main()
