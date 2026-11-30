"""phone-wake: turn the panel on with KEYCODE_WAKEUP and verify both dumps.

The power key is a toggle on this device, so a retry with it can turn the
panel back off. Only KEYCODE_WAKEUP is used, and the wait loop runs on the
phone: one adb round trip, no host-side sleeping, and the success test is the
same pair of markers `phone-state` trusts (display ON *and* wakefulness Awake).
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from . import __version__
from .adb import Adb, AdbError, SelectionError, choose, describe, parse_devices
from .state import collect

# Echoes ON only when both dumps agree. The loop is deliberately on the device:
# each host sleep would be a second adb process and a place for timing to drift.
# Both dumps are piped straight into grep: `dumpsys display` alone can be larger
# than one argument may be, and `printf '%s' "$dump"` fails with "Argument list
# too long" once it is.
WAKE_SCRIPT = r"""
for i in 1 2 3 4 5 6 7 8 9 10; do
  input keyevent KEYCODE_WAKEUP >/dev/null 2>&1
  if dumpsys display 2>/dev/null |
       grep -Eq '^[[:space:]]*Display State[[:space:]]*=[[:space:]]*ON' &&
     dumpsys power 2>/dev/null |
       grep -Eq '^[[:space:]]*mWakefulness[[:space:]]*=[[:space:]]*Awake'; then
    echo ON
    exit 0
  fi
  sleep 0.2
done
echo OFF
exit 0
"""


def run_wake(adb: Adb, serial: str) -> bool:
    """Send KEYCODE_WAKEUP and wait on the device for both markers."""
    output = adb.shell_script(serial, WAKE_SCRIPT)
    return any(line.strip() == "ON" for line in output.splitlines())


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="phone-wake",
        description=(
            "Turn the phone's panel on with KEYCODE_WAKEUP and verify that "
            "dumpsys display and dumpsys power agree. Safe to repeat: an "
            "already-on panel is success and no key is sent."
        ),
        allow_abbrev=False,
    )
    parser.add_argument(
        "--serial",
        metavar="SERIAL",
        help="adb serial to use (default: $ANDROID_SERIAL, else the only attached phone)",
    )
    parser.add_argument(
        "--adb",
        metavar="PATH",
        default="adb",
        help="adb executable to run (default: adb)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="print one JSON object instead of human text",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="log the states and decisions on stderr (never the PIN)",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    return parser


def _emit(serial: str, screen: str, action: str, as_json: bool) -> None:
    if as_json:
        print(
            json.dumps(
                {"serial": serial, "screen": screen, "action": action},
                separators=(",", ":"),
            )
        )
        return
    if action == "already":
        message = f"phone-wake: {serial} screen on (already on)"
    elif action == "woke":
        message = f"phone-wake: {serial} screen on"
    else:
        message = f"phone-wake: {serial} screen {screen}: the panel did not turn on"
    print(message, file=sys.stderr if action == "failed" else sys.stdout)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    adb = Adb(args.adb)
    requested = args.serial or os.environ.get("ANDROID_SERIAL") or None
    try:
        device = choose(parse_devices(adb.devices()), requested)
    except AdbError as exc:
        print(f"phone-wake: {exc}", file=sys.stderr)
        return 3
    except SelectionError as exc:
        print(f"phone-wake: {exc}", file=sys.stderr)
        print(describe(exc.devices), file=sys.stderr)
        return 3

    try:
        state = collect(adb, device)
        if args.verbose:
            print(
                f"phone-wake: {device.serial} screen={state['screen']}",
                file=sys.stderr,
            )
        if state["screen"] == "on":
            _emit(device.serial, "on", "already", args.json)
            return 0

        woken = run_wake(adb, device.serial)
        if args.verbose:
            print(f"phone-wake: KEYCODE_WAKEUP verified={woken}", file=sys.stderr)
        if woken:
            _emit(device.serial, "on", "woke", args.json)
            return 0
        _emit(device.serial, str(state["screen"]), "failed", args.json)
        return 1
    except AdbError as exc:
        print(f"phone-wake: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
