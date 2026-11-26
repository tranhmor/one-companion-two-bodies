import asyncio
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from woz.transport import Transport


def reply(body=None, code=0):
    return {"data": {"header": {"status": {"code": code}}, "data": json.dumps(body or {})}}


class VolumeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.t = Transport({}, lambda: "dog", lambda *a, **kw: None, lambda *a, **kw: None)
        self.rpc = AsyncMock()
        self.t.mode, self.t.connected = "go2", True
        self.t.conn = SimpleNamespace(datachannel=SimpleNamespace(pub_sub=SimpleNamespace(publish_request_new=self.rpc)))

    async def test_read_uses_only_vui_volume_api(self):
        self.rpc.return_value = reply({"volume": 7})
        self.assertEqual(await self.t.get_volume(), 7)
        self.rpc.assert_awaited_once_with("rt/api/vui/request", {"api_id": 1004, "parameter": "{}"})

    async def test_set_waits_for_actual_change_and_accepts_mute(self):
        self.rpc.side_effect = [reply(), reply({"volume": 7}), reply({"volume": 0})]
        self.assertEqual(await self.t.set_volume(0), 0)
        first = self.rpc.await_args_list[0]
        self.assertEqual(first.args[0], "rt/api/vui/request")
        self.assertEqual(first.args[1]["api_id"], 1003)
        self.assertEqual(json.loads(first.args[1]["parameter"]), {"volume": 0})
        self.assertEqual(self.rpc.await_count, 3)

    async def test_invalid_levels_never_send_a_command(self):
        for level in (-1, 11, 7.0, "7", None, True):
            with self.assertRaises(ValueError):
                await self.t.set_volume(level)
        self.rpc.assert_not_awaited()

    async def test_rejection_never_reports_requested_volume(self):
        self.t.volume = 5
        self.rpc.return_value = reply(code=100)
        with self.assertRaisesRegex(ValueError, "拒绝"):
            await self.t.set_volume(7)
        self.assertEqual(self.t.volume, 5)

    async def test_timeout_and_invalid_reply_clear_stale_reading(self):
        for response in ({}, reply({"volume": 20}), reply({"volume": True})):
            self.t.volume = 7
            self.rpc.return_value = response
            with self.assertRaises(ValueError):
                await self.t.get_volume()
            self.assertIsNone(self.t.volume)
        self.t.volume = 7
        self.rpc.side_effect = asyncio.TimeoutError()
        with self.assertRaises(ValueError):
            await self.t.get_volume()
        self.assertIsNone(self.t.volume)

    async def test_no_commands_when_disconnected_or_local(self):
        for mode, connected in (("go2", False), ("local", True)):
            self.t.mode, self.t.connected = mode, connected
            with self.assertRaises(ValueError):
                await self.t.get_volume()
        self.rpc.assert_not_awaited()
