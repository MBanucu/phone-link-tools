"""End-to-end tests for phone-wake against the fake adb.

No adb, no Android SDK and no phone: the fake rewrites its own display and
power fixtures when KEYCODE_WAKEUP arrives, exactly like a panel that turns on.
"""

from __future__ import annotations

import json
import unittest

from phone_tools import __version__
from phone_tools.wake import build_parser
from test.harness import ROOT, PhoneStateCase


class WakeTests(PhoneStateCase):
    def test_already_on_is_success_and_sends_no_key(self) -> None:
        result = self.run_wake("--json")
        self.assertEqual(result.code, 0, result.stderr)
        self.assertEqual(
            json.loads(result.stdout),
            {"serial": "R58M12345AB", "screen": "on", "action": "already"},
        )
        self.assertFalse(
            any("KEYCODE_WAKEUP" in argument for call in result.calls for argument in call)
        )

    def test_screen_off_is_woken_with_wakeup_only(self) -> None:
        self.fixture("screen_off")
        result = self.run_wake("--json")
        self.assertEqual(result.code, 0, result.stderr)
        self.assertEqual(
            json.loads(result.stdout),
            {"serial": "R58M12345AB", "screen": "on", "action": "woke"},
        )
        wake_calls = [
            call
            for call in result.calls
            if any("KEYCODE_WAKEUP" in argument for argument in call)
        ]
        self.assertEqual(len(wake_calls), 1)
        self.assertIn("KEYCODE_WAKEUP", " ".join(wake_calls[0]))

    def test_panel_that_stays_off_exits_1(self) -> None:
        self.fixture("wake_fail")
        result = self.run_wake("--json")
        self.assertEqual(result.code, 1)
        self.assertEqual(
            json.loads(result.stdout),
            {"serial": "R58M12345AB", "screen": "off", "action": "failed"},
        )
        self.assertEqual(result.stderr, "")

    def test_human_output_names_the_screen(self) -> None:
        self.fixture("screen_off")
        result = self.run_wake()
        self.assertEqual(result.code, 0, result.stderr)
        self.assertEqual(result.stdout, "phone-wake: R58M12345AB screen on\n")
        self.assertEqual(result.stderr, "")

    def test_human_failure_goes_to_stderr(self) -> None:
        self.fixture("wake_fail")
        result = self.run_wake()
        self.assertEqual(result.code, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("the panel did not turn on", result.stderr)

    def test_no_device_exits_3(self) -> None:
        self.fixture("no_device")
        result = self.run_wake("--json")
        self.assertEqual(result.code, 3)
        self.assertEqual(result.stdout, "")
        self.assertIn("no adb device is attached and ready", result.stderr)
        self.assertEqual(result.calls and result.calls[0], ["devices", "-l"])

    def test_ambiguous_devices_exit_3(self) -> None:
        self.fixture("two_devices")
        result = self.run_wake()
        self.assertEqual(result.code, 3)
        self.assertEqual(result.stdout, "")
        self.assertIn("2 different devices", result.stderr)
        self.assertIn("R58M12345AB", result.stderr)
        self.assertIn("192.168.1.50:5555", result.stderr)

    def test_verbose_logs_states(self) -> None:
        self.fixture("screen_off")
        result = self.run_wake("--json", "--verbose")
        self.assertEqual(result.code, 0, result.stderr)
        self.assertIn("screen=off", result.stderr)
        self.assertIn("KEYCODE_WAKEUP verified=True", result.stderr)


class WakeContractTests(PhoneStateCase):
    def test_package_source_never_mentions_the_power_key(self) -> None:
        offenders = [
            str(path.relative_to(ROOT))
            for path in (ROOT / "phone_tools").rglob("*.py")
            if "KEYCODE_POWER" in path.read_text(encoding="utf-8")
        ]
        self.assertEqual(offenders, [])

    def test_only_keycode_wakeup_is_used(self) -> None:
        text = (ROOT / "phone_tools" / "wake.py").read_text(encoding="utf-8")
        self.assertIn("KEYCODE_WAKEUP", text)
        self.assertNotIn("KEYCODE_POWER", text)

    def test_version_comes_from_the_package(self) -> None:
        result = self.run_wake("--version")
        self.assertEqual(result.code, 0)
        self.assertEqual(result.stdout, f"phone-wake {__version__}\n")
        self.assertEqual(result.stderr, "")

    def test_help_lists_options_and_no_pin_option(self) -> None:
        result = self.run_wake("--help")
        self.assertEqual(result.code, 0)
        for option in ("--serial", "--adb", "--json", "--verbose", "--version"):
            self.assertIn(option, result.stdout)
        self.assertNotIn("--pin", result.stdout)
        self.assertNotIn("--pin", build_parser()._option_string_actions)

    def test_pyproject_wires_the_wake_script(self) -> None:
        text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('phone-wake = "phone_tools.wake:main"', text)


if __name__ == "__main__":
    unittest.main()
