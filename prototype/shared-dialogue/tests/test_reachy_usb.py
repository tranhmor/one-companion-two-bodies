import asyncio
import tempfile
import unittest
from unittest.mock import AsyncMock

from woz.reachy_usb import ReachyUSBAudio,select_reachy_output
from test_body_audio import audio_file


class FakeStream:
    def __init__(self,**kwargs):self.kwargs=kwargs;self.active=False;self.aborts=0
    def start(self):self.active=True
    def abort(self):self.active=False;self.aborts+=1
    def close(self):self.active=False

class FakeSD:
    devices=[{"name":"Computer speaker","max_output_channels":2,"hostapi":0},
             {"name":"Reachy Mini Audio","max_output_channels":2,"hostapi":1}]
    CallbackAbort=RuntimeError
    def query_devices(self):return self.devices
    def query_hostapis(self,index):return {"name":"Windows WASAPI" if index==1 else "MME"}
    def WasapiSettings(self,**kwargs):return kwargs
    def RawOutputStream(self,**kwargs):self.stream=FakeStream(**kwargs);return self.stream


class USBTests(unittest.IsolatedAsyncioTestCase):
    async def test_explicit_device_and_stereo_pcm_without_default_speaker(self):
        with tempfile.TemporaryDirectory() as folder:
            sd=FakeSD();events=[]
            adapter=ReachyUSBAudio(lambda event,**fields:events.append(event),sd)
            adapter.control.volume_control=AsyncMock(return_value=45)
            await adapter.connect({})
            self.assertEqual(sd.stream.kwargs["device"],1)
            self.assertTrue(sd.stream.kwargs["extra_settings"]["auto_convert"])
            await adapter.play(audio_file(folder),"one")
            block=bytearray(960*4)
            for _ in range(5):adapter._callback(block,960,None,None)
            await asyncio.sleep(0)
            self.assertIn("device_audio_source_completed",events)
            self.assertEqual(block[:4],b"\1\0\1\0")
            await adapter.stop();adapter._callback(block,960,None,None)
            self.assertEqual(block,bytearray(960*4));self.assertEqual(sd.stream.aborts,1)
            await adapter.close()

    async def test_absent_and_ambiguous_usb_devices_never_select_computer(self):
        sd=FakeSD();sd.devices=sd.devices[:1]
        with self.assertRaises(ValueError):select_reachy_output(sd)
        sd.devices=[{"name":"Reachy Mini Audio A","max_output_channels":2,"hostapi":1},
                    {"name":"Reachy Mini Audio B","max_output_channels":2,"hostapi":1}]
        with self.assertRaises(ValueError):select_reachy_output(sd)

    async def test_macos_core_audio_mono_card_is_used_as_mono(self):
        with tempfile.TemporaryDirectory() as folder:
            sd=FakeSD()
            sd.devices=[{"name":"MacBook Air扬声器","max_output_channels":2,"hostapi":0},
                        {"name":"Reachy Mini Audio","max_output_channels":1,"hostapi":0},
                        {"name":"Reachy Mini Audio","max_output_channels":0,"hostapi":0}]
            sd.query_hostapis=lambda index:{"name":"Core Audio"}
            self.assertEqual(select_reachy_output(sd),
                             {"index":1,"name":"Reachy Mini Audio","hostapi":"Core Audio","channels":1})
            adapter=ReachyUSBAudio(lambda *a,**k:None,sd)
            adapter.control.volume_control=AsyncMock(return_value=45)
            await adapter.connect({})
            self.assertEqual(sd.stream.kwargs["channels"],1)
            self.assertNotIn("extra_settings",sd.stream.kwargs)  # WASAPI-only option
            await adapter.play(audio_file(folder),"mono")
            block=bytearray(960*2);adapter._callback(block,960,None,None)
            self.assertEqual(block[:2],b"\1\0")
            await adapter.stop()
            adapter._callback(block,960,None,None)
            self.assertEqual(block,bytearray(960*2))
            self.assertEqual(sd.stream.aborts,0)
            self.assertTrue(adapter.ready())
            await adapter.play(audio_file(folder),"next")
            adapter._callback(block,960,None,None)
            self.assertEqual(block[:2],b"\1\0")
            await adapter.close()

    async def test_lost_usb_output_blocks_audio(self):
        with tempfile.TemporaryDirectory() as folder:
            sd=FakeSD();adapter=ReachyUSBAudio(lambda *a,**k:None,sd)
            adapter.control.volume_control=AsyncMock(return_value=45)
            await adapter.connect({});sd.stream.active=False
            with self.assertRaises(ValueError):await adapter.play(audio_file(folder),"stale")
            self.assertFalse(adapter.source.busy);await adapter.close()
