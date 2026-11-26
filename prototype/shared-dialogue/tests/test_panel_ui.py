"""The control panel is the only page: unique controls, its own assets, the participant view."""
import re
import tempfile
from pathlib import Path

from aiohttp.test_utils import AioHTTPTestCase, TestClient, TestServer

from woz.providers import ProviderSettings
from woz.workshop import WorkshopController
from woz.workshop_server import create_workshop_app
from test_workshop import FakeProvider, FakeSpeech

STATIC = Path(__file__).resolve().parents[1] / "static"


def ids(name):
    return re.findall(r'\bid="([^"]+)"', (STATIC / name).read_text(encoding="utf-8"))


class PanelPageTests(AioHTTPTestCase):
    async def get_application(self):
        self.tmp = tempfile.TemporaryDirectory()
        settings = ProviderSettings(Path(self.tmp.name) / "private.json")
        controller = WorkshopController(self.tmp.name, FakeProvider(), FakeSpeech(self.tmp.name))
        return create_workshop_app(STATIC.parent, "test-token", self.tmp.name, controller, settings)

    async def tearDownAsync(self):
        await super().tearDownAsync()
        self.tmp.cleanup()

    def test_every_control_id_is_unique(self):
        new = ids("workshop.html")
        self.assertEqual(len(new), len(set(new)), "duplicate ids")
        self.assertFalse((STATIC / "workshop-classic.html").exists())

    def test_realtime_context_is_collapsed_and_read_only(self):
        panel = (STATIC / "workshop.html").read_text(encoding="utf-8")
        disclosure = re.search(r'<details\b([^>]*\bid="motion_context"[^>]*)>(.*?)</details>', panel, re.S)
        self.assertIsNotNone(disclosure)
        self.assertNotRegex(disclosure[1], r'\bopen\b')
        self.assertIn('<span id="motion_context_title" class="dock-fold-title">动作上下文</span>', disclosure[2])
        self.assertIn('id="motion_context_last"', disclosure[2])
        self.assertIn('id="motion_context_agent"', disclosure[2])
        self.assertNotRegex(disclosure[2], r'<(?:button|select|input)\b')
        opts_fold = re.search(r'<details\b([^>]*\bid="live_opts_fold"[^>]*)>(.*?)</details>', panel, re.S)
        self.assertIsNotNone(opts_fold)
        self.assertNotRegex(opts_fold[1], r'\bopen\b')
        self.assertIn('id="live_opts_summary"', opts_fold[2])

    def test_motion_control_is_one_tab_with_an_agent_woz_switch(self):
        panel = (STATIC / "workshop.html").read_text(encoding="utf-8")
        self.assertNotIn('data-tab="motion"', panel)
        console = re.search(r'<section\b[^>]*\bid="panel_console"[^>]*>(.*?)</section>', panel, re.S)[1]
        for needed in ('data-control="agent"', 'data-control="woz"', 'id="woz_fold"', 'id="motion_panel"'):
            self.assertIn(needed, console)
        chat = re.search(r'<section\b[^>]*\bid="panel_chat"[^>]*>(.*?)</section>', panel, re.S)[1]
        self.assertNotIn('id="woz_fold"', chat)
        self.assertRegex(chat, r'<div class="linked-control" hidden>')
        self.assertNotRegex(chat, r'id="dialogue_link" checked')
        self.assertNotRegex(panel, r'\bstyle=|<script>(?!</script>)')

    def test_voice_fields_are_dropdowns_with_official_options(self):
        panel = (STATIC / "workshop.html").read_text(encoding="utf-8")
        tts = re.search(r'<select\b[^>]*\bid="qwen_tts_voice"[^>]*>(.*?)</select>', panel, re.S)
        rt = re.search(r'<select\b[^>]*\bid="realtime_voice"[^>]*>(.*?)</select>', panel, re.S)
        self.assertIsNotNone(tts)
        self.assertIsNotNone(rt)
        for voice in ("Cherry", "Serena", "Ethan", "Maia", "Kai", "Katerina", "Kiki", "Rocky"):
            self.assertIn(f'value="{voice}"', tts[1])
        for voice in ("", "Momo", "Cici", "Qiao", "Cindy", "Tina", "Liora Mira", "Mia", "Evan", "Raymond", "Zane", "Katerina", "Bella", "Vivian", "Cherry"):
            self.assertIn(f'value="{voice}"', rt[1])
        rt_values = re.findall(r'value="([^"]*)"', rt[1])
        self.assertEqual(len(rt_values), len(set(rt_values)), "duplicate realtime voice options")
        opts = re.search(r'<div\b[^>]*class="live-opts"[^>]*>(.*?)</div>', panel, re.S)
        self.assertIsNotNone(opts)
        for control in ('id="live_vad_type"', 'id="live_threshold"', 'id="live_noise_gate"'):
            self.assertIn(control, opts[1])

    async def test_pages_and_assets_are_served(self):
        for path in ("/", "/static/panel.css", "/static/ui.js", "/static/stage.js", "/static/voicewave.js", "/static/chevron.svg", "/static/live.js", "/static/live-worklet.js",
                     "/static/controller.js", "/static/three.module.min.js", "/static/three.core.min.js"):
            response = await self.client.get(path)
            self.assertEqual(response.status, 200, path)
        self.assertEqual((await self.client.get("/static/three.LICENSE.txt")).status, 404)
        self.assertEqual((await self.client.get("/static/../woz/memory.py")).status, 404)
        for retired in ("/static/workshop.css", "/static/design-studio.html", "/static/design-studio.js"):
            self.assertEqual((await self.client.get(retired)).status, 404, retired)

    async def test_launch_url_is_the_panel_and_old_addresses_redirect(self):
        index = await self.client.get("/")
        self.assertIn('id="live_call"', await index.text())
        for old in ("/classic", "/panel"):
            response = await self.client.get(old, allow_redirects=False)
            self.assertEqual(response.status, 302, old)
            self.assertEqual(response.headers["Location"], "/", old)

    async def test_old_mac_panel_flag_is_harmless(self):
        app = create_workshop_app(STATIC.parent, "test-token", self.tmp.name, mac_panel=False)
        async with TestClient(TestServer(app)) as client:
            index = await client.get("/")
            self.assertIn('id="live_call"', await index.text())


class ParticipantViewTests(AioHTTPTestCase):
    """The workshop's participant view: conversation, studio and library; the rest stays with researchers."""

    async def get_application(self):
        self.tmp = tempfile.TemporaryDirectory()
        settings = ProviderSettings(Path(self.tmp.name) / "private.json")
        controller = WorkshopController(self.tmp.name, FakeProvider(), FakeSpeech(self.tmp.name))
        return create_workshop_app(STATIC.parent, "test-token", self.tmp.name, controller, settings)

    async def tearDownAsync(self):
        await super().tearDownAsync()
        self.tmp.cleanup()

    def test_participants_see_only_the_conversation_the_studio_and_the_library(self):
        panel = (STATIC / "workshop.html").read_text(encoding="utf-8")
        menu_items = re.findall(r'<button[^>]*role="menuitem"[^>]*?data-tab="([a-z]+)"([^>]*)>', panel)
        self.assertEqual({name for name, _ in menu_items}, {"studio", "library", "console", "settings"})
        self.assertNotIn('data-audience-choice', panel)
        self.assertNotIn('id="studio_preview_reachy"', panel)
        self.assertNotIn('id="studio_preview_go2"', panel)
        self.assertIn('id="stage_preview_tag"', panel)
        self.assertIn('id="nav_menu_popover"', panel)
        self.assertIn('id="panel_chat"', panel)
        self.assertNotRegex(panel, r'<section[^>]*id="panel_studio"[^>]*\bhidden\b')
        for block in ("settings_devices", "settings_model", "settings_log"):
            self.assertIn('id="%s"' % block, panel)
        console = re.search(r'<section\b[^>]*\bid="panel_console"[^>]*>(.*?)\n    </section>', panel, re.S)[1]
        self.assertIn('id="sequence_fold"', console)
        for mode_id in ("reachy_output_mode", "go2_output_mode"):
            self.assertIn(f'id="{mode_id}"', panel)
        self.assertNotIn('design-studio.html', panel)  # the demo is integrated, not linked

    def test_workbench_never_uses_native_dialogs(self):
        # Embedded browsers (the Claude app's pane, kiosk set-ups) block confirm/prompt and answer "cancel":
        # that silently blocked the researcher switch and every later save. Use askConfirm / askText.
        native = re.compile(r"(?<![\w.$])(?:window\.)?(?:confirm|prompt|alert)\s*\(")
        checked = []
        for path in sorted(STATIC.glob("*.js")):
            if path.name.startswith("three.") or path.name == "design-studio.js":
                continue  # vendored library / the original demo kept for reference (not served)
            self.assertIsNone(native.search(path.read_text(encoding="utf-8")), path.name)
            checked.append(path.name)
        self.assertTrue({"workshop.js", "ui.js", "studio.js"} <= set(checked))

    async def test_studio_assets_are_served(self):
        for path in ("/static/action-library.js", "/static/studio.js", "/static/studio.css"):
            self.assertEqual((await self.client.get(path)).status, 200, path)
        panel = (STATIC / "workshop.html").read_text(encoding="utf-8")
        for marker in ('id="action_library_dialog"', 'data-open-library="reachy"', 'data-open-library="go2"',
                       'id="agent_mode_bar"', 'data-agent-mode="agent"', 'data-library-agent-filter="agent_blocked"',
                       'id="agent_autonomy_strip"', 'data-autonomy-level="proactive"',
                       'id="agent_proactive_seconds"', 'id="studio_moment"'):
            self.assertIn(marker, panel)
