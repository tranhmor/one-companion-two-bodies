"""Go2 voice on a chosen computer speaker plus a WebRTC link to the dog for motion only.

The speaker (e.g. a Bluetooth speaker on the dog's back) plays the shared voice exactly as
``LocalSpeakerAudio`` does. The link is the same WebRTC connection the dog's own speaker
path uses, but nothing is ever played on it: it only carries the sport/gesture requests,
so one console controls Go2 voice and motion while the remote stays a backup.
"""
import contextlib
import ipaddress

from .body_audio import Go2Audio
from .local_speaker import LocalSpeakerAudio


def direct_lan(ip):
    """Local cards on the dog's own subnet: [(card, address, prefix)]. Read-only.

    A VPN/TUN default route can accept connections to any address, so only a card on
    the same subnet shows that the dog is really reachable on wire, hotspot or Wi-Fi.
    """
    import ifaddr
    target = ipaddress.IPv4Address(ip)
    found = []
    for adapter in ifaddr.get_adapters():
        for address in adapter.ips:
            if isinstance(address.ip, str):
                lan = ipaddress.IPv4Network((address.ip, address.network_prefix), strict=False)
                if target in lan and not lan.is_loopback and address.ip != ip:
                    found.append((adapter.nice_name, address.ip, address.network_prefix))
    return found


def lan_hint(network, ip):
    """A concrete next step when no local card shares the dog's subnet, else None."""
    try:
        if ipaddress.IPv4Address(ip).is_loopback or direct_lan(ip):
            return None
    except Exception:  # noqa: BLE001 - a hint must never break the error path
        return None
    steps = {"wired": "USB 网卡需手动设为 192.168.123.50／255.255.255.0（路由器留空）",
             "ap": "电脑需要先连上机器狗自己的 Wi-Fi 热点",
             "sta": "电脑和机器狗需连同一个允许设备互访的 Wi-Fi，并填狗在该网络里的 IP"}
    return "本机没有与 " + ip + " 同网段的网卡（可能只经由 VPN／TUN）：" + steps.get(network, "检查网络")


class Go2SpeakerWithLink:
    def __init__(self, emit, speaker_factory=LocalSpeakerAudio, link_factory=Go2Audio):
        self.emit = emit
        self.speaker = speaker_factory(emit)
        self.link = link_factory(self._link_event)
        self.link_settings = None

    # The realtime call and the router read these from every adapter.
    @property
    def source(self):
        return self.speaker.source

    @property
    def guard(self):
        return getattr(self.speaker, "guard", None)

    @property
    def output_device(self):
        return getattr(self.speaker, "output_device", None)

    @property
    def volume(self):
        return None  # Speaker volume lives on the speaker or in the Mac's sound settings.

    @property
    def transport(self):
        """The dog link used by MotionRunner for sport requests."""
        return self.link.transport if self.link.ready() else None

    def _link_event(self, event, **fields):
        # The link never plays audio; only its loss matters to the workbench.
        if event == "device_connection_lost":
            self.emit("device_connection_lost", reason="go2_motion_link_lost",
                      link_reason=fields.get("reason"))

    async def connect(self, settings):
        await self.speaker.connect(settings)
        try:
            await self.link.connect(settings)
        except BaseException:
            await self.speaker.close()
            raise
        self.link_settings = {"network": settings.get("network"), "ip": settings.get("ip")}
        self.emit("device_motion_link_ready", audio_path="speaker", **self.link_settings)

    def ready(self):
        return bool(self.speaker.ready() and self.link.ready())

    async def play(self, path, request):
        await self.speaker.play(path, request)

    async def stop(self):
        result = await self.speaker.stop()
        with contextlib.suppress(Exception):
            await self.link.stop()  # flushes its silent source; never sends motion
        return result

    async def volume_control(self, level=None):
        raise ValueError("本机音箱的音量请在音箱上或 Mac 的声音设置里调")

    async def close(self):
        try:
            await self.link.close()
        finally:
            await self.speaker.close()
