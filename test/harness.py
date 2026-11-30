"""Shared harness for the fake-adb suite.

Each test gets a private fixture directory copied from test/fixtures: the
_default case plus the files the case under test overrides. That keeps the
cases readable while every fixture stays a plain file the fake adb can serve.
No adb and no phone are involved.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
FAKE_ADB_DIR = ROOT / "test" / "fake_adb"
FIXTURES = ROOT / "test" / "fixtures"

# What the _default fixture must produce. Tests override one field at a time,
# which is what makes an accidental change to another field visible.
BASE_STATE: dict[str, object] = {
    "serial": "R58M12345AB",
    "transport": "usb",
    "screen": "on",
    "keyguard": "dismissed",
    "bouncer": "hidden",
    "lockout": "none",
    "stay_on": "usb",
    "pin_source": None,
}


def state(**overrides: object) -> dict[str, object]:
    merged = dict(BASE_STATE)
    merged.update(overrides)
    return merged


class Result(NamedTuple):
    code: int
    stdout: str
    stderr: str
    calls: list[list[str]]


class PhoneStateCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="phone-state-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.fixtures = self.tmp / "fixtures"
        shutil.copytree(FIXTURES / "_default", self.fixtures)
        self.log = self.tmp / "calls.log"

    def fixture(self, name: str) -> "PhoneStateCase":
        if name != "_default":
            shutil.copytree(FIXTURES / name, self.fixtures, dirs_exist_ok=True)
        return self

    def bare_path(self) -> str:
        """A PATH with python3 but deliberately without adb."""
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir(exist_ok=True)
        python = bin_dir / "python3"
        if not python.exists():
            python.symlink_to(sys.executable)
        return str(bin_dir)

    def env(self, **overrides: object) -> dict[str, str]:
        env = {
            key: value
            for key, value in os.environ.items()
            if key
            not in (
                "PHONE_PIN",
                "ANDROID_SERIAL",
                "PHONE_SECRETS",
                "FAKE_ADB_DIR",
                "FAKE_ADB_LOG",
                "PHONE_TOOLS_STATE",
                "PHONE_TOOLS_POLL_INTERVAL",
                "XDG_STATE_HOME",
                "PYTHONPATH",
                "PYTHONHOME",
            )
        }
        # No system PATH: only the fake adb and the python3 the fake's shebang
        # needs. If a test ever reaches for a real adb it is not there.
        env["PATH"] = f"{FAKE_ADB_DIR}{os.pathsep}{self.bare_path()}"
        env["FAKE_ADB_DIR"] = str(self.fixtures)
        env["FAKE_ADB_LOG"] = str(self.log)
        env["PHONE_SECRETS"] = str(self.tmp / "no-such-secrets")
        # The stay-on record is per test: a prepare in one case must never
        # make --restore succeed in another, and the developer's real record
        # is left alone.
        env["PHONE_TOOLS_STATE"] = str(self.tmp / "stay_on.json")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env.update({key: str(value) for key, value in overrides.items()})
        return env

    def run_module(
        self,
        module: str,
        *args: str,
        env: dict[str, str] | None = None,
        stdin: str | None = None,
    ) -> Result:
        proc = subprocess.run(
            [sys.executable, "-m", module, *args],
            cwd=ROOT,
            env=env if env is not None else self.env(),
            input=stdin,
            capture_output=True,
            text=True,
            timeout=60,
        )
        return Result(proc.returncode, proc.stdout, proc.stderr, self.calls())

    def run_state(self, *args: str, env: dict[str, str] | None = None) -> Result:
        return self.run_module("phone_tools.state", *args, env=env)

    def run_wake(self, *args: str, env: dict[str, str] | None = None) -> Result:
        return self.run_module("phone_tools.wake", *args, env=env)

    def run_unlock(self, *args: str, env: dict[str, str] | None = None) -> Result:
        return self.run_module("phone_tools.unlock", *args, env=env)

    def run_prepare(
        self,
        *args: str,
        env: dict[str, str] | None = None,
        stdin: str | None = None,
    ) -> Result:
        return self.run_module(
            "phone_tools.prepare", *args, env=env, stdin=stdin
        )

    def run_reboot(
        self,
        *args: str,
        env: dict[str, str] | None = None,
        stdin: str | None = None,
    ) -> Result:
        return self.run_module(
            "phone_tools.reboot", *args, env=env, stdin=stdin
        )

    def mutating_calls(self, result: Result) -> list[list[str]]:
        """adb calls that could change the phone, not just read its state."""
        markers = (
            "KEYCODE_WAKEUP",
            "svc power stayon",
            "settings put",
            "settings delete",
            "wm dismiss-keyguard",
            "input text",
            "reboot",
        )
        return [
            call
            for call in result.calls
            if any(marker in " ".join(call) for marker in markers)
        ]

    def write_fixture(self, name: str, text: str = "") -> None:
        (self.fixtures / name).write_text(text, encoding="utf-8")

    def pin(self, value: str) -> None:
        """Tell the fake keyguard which PIN is correct (never seen by argv)."""
        self.write_fixture("correct_pin.txt", f"{value}\n")

    def pin_entries(self, result: Result) -> list[list[str]]:
        """Every adb call whose script contains `input text`."""
        return [
            call
            for call in result.calls
            if any("input text" in argument for argument in call)
        ]

    def assert_pin_absent(self, pin: str, result: Result) -> None:
        """The PIN must never reach stdout, stderr or any recorded adb argv."""
        self.assertNotIn(pin, result.stdout)
        self.assertNotIn(pin, result.stderr)
        if self.log.exists():
            self.assertNotIn(pin, self.log.read_text(encoding="utf-8"))
        for call in result.calls:
            self.assertNotIn(pin, json.dumps(call))

    def calls(self) -> list[list[str]]:
        if not self.log.exists():
            return []
        return [
            json.loads(line)
            for line in self.log.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def assert_state(self, result: Result, expected: dict[str, object]) -> None:
        self.assertEqual(result.code, 0, f"stderr: {result.stderr}")
        self.assertEqual(
            result.stdout,
            json.dumps(expected, separators=(",", ":")) + "\n",
        )
        self.assertEqual(result.stderr, "")
