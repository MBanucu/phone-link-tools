"""phone-unlock: wake if needed, raise the bouncer, type the PIN once, verify.

The order is deliberate: resolving the device and PIN before touching anything
means a missing secret or an ambiguous transport changes nothing on the phone.
An already-dismissed keyguard is success and never opens the bouncer. A wrong
PIN is followed by another state read, so a lockout stops the run instead of
spending the remaining attempts. The PIN is fed to the on-device shell on
stdin; it never appears in an adb argv or in any output, verbose included.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from . import __version__
from .adb import Adb, AdbError, SelectionError, choose, describe, parse_devices
from .secrets import load_pin
from .state import collect
from .wake import run_wake

DEFAULT_ATTEMPTS = 2
MAX_ATTEMPTS = 5

# `read` consumes the PIN from stdin; the remote shell expands it, so the local
# adb argv only contains this script. No `input text <pin>` argv exists on the
# host, and the PIN is not part of the command string either.
PIN_SCRIPT = 'IFS= read -r p\ninput text "$p"\n'

# Runs on the phone so a slow keyguard dismissal costs no host sleeps. A dump
# without the marker is not a dismissal: unknown stays locked.
VERIFY_SCRIPT = r"""
for i in 1 2 3 4 5 6 7 8 9 10; do
  state=$(dumpsys activity service com.android.systemui 2>/dev/null)
  if printf '%s\n' "$state" | grep -Eq 'mIsKeyguardShowing[[:space:]]*[:=][[:space:]]*false'; then
    echo DISMISSED
    exit 0
  fi
  sleep 0.2
done
echo SHOWING
exit 0
"""


def _attempts(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not an integer") from None
    if value < 1:
        raise argparse.ArgumentTypeError("attempts must be at least 1")
    return min(value, MAX_ATTEMPTS)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="phone-unlock",
        description=(
            "Clear the keyguard with the PIN from $PHONE_PIN or a secrets "
            "file. An already-unlocked phone is left untouched, attempts are "
            "bounded and the lockout state is re-read after every wrong PIN. "
            "The PIN is never accepted on the command line."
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
        "--pin-file",
        metavar="PATH",
        help=(
            "secrets file with a PHONE_PIN= line "
            "(default: $PHONE_SECRETS, else /etc/nixos/phone-socks-secrets)"
        ),
    )
    parser.add_argument(
        "--attempts",
        type=_attempts,
        default=DEFAULT_ATTEMPTS,
        metavar="N",
        help=f"PIN entries to allow, capped at {MAX_ATTEMPTS} (default: {DEFAULT_ATTEMPTS})",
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


def _dismiss_keyguard(adb: Adb, serial: str) -> None:
    """Raise the PIN bouncer. Failures are left for the verification step."""
    adb.shell(serial, "wm", "dismiss-keyguard")


def _enter_pin(adb: Adb, serial: str, pin: str) -> None:
    """Type the PIN once without putting it in any argv."""
    adb.shell_script(serial, PIN_SCRIPT, stdin=f"{pin}\n")


def _wait_for_keyguard(adb: Adb, serial: str) -> None:
    """Poll on the device; the state read afterwards is the real verdict."""
    adb.shell_script(serial, VERIFY_SCRIPT)


def _log(verbose: bool, message: str) -> None:
    if verbose:
        print(f"phone-unlock: {message}", file=sys.stderr)


def _report(
    args: argparse.Namespace,
    serial: str,
    action: str,
    attempts: int,
    state: dict[str, object],
    pin_source: str,
    reason: str = "",
) -> None:
    if args.json:
        print(
            json.dumps(
                {
                    "serial": serial,
                    "action": action,
                    "attempts": attempts,
                    "screen": state["screen"],
                    "keyguard": state["keyguard"],
                    "bouncer": state["bouncer"],
                    "lockout": state["lockout"],
                    "pin_source": pin_source,
                },
                separators=(",", ":"),
            )
        )
        return

    if action == "already":
        message = f"phone-unlock: {serial} already unlocked"
    elif action == "unlocked":
        noun = "attempt" if attempts == 1 else "attempts"
        message = f"phone-unlock: {serial} unlocked after {attempts} {noun}"
    elif action == "lockout":
        message = (
            f"phone-unlock: {serial} locked out; refusing to type the PIN "
            f"(lockout {state['lockout']})"
        )
    else:
        noun = "attempt" if attempts == 1 else "attempts"
        message = f"phone-unlock: {serial} still locked after {attempts} {noun}"
        if reason:
            message = f"{message} ({reason})"

    if action in ("already", "unlocked"):
        print(message)
    else:
        print(message, file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    adb = Adb(args.adb)
    requested = args.serial or os.environ.get("ANDROID_SERIAL") or None
    try:
        device = choose(parse_devices(adb.devices()), requested)
    except AdbError as exc:
        print(f"phone-unlock: {exc}", file=sys.stderr)
        return 3
    except SelectionError as exc:
        print(f"phone-unlock: {exc}", file=sys.stderr)
        print(describe(exc.devices), file=sys.stderr)
        return 3

    pin, source, path = load_pin(pin_file=args.pin_file)
    if pin is None or source is None:
        print(
            "phone-unlock: no usable PIN: set $PHONE_PIN or add a "
            f"PHONE_PIN=<digits> line to {path} (or pass --pin-file PATH)",
            file=sys.stderr,
        )
        return 5

    try:
        state = collect(adb, device)
        _log(
            args.verbose,
            f"{device.serial} screen={state['screen']} "
            f"keyguard={state['keyguard']} bouncer={state['bouncer']} "
            f"lockout={state['lockout']} pin_source={source}",
        )

        if state["keyguard"] == "dismissed":
            _report(args, device.serial, "already", 0, state, source)
            return 0
        if state["lockout"] == "timer":
            _report(args, device.serial, "lockout", 0, state, source)
            return 4

        if state["screen"] != "on":
            _log(args.verbose, "panel is not on; sending KEYCODE_WAKEUP")
            woken = run_wake(adb, device.serial)
            state = collect(adb, device)
            _log(args.verbose, f"woke={woken} screen={state['screen']}")
            if not woken:
                _report(
                    args,
                    device.serial,
                    "locked",
                    0,
                    state,
                    source,
                    reason="could not wake the panel",
                )
                return 1

        attempts = 0
        while attempts < args.attempts:
            if state["keyguard"] == "dismissed":
                _report(args, device.serial, "already", attempts, state, source)
                return 0
            if state["lockout"] == "timer":
                _report(args, device.serial, "lockout", attempts, state, source)
                return 4

            attempts += 1
            _log(
                args.verbose,
                f"attempt {attempts}/{args.attempts}: raising the bouncer and "
                "typing the PIN once",
            )
            _dismiss_keyguard(adb, device.serial)
            _enter_pin(adb, device.serial, pin)
            _wait_for_keyguard(adb, device.serial)

            # Always re-read the state after an entry: it both verifies the
            # unlock and catches a lockout before the next PIN is spent.
            state = collect(adb, device)
            _log(
                args.verbose,
                f"after attempt {attempts}: keyguard={state['keyguard']} "
                f"bouncer={state['bouncer']} lockout={state['lockout']}",
            )
            if state["keyguard"] == "dismissed":
                _report(args, device.serial, "unlocked", attempts, state, source)
                return 0
            if state["lockout"] == "timer":
                _report(args, device.serial, "lockout", attempts, state, source)
                return 4

        _report(args, device.serial, "locked", attempts, state, source)
        return 1
    except AdbError as exc:
        print(f"phone-unlock: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
