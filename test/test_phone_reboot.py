"""End-to-end tests for phone-reboot against the fake adb.

The fake `reboot` drops `sys.boot_completed` and the package manager answers
only after `pm_ready_after.txt` polls, so boot and PM readiness can be observed
independently. No phone, adb or Android SDK is involved.
"""

from __future__ import annotations

import json
import unittest

from phone_tools import __version__
from phone_tools.reboot import build_parser
from test.harness import ROOT, PhoneStateCase

PIN = "918273"


class RebootTests(PhoneStateCase):
    def test_without_yes_and_tty_changes_nothing(self) -> None:
        result = self.run_reboot(stdin="")
        self.assertEqual(result.code, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("--yes", result.stderr)
        self.assertEqual(result.calls, [])
        self.assertEqual(self.mutating_calls(result), [])

    def test_boot_flag_set_while_pm_is_not_ready_waits(self) -> None:
        self.write_fixture("reboot_boot_completed.txt", "1\n")
        self.write_fixture("pm_ready_after.txt", "2\n")
        result = self.run_reboot(
            "--yes",
            "--timeout",
            "5",
            "--json",
            env=self.env(PHONE_TOOLS_POLL_INTERVAL="0.01"),
        )
        self.assertEqual(result.code, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertTrue(payload["boot_completed"])
        self.assertTrue(payload["pm_ready"])
        pm_calls = [
            call for call in result.calls if "pm path android" in " ".join(call)
        ]
        self.assertGreaterEqual(len(pm_calls), 2)
        self.assertEqual(
            [call for call in result.calls if "svc power stayon" in " ".join(call)],
            [],
        )

    def test_timeout_exits_non_zero_with_the_last_state(self) -> None:
        self.write_fixture("reboot_boot_completed.txt", "0\n")
        result = self.run_reboot(
            "--yes",
            "--timeout",
            "0.05",
            "--json",
            env=self.env(PHONE_TOOLS_POLL_INTERVAL="0.01"),
        )
        self.assertEqual(result.code, 1)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["boot_completed"])
        self.assertIn("boot_completed", payload)
        self.assertIn("pm_ready", payload)

        human = self.run_reboot(
            "--yes",
            "--timeout",
            "0.05",
            env=self.env(PHONE_TOOLS_POLL_INTERVAL="0.01"),
        )
        self.assertEqual(human.code, 1)
        self.assertEqual(human.stdout, "")
        self.assertIn("sys.boot_completed=0", human.stderr)
        self.assertIn("pm_ready=", human.stderr)

    def test_yes_unlock_order_is_boot_then_pm_then_unlock(self) -> None:
        self.fixture("bouncer_visible")
        self.pin(PIN)
        self.write_fixture("reboot_boot_completed.txt", "1\n")
        result = self.run_reboot(
            "--yes",
            "--unlock",
            "--timeout",
            "5",
            "--json",
            env=self.env(PHONE_PIN=PIN, PHONE_TOOLS_POLL_INTERVAL="0.01"),
        )
        self.assertEqual(result.code, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["keyguard"], "dismissed")
        self.assertEqual(len(self.pin_entries(result)), 1)
        self.assert_pin_absent(PIN, result)

        reboot_at = next(
            index
            for index, call in enumerate(result.calls)
            if "reboot" in " ".join(call)
        )
        pm_at = max(
            index
            for index, call in enumerate(result.calls)
            if "pm path android" in " ".join(call)
        )
        dismiss_at = next(
            index
            for index, call in enumerate(result.calls)
            if "wm dismiss-keyguard" in " ".join(call)
        )
        pin_at = next(
            index
            for index, call in enumerate(result.calls)
            if any("input text" in argument for argument in call)
        )
        self.assertLess(reboot_at, pm_at)
        self.assertLess(pm_at, dismiss_at)
        self.assertLess(dismiss_at, pin_at)

    def test_stay_on_after_boot_is_recorded_and_restorable(self) -> None:
        self.write_fixture("reboot_boot_completed.txt", "1\n")
        self.write_fixture("stay_on.txt", "7\n")
        result = self.run_reboot(
            "--yes",
            "--stay-on",
            "usb",
            "--timeout",
            "5",
            "--json",
            env=self.env(PHONE_TOOLS_POLL_INTERVAL="0.01"),
        )
        self.assertEqual(result.code, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["stay_on"], "usb")
        self.assertEqual(
            (self.fixtures / "stay_on.txt").read_text(encoding="utf-8"), "2\n"
        )
        record = json.loads(
            (self.tmp / "stay_on.json").read_text(encoding="utf-8")
        )
        self.assertEqual(record["previous"], "7")
        self.assertTrue(record["applied"])

        restore = self.run_prepare("--restore")
        self.assertEqual(restore.code, 0, restore.stderr)
        self.assertEqual(
            (self.fixtures / "stay_on.txt").read_text(encoding="utf-8"), "7\n"
        )

    def test_a_tcp_serial_is_reconnected_while_waiting_for_boot(self) -> None:
        # The phone under test is attached over TCP only, and the reboot drops
        # the transport. adb does not reconnect it by itself, so the wait has
        # to do it; otherwise a phone that booted fine is reported missing.
        self.fixture("tcp_device")
        self.write_fixture("tcp_drops_after_reboot", "1\n")
        self.write_fixture("reboot_boot_completed.txt", "1\n")
        result = self.run_reboot(
            "--yes",
            "--serial",
            "192.0.2.9:5555",
            "--timeout",
            "5",
            "--json",
            env=self.env(PHONE_TOOLS_POLL_INTERVAL="0.01"),
        )
        self.assertEqual(result.code, 0, result.stderr)
        self.assertTrue(json.loads(result.stdout)["boot_completed"])
        reboot_at = next(
            index
            for index, call in enumerate(result.calls)
            if "reboot" in " ".join(call)
        )
        connect_at = next(
            index
            for index, call in enumerate(result.calls)
            if call[:1] == ["connect"]
        )
        self.assertLess(reboot_at, connect_at)
        self.assertIn(["connect", "192.0.2.9:5555"], result.calls)

    def test_a_usb_serial_is_not_reconnected(self) -> None:
        self.write_fixture("reboot_boot_completed.txt", "1\n")
        result = self.run_reboot(
            "--yes",
            "--timeout",
            "5",
            "--json",
            env=self.env(PHONE_TOOLS_POLL_INTERVAL="0.01"),
        )
        self.assertEqual(result.code, 0, result.stderr)
        self.assertEqual(
            [call for call in result.calls if call[:1] == ["connect"]], []
        )

    def test_missing_pin_with_unlock_does_not_reboot(self) -> None:
        result = self.run_reboot("--yes", "--unlock", stdin="")
        self.assertEqual(result.code, 5)
        self.assertEqual(result.stdout, "")
        self.assertIn("nothing was rebooted", result.stderr)
        self.assertEqual(self.mutating_calls(result), [])

    def test_no_device_exits_3(self) -> None:
        self.fixture("no_device")
        result = self.run_reboot("--yes")
        self.assertEqual(result.code, 3)
        self.assertEqual(result.stdout, "")
        self.assertIn("no adb device is attached and ready", result.stderr)


class RebootContractTests(PhoneStateCase):
    def test_timeout_must_be_positive(self) -> None:
        result = self.run_reboot("--yes", "--timeout", "0")
        self.assertEqual(result.code, 2)
        self.assertEqual(result.calls, [])

    def test_no_pin_option(self) -> None:
        self.assertNotIn("--pin", build_parser()._option_string_actions)
        help_result = self.run_reboot("--help")
        self.assertEqual(help_result.code, 0)
        for option in ("--yes", "--unlock", "--stay-on", "--timeout", "--json"):
            self.assertIn(option, help_result.stdout)
        self.assertNotIn("--pin ", help_result.stdout)

    def test_version_comes_from_the_package(self) -> None:
        result = self.run_reboot("--version")
        self.assertEqual(result.code, 0)
        self.assertEqual(result.stdout, f"phone-reboot {__version__}\n")
        self.assertEqual(result.stderr, "")

    def test_pyproject_wires_the_reboot_script(self) -> None:
        text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('phone-reboot = "phone_tools.reboot:main"', text)


if __name__ == "__main__":
    unittest.main()
