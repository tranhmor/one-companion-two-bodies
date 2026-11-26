"""Connect only; no motion APIs or audio playback. Output sanitized ICE state."""
import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from woz.network import pin_sdp_to_ipv4, routed_local_ipv4


async def main(ip):
    from unitree_webrtc_connect import UnitreeWebRTCConnection, WebRTCConnectionMethod
    from unitree_webrtc_connect.unitree_auth import send_sdp_to_local_peer
    local = routed_local_ipv4(ip)
    print("ROUTE", local, "->", ip, flush=True)

    class WiredConnection(UnitreeWebRTCConnection):
        async def get_answer_from_local_peer(self, pc, peer):
            payload = {"id": "STA_localNetwork", "sdp": pin_sdp_to_ipv4(pc.localDescription.sdp, local),
                       "type": pc.localDescription.type, "token": self.token}
            response = await asyncio.to_thread(send_sdp_to_local_peer, peer,
                                               json.dumps(payload), aes_128_key=None)
            if response:
                data = json.loads(response)
                if data.get("sdp") != "reject":
                    data["sdp"] = pin_sdp_to_ipv4(data["sdp"], peer)
                response = json.dumps(data)
            return response

    conn = WiredConnection(WebRTCConnectionMethod.LocalSTA, ip=ip)
    try:
        await asyncio.wait_for(conn.connect(), 35)
        print("CONNECTED", conn.pc.connectionState, conn.pc.iceConnectionState, flush=True)
        print("DATA_CHANNEL", conn.datachannel.channel.readyState, flush=True)
        print("AUDIO", [(t.kind, t.currentDirection) for t in conn.pc.getTransceivers()], flush=True)
    except Exception as error:
        print("FAILED", type(error).__name__, flush=True)
        if conn.pc:
            print("STATE", conn.pc.connectionState, conn.pc.iceConnectionState, flush=True)
    finally:
        await conn.disconnect()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ip", required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.ERROR)
    asyncio.run(main(args.ip))
