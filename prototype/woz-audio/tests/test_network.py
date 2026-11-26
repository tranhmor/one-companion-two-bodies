import unittest
from types import SimpleNamespace
from unittest.mock import patch

from woz.network import pin_sdp_to_ipv4, routed_local_ipv4


class LocalRouteTests(unittest.TestCase):
    def test_attached_subnet_precedes_tunnel_default_route(self):
        adapters = [SimpleNamespace(ips=[SimpleNamespace(ip="198.18.0.1", network_prefix=30),
                                        SimpleNamespace(ip="192.168.123.50", network_prefix=24)])]
        with patch("ifaddr.get_adapters", return_value=adapters), patch("woz.network.socket.socket") as sock:
            self.assertEqual(routed_local_ipv4("192.168.123.161"), "192.168.123.50")
            sock.assert_not_called()

    def test_ambiguous_attached_subnet_requires_resolution(self):
        adapters = [SimpleNamespace(ips=[SimpleNamespace(ip="192.168.123.50", network_prefix=24),
                                        SimpleNamespace(ip="192.168.123.51", network_prefix=24)])]
        with patch("ifaddr.get_adapters", return_value=adapters):
            with self.assertRaises(ValueError):
                routed_local_ipv4("192.168.123.161")


class InterfaceSelectionTests(unittest.TestCase):
    def setUp(self):
        self.sdp = "\r\n".join([
            "v=0", "a=group:BUNDLE 0 1", "m=audio 5000 UDP/TLS/RTP/SAVPF 96",
            "c=IN IP4 198.18.0.1", "a=ice-ufrag:keep-user", "a=ice-pwd:keep-password",
            "a=fingerprint:sha-256 KEEP-FINGERPRINT", "a=sendrecv",
            "a=candidate:vpn 1 udp 2130706431 198.18.0.1 5000 typ host",
            "a=candidate:lan 1 udp 2130706431 192.168.123.50 6000 typ host",
            "a=end-of-candidates", "m=application 5001 UDP/DTLS/SCTP webrtc-datachannel",
            "c=IN IP4 198.18.0.1", "a=ice-ufrag:keep-user", "a=ice-pwd:keep-password",
            "a=candidate:vpn 1 udp 2130706431 198.18.0.1 5001 typ host",
            "a=candidate:lan 1 udp 2130706431 192.168.123.50 6001 typ host", ""])

    def test_all_media_use_selected_interface_and_its_own_ports(self):
        result = pin_sdp_to_ipv4(self.sdp, "192.168.123.50")
        self.assertNotIn("198.18.0.1", result)
        self.assertIn("m=audio 6000 UDP/TLS/RTP/SAVPF 96", result)
        self.assertIn("m=application 6001 UDP/DTLS/SCTP webrtc-datachannel", result)
        self.assertEqual(result.count("c=IN IP4 192.168.123.50"), 2)

    def test_authentication_certificate_and_direction_are_unchanged(self):
        result = pin_sdp_to_ipv4(self.sdp, "192.168.123.50")
        for prefix in ("a=ice-ufrag:", "a=ice-pwd:", "a=fingerprint:", "a=sendrecv"):
            original = [x for x in self.sdp.splitlines() if x.startswith(prefix)]
            filtered = [x for x in result.splitlines() if x.startswith(prefix)]
            self.assertEqual(original, filtered)

    def test_missing_interface_fails_instead_of_using_unintended_route(self):
        with self.assertRaises(ValueError):
            pin_sdp_to_ipv4(self.sdp, "192.168.123.99")

    def test_rejected_media_is_not_enabled(self):
        sdp = self.sdp + "m=video 0 UDP/TLS/RTP/SAVPF 101\r\na=inactive\r\n"
        result = pin_sdp_to_ipv4(sdp, "192.168.123.50")
        self.assertTrue(result.endswith("m=video 0 UDP/TLS/RTP/SAVPF 101\r\na=inactive\r\n"))
