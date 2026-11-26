"""Verify the real launchers serve the separated apps without cloud or hardware."""
import json
from pathlib import Path
import queue
import re
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request

PROTOTYPE = Path(__file__).resolve().parents[2]


class EntryTests(unittest.TestCase):
    def launch(self, app, mode, api_path, workshop):
        with tempfile.TemporaryDirectory() as runtime:
            with socket.socket() as reservation:
                reservation.bind(("127.0.0.1", 0))
                port = reservation.getsockname()[1]
            command = [sys._base_executable, "-I", "-S", "-X", "utf8",
                       str(PROTOTYPE / app / "tools/windows_runtime.py"),
                       "--environment", sys.prefix, "--mode", mode, "--port", str(port),
                       "--data-dir", runtime, "--no-browser"]
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       text=True, encoding="utf-8",
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            lines = queue.Queue()
            def collect():
                for line in process.stdout:
                    lines.put(line)
            reader = threading.Thread(target=collect, daemon=True)
            reader.start()
            try:
                token = None
                for _ in range(8):
                    line = lines.get(timeout=15)
                    found = re.search(r"/#([A-Za-z0-9_-]+)", line)
                    if found:
                        token = found.group(1)
                        break
                self.assertIsNotNone(token, "Launcher did not return a local access URL")
                base = "http://127.0.0.1:" + str(port)
                # The startup callback prints before aiohttp starts accepting requests.
                import time
                for attempt in range(30):
                    try:
                        with urllib.request.urlopen(base + "/", timeout=2) as response:
                            page = response.read().decode("utf-8")
                        break
                    except OSError:
                        if attempt == 29:
                            raise
                        time.sleep(.05)
                request = urllib.request.Request(base + api_path, headers={"X-WOZ-Token": token})
                with urllib.request.urlopen(request, timeout=3) as response:
                    state = json.load(response)
                if workshop:
                    self.assertIn('id="output_mode"', page)
                    self.assertTrue(state["simulation"])
                    self.assertEqual(state["state"], "idle")
                    self.assertFalse(state["providers"]["deepseek_configured"])
                    self.assertTrue(all(not v["connected"] for v in state["devices"].values()))
                    with urllib.request.urlopen(base + "/static/recording.js", timeout=3) as response:
                        self.assertIn(b"WozRecording", response.read())
                else:
                    self.assertNotIn('id="output_mode"', page)
                    self.assertNotIn("providers", state)
            finally:
                process.terminate()
                process.wait(timeout=8)
                reader.join(timeout=2)
                process.stdout.close()
                process.stderr.close()

    def test_new_shared_dialogue_launcher_uses_its_own_assets(self):
        self.launch("shared-dialogue", "workshop", "/api/workshop/state", True)

    def test_old_workshop_command_still_routes_to_new_application(self):
        self.launch("woz-audio", "workshop", "/api/workshop/state", True)

    def test_legacy_launcher_still_serves_the_original_console(self):
        self.launch("woz-audio", "legacy", "/api/state", False)
