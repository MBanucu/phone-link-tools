"""phone-reboot: reboot, wait for a usable device, then optionally prepare it.

`adb reboot` returns before Android is back. The wait is two independent
signals: `getprop sys.boot_completed` must be `1` *and* `pm path android` must
answer, because a boot that has not started the package manager is still
useless to a suite. The timeout reports the last state it saw instead of
pretending the device is ready.

After the wait, `--stay-on` applies the same recorded/restorable transaction as
`phone-prepare`, and `--unlock` runs the same bounded unlock exactly once.
Rebooting without `--yes` is refused on a non-interactive stdin before any adb
call is made.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from dataclasses import dataclass

from . import __version__
from .adb import (
    Adb,
    AdbError,
    Device,
    SelectionError,
    choose,
    describe,
    parse_devices,
)
from .secrets import load_pin
from .state import collect, resolve_pin_source
from .stayon import (
    MODES,
    StayOnError,
    begin,
    clear_record,
    record_path,
    undo,
)
from .unlock import DEFAULT_ATTEMPTS, _attempts, unlock

DEFAULT_TIMEOUT = 180.0
DEFAULT_POLL_INTERVAL = 0.5


@dataclass(frozen=True)
class WaitResult:
    booted: bool
    pm_ready: bool
    boot_raw: str
    seconds: float


def _positive_seconds(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number") from None
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("timeout must be greater than zero")
    return value


def _poll_interval() -> float:
    try:
        value = float(os.environ.get("PHONE_TOOLS_POLL_INTERVAL", ""))
    except ValueError:
        return DEFAULT_POLL_INTERVAL
    return value if value > 0 else DEFAULT_POLL_INTERVAL


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="phone-reboot",
        description=(
            "Reboot the selected phone, wait for sys.boot_completed=1 and a "
            "responsive package manager, then optionally apply stay-on and "
            "unlock once. Refuses to reboot without --yes on a non-TTY stdin."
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
        "--timeout",
        type=_positive_seconds,
        default=DEFAULT_TIMEOUT,
        metavar="SECONDS",
        help=f"seconds to wait for boot and the package manager (default: {DEFAULT_TIMEOUT:g})",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="reboot without asking (required when stdin is not a TTY)",
    )
    parser.add_argument(
        "--unlock",
        action="store_true",
        help="run the shared unlock once after boot",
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
        help=f"PIN entries to allow (default: {DEFAULT_ATTEMPTS})",
    )
    parser.add_argument(
        "--stay-on",
        nargs="?",
        const="usb",
        default="none",
        choices=MODES,
        metavar="MODE",
        help=(
            "apply a stay-on mode after boot: usb, ac, wireless, or none "
            "(default: none)"
        ),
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


def _log(verbose: bool, message: str) -> None:
    if verbose:
        print(f"phone-reboot: {message}", file=sys.stderr)


def _select(adb: Adb, requested: str | None) -> Device:
    return choose(parse_devices(adb.devices()), requested)


def _confirmed(args: argparse.Namespace) -> int | None:
    """Return a usage exit code when the reboot is not authorised.

    The non-TTY check happens before any adb call, so a suite that forgot
    `--yes` changes nothing at all, not even a device listing.
    """
    if args.yes:
        return None
    if not sys.stdin.isatty():
        print(
            "phone-reboot: refusing to reboot without --yes "
            "(stdin is not a TTY); nothing was changed",
            file=sys.stderr,
        )
        return 2
    try:
        answer = input("phone-reboot: reboot the selected phone? [y/N] ")
    except EOFError:
        answer = ""
    if answer.strip().lower() not in ("y", "yes"):
        print(
            "phone-reboot: reboot not confirmed; nothing was changed",
            file=sys.stderr,
        )
        return 2
    return None


def wait_for_boot(
    adb: Adb,
    serial: str,
    timeout: float,
    verbose: bool = False,
    poll_interval: float | None = None,
) -> WaitResult:
    interval = _poll_interval() if poll_interval is None else poll_interval
    start = time.monotonic()
    boot_raw = "unknown"
    last_boot: str | None = None
    last_pm: bool | None = None
    # A reboot drops a TCP transport and adb does not bring it back by itself;
    # USB is re-enumerated by the server. Without this the wait polls a dead
    # serial until the timeout and reports a phone that booted fine as missing.
    tcp = ":" in serial
    while True:
        if tcp and not adb.attached(serial):
            if adb.connect(serial):
                _log(verbose, f"reconnected {serial}")
        boot_raw = adb.shell(serial, "getprop", "sys.boot_completed").strip()
        if not boot_raw:
            boot_raw = "unknown"
        pm_text = adb.shell(serial, "pm", "path", "android").strip()
        pm_ready = pm_text.startswith("package:")
        elapsed = time.monotonic() - start
        if verbose and (boot_raw != last_boot or pm_ready != last_pm):
            _log(
                verbose,
                f"sys.boot_completed={boot_raw} pm_ready={pm_ready} "
                f"after {elapsed:.1f}s",
            )
            last_boot, last_pm = boot_raw, pm_ready
        if boot_raw == "1" and pm_ready:
            return WaitResult(True, True, boot_raw, elapsed)
        if elapsed >= timeout:
            return WaitResult(False, pm_ready, boot_raw, elapsed)
        time.sleep(min(interval, max(0.0, timeout - elapsed)))


def _payload(
    device: Device,
    state: dict[str, object],
    pin_source: str | None,
    wait: WaitResult,
) -> dict[str, object]:
    return {
        "serial": device.serial,
        "transport": device.transport,
        "boot_completed": wait.booted,
        "pm_ready": wait.pm_ready,
        "screen": state["screen"],
        "keyguard": state["keyguard"],
        "stay_on": state["stay_on"],
        "pin_source": pin_source,
    }


def _emit(
    args: argparse.Namespace,
    device: Device,
    state: dict[str, object],
    pin_source: str | None,
    wait: WaitResult,
    action: str,
) -> None:
    if args.json:
        print(
            json.dumps(
                _payload(device, state, pin_source, wait),
                separators=(",", ":"),
            )
        )
        return
    if action == "ready":
        print(
            f"phone-reboot: {device.serial} ready after {wait.seconds:.1f}s "
            f"screen={state['screen']} keyguard={state['keyguard']} "
            f"stay_on={state['stay_on']}"
        )
    elif action == "unlock-failed":
        print(
            f"phone-reboot: {device.serial} booted, but the keyguard is "
            f"{state['keyguard']} (lockout {state['lockout']})",
            file=sys.stderr,
        )
    else:
        print(
            f"phone-reboot: {device.serial} not ready after "
            f"{wait.seconds:.1f}s: sys.boot_completed={wait.boot_raw} "
            f"pm_ready={wait.pm_ready}",
            file=sys.stderr,
        )


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    adb = Adb(args.adb)
    requested = args.serial or os.environ.get("ANDROID_SERIAL") or None

    refusal = _confirmed(args)
    if refusal is not None:
        return refusal

    try:
        device = _select(adb, requested)
    except AdbError as exc:
        print(f"phone-reboot: {exc}", file=sys.stderr)
        return 3
    except SelectionError as exc:
        print(f"phone-reboot: {exc}", file=sys.stderr)
        print(describe(exc.devices), file=sys.stderr)
        return 3

    pin = source = None
    if args.unlock:
        pin, source, path = load_pin(pin_file=args.pin_file)
        if pin is None or source is None:
            print(
                "phone-reboot: no usable PIN: set $PHONE_PIN or add a "
                f"PHONE_PIN=<digits> line to {path} (or pass --pin-file PATH); "
                "nothing was rebooted",
                file=sys.stderr,
            )
            return 5

    serial = device.serial
    _log(args.verbose, f"rebooting {serial}")
    try:
        adb.run(["-s", serial, "reboot"])
    except AdbError as exc:
        print(f"phone-reboot: {exc}", file=sys.stderr)
        return 3

    try:
        wait = wait_for_boot(adb, serial, args.timeout, args.verbose)
    except AdbError as exc:
        print(f"phone-reboot: {exc}", file=sys.stderr)
        return 3

    if not wait.booted:
        try:
            state = collect(adb, device)
        except AdbError:
            state = {
                "screen": "unknown",
                "keyguard": "unknown",
                "stay_on": "unknown",
            }
        _emit(args, device, state, source or resolve_pin_source(), wait, "timeout")
        return 1

    record = record_path()
    try:
        previous, changed = begin(adb, serial, args.stay_on, record)
    except StayOnError as exc:
        print(f"phone-reboot: {exc}", file=sys.stderr)
        return 3
    except OSError as exc:
        print(
            f"phone-reboot: cannot write the stay-on record {record}: {exc}; "
            "refusing to change the setting",
            file=sys.stderr,
        )
        return 2
    except AdbError as exc:
        print(f"phone-reboot: {exc}", file=sys.stderr)
        return 3
    _log(args.verbose, f"previous stay_on_while_plugged_in={previous}")

    try:
        if args.unlock:
            outcome = unlock(
                adb, device, pin, source, args.attempts, args.verbose
            )
            if outcome.code != 0:
                if changed and previous is not None:
                    error = undo(adb, serial, previous, record)
                    if error is not None:
                        print(
                            "phone-reboot: could not restore "
                            f"stay_on_while_plugged_in={previous}: {error}",
                            file=sys.stderr,
                        )
                else:
                    clear_record(record)
                try:
                    final = collect(adb, device)
                except AdbError:
                    final = outcome.state
                _emit(args, device, final, source, wait, "unlock-failed")
                return outcome.code

        final = collect(adb, device)
        _emit(args, device, final, source or resolve_pin_source(), wait, "ready")
        return 0
    except AdbError as exc:
        print(f"phone-reboot: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
