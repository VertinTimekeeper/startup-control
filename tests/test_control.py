import importlib.util
import subprocess
import unittest
from pathlib import Path
from unittest import mock


APP = Path(__file__).resolve().parents[1] / "src" / "control.py"
SPEC = importlib.util.spec_from_file_location("startup_control", APP)
CONTROL = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CONTROL)


def completed(argv=None, returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(argv or [], returncode, stdout, stderr)


class BtmParserTests(unittest.TestCase):
    def test_parses_only_requested_user_section(self):
        output = """========================
 Records for UID 0 : SYSTEM
========================
 #1:
                 Name: System Item
                 Type: app (0x2)
          Disposition: [enabled, allowed, notified] (0xb)
           Identifier: 2.system
========================
 Records for UID 501 : USER
========================
 #2:
                 Name: Example
                 Type: app (0x2)
          Disposition: [disabled, allowed, not notified] (0x2)
           Identifier: 2.example
                  URL: /Applications/Example.app
"""
        records = CONTROL.parse_btm_records(output, 501)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["name"], "Example")
        self.assertEqual(records[0]["identifier"], "2.example")


class TogglePlanningTests(unittest.TestCase):
    def item(self, **changes):
        value = {
            "id": "launchd:gui/501:test.job",
            "domain": "gui/501",
            "label": "test.job",
            "plist": str(Path.home() / "Library/LaunchAgents/test.job.plist"),
            "loaded": True,
            "enabled": True,
            "needs_admin": False,
        }
        value.update(changes)
        return value

    def fake_inventory(self, item):
        return {
            "launchd": [item],
            "managed": [],
            "summary": {},
        }

    def test_disable_user_job_disables_then_boots_out(self):
        item = self.item()
        calls = []

        def fake_run(argv, timeout=15.0):
            calls.append(argv)
            return completed(argv)

        with mock.patch.object(CONTROL, "find_launchd_item", return_value=item), mock.patch.object(
            CONTROL, "run", side_effect=fake_run
        ), mock.patch.object(CONTROL, "inventory", return_value=self.fake_inventory(item)):
            result = CONTROL.toggle_item(item["id"], False)

        self.assertTrue(result["ok"])
        self.assertEqual(
            calls,
            [
                ["/bin/launchctl", "disable", "gui/501/test.job"],
                ["/bin/launchctl", "bootout", "gui/501/test.job"],
            ],
        )

    def test_enable_unloaded_user_job_bootstraps_exact_plist(self):
        item = self.item(loaded=False, enabled=False)
        calls = []

        def fake_run(argv, timeout=15.0):
            calls.append(argv)
            return completed(argv)

        with mock.patch.object(CONTROL, "find_launchd_item", return_value=item), mock.patch.object(
            CONTROL, "run", side_effect=fake_run
        ), mock.patch.object(CONTROL, "inventory", return_value=self.fake_inventory(item)):
            CONTROL.toggle_item(item["id"], True)

        self.assertEqual(calls[0], ["/bin/launchctl", "enable", "gui/501/test.job"])
        self.assertEqual(
            calls[1],
            ["/bin/launchctl", "bootstrap", "gui/501", item["plist"]],
        )

    def test_system_job_uses_one_elevated_command(self):
        item = self.item(
            id="launchd:system:test.daemon",
            domain="system",
            label="test.daemon",
            plist="/Library/LaunchDaemons/test.daemon.plist",
            needs_admin=True,
        )
        with mock.patch.object(CONTROL, "find_launchd_item", return_value=item), mock.patch.object(
            CONTROL, "elevated", return_value=completed()
        ) as elevated, mock.patch.object(CONTROL, "inventory", return_value=self.fake_inventory(item)):
            CONTROL.toggle_item(item["id"], False)

        command = elevated.call_args.args[0]
        self.assertIn("/bin/launchctl disable system/test.daemon", command)
        self.assertIn("/bin/launchctl bootout system/test.daemon", command)
        self.assertIn(" && ", command)

    def test_unknown_id_is_rejected(self):
        with mock.patch.object(CONTROL, "find_launchd_item", return_value=None):
            with self.assertRaisesRegex(ValueError, "没有找到"):
                CONTROL.toggle_item("launchd:gui/501:missing", False)


class StaticAssetTests(unittest.TestCase):
    def test_ui_has_no_inline_style_or_script(self):
        directory = APP.parent / "static"
        html = (directory / "index.html").read_text()
        javascript = (directory / "app.js").read_text()
        self.assertNotIn("style=", html)
        self.assertNotIn("<script>", html)
        self.assertNotIn("style=", javascript)


if __name__ == "__main__":
    unittest.main()
