"""phone-prepare: the one preflight a device suite calls before it starts.

Order: choose the serial, wake the panel, apply `svc power stayon` (default
`usb`), then unlock. The stay-on setting is read and recorded *before* it is
changed, so the previous value can be put back either by the failure path here
or by a later `phone-prepare --restore`. Every non-zero exit leaves the setting
untouched or restored.

Serial selection, wake, unlock and the exit-code table are the same
implementations `phone-state`, `phone-wake` and `phone-unlock` use; this module
only orders them and owns the stay-on transaction.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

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
from .state import collect, parse_stay_on
from .stayon import (
    MODES,
    StayOnError,
    begin,
    clear_record,
    read_record,
    record_path,
    restore_stay_on,
    undo,
)
from .unlock import DEFAULT_ATTEMPTS, Outcome, _attempts, unlock
from .wake import run_wake


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="phone-prepare",
        description=(
            "Choose one phone, wake it, set stay-on-while-plugged-in and "
            "unlock it. Prints one JSON object with --json. --restore writes "
            "the stay-on value recorded by the last run back."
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
        help=f"PIN entries to allow (default: {DEFAULT_ATTEMPTS})",
    )
    parser.add_argument(
        "--stay-on",
        nargs="?",
        const="usb",
        default="usb",
        choices=MODES,
        metavar="MODE",
        help=(
            "usb (default), ac, wireless, or none to leave the setting alone"
        ),
    )
    parser.add_argument(
        "--restore",
        action="store_true",
        help="write the stay-on value recorded by the last prepare back",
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
        print(f"phone-prepare: {message}", file=sys.stderr)


def _select(adb: Adb, requested: str | None) -> Device:
    return choose(parse_devices(adb.devices()), requested)


def _payload(
    device: Device, state: dict[str, object], pin_source: str | None
) -> dict[str, object]:
    """The phone-state fields the prepare contract promises, and no PIN."""
    return {
        "serial": device.serial,
        "transport": device.transport,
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
    previous: str | None,
    action: str,
) -> None:
    if args.json:
        print(json.dumps(_payload(device, state, pin_source), separators=(",", ":")))
        return
    if action == "prepared":
        detail = (
            f"phone-prepare: {device.serial} {device.transport} "
            f"screen={state['screen']} keyguard={state['keyguard']} "
            f"stay_on={state['stay_on']}"
        )
        if previous is None:
            detail = f"{detail}; previous stay_on_while_plugged_in not recorded"
        else:
            detail = (
                f"{detail}; previous stay_on_while_plugged_in={previous} "
                "(restore with phone-prepare --restore)"
            )
        print(detail)
    else:
        print(
            f"phone-prepare: {device.serial} not prepared: "
            f"screen={state['screen']} keyguard={state['keyguard']} "
            f"lockout={state['lockout']}",
            file=sys.stderr,
        )


def _emit_restore(
    args: argparse.Namespace,
    device: Device,
    previous: str,
    restored: bool,
) -> None:
    if args.json:
        print(
            json.dumps(
                {
                    "serial": device.serial,
                    "restored": restored,
                    "stay_on": parse_stay_on(previous),
                },
                separators=(",", ":"),
            )
        )
        return
    if restored:
        print(
            f"phone-prepare: {device.serial} stay_on_while_plugged_in "
            f"restored to {previous}"
        )
    else:
        print(
            f"phone-prepare: {device.serial} nothing to restore; the last run "
            "did not change stay_on_while_plugged_in"
        )


def _undo(
    adb: Adb,
    serial: str,
    previous: str,
    path: Path,
    verbose: bool,
) -> None:
    """Best-effort write-back after a failed prepare, then drop the record."""
    error = undo(adb, serial, previous, path)
    if error is None:
        _log(verbose, f"restored stay_on_while_plugged_in={previous}")
    else:
        print(
            f"phone-prepare: could not restore stay_on_while_plugged_in="
            f"{previous}: {error}",
            file=sys.stderr,
        )


def _restore_mode(
    args: argparse.Namespace, adb: Adb, requested: str | None
) -> int:
    try:
        device = _select(adb, requested)
    except AdbError as exc:
        print(f"phone-prepare: {exc}", file=sys.stderr)
        return 3
    except SelectionError as exc:
        print(f"phone-prepare: {exc}", file=sys.stderr)
        print(describe(exc.devices), file=sys.stderr)
        return 3

    path = record_path()
    record = read_record(path)
    if record is None:
        print(
            "phone-prepare: no recorded stay_on_while_plugged_in to restore; "
            "run phone-prepare without --restore first",
            file=sys.stderr,
        )
        return 2
    if record.serial != device.serial:
        print(
            f"phone-prepare: the recorded value belongs to {record.serial}, "
            f"not {device.serial}; refusing to restore a different phone",
            file=sys.stderr,
        )
        return 2
    if not record.applied:
        clear_record(path)
        _emit_restore(args, device, record.previous, False)
        return 0

    try:
        restore_stay_on(adb, device.serial, record.previous)
    except AdbError as exc:
        print(f"phone-prepare: {exc}", file=sys.stderr)
        return 3
    clear_record(path)
    _emit_restore(args, device, record.previous, True)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    adb = Adb(args.adb)
    requested = args.serial or os.environ.get("ANDROID_SERIAL") or None
    if args.restore:
        return _restore_mode(args, adb, requested)

    try:
        device = _select(adb, requested)
    except AdbError as exc:
        print(f"phone-prepare: {exc}", file=sys.stderr)
        return 3
    except SelectionError as exc:
        print(f"phone-prepare: {exc}", file=sys.stderr)
        print(describe(exc.devices), file=sys.stderr)
        return 3

    pin, source, path = load_pin(pin_file=args.pin_file)
    if pin is None or source is None:
        print(
            "phone-prepare: no usable PIN: set $PHONE_PIN or add a "
            f"PHONE_PIN=<digits> line to {path} (or pass --pin-file PATH)",
            file=sys.stderr,
        )
        return 5

    serial = device.serial
    # Set once step 2 has changed the setting, so any later failure (a raised
    # AdbError, a failed unlock, Ctrl-C) still writes the previous value back.
    # `_undo`/`clear_record` are the same calls the ordinary failure path uses.
    undo_after: tuple[str, Path] | None = None
    try:
        state = collect(adb, device)
        _log(
            args.verbose,
            f"{serial} screen={state['screen']} "
            f"keyguard={state['keyguard']} lockout={state['lockout']} "
            f"pin_source={source}",
        )

        # Step 1: wake. A panel that will not come on is exit 1 with the
        # stay-on setting still untouched.
        if state["screen"] != "on":
            _log(args.verbose, "panel is not on; sending KEYCODE_WAKEUP")
            woken = run_wake(adb, serial)
            state = collect(adb, device)
            _log(args.verbose, f"woke={woken} screen={state['screen']}")
            if not woken:
                _emit(args, device, state, source, None, "failed")
                return 1

        # Step 2: stay-on. Read and record before changing anything, so a
        # failure below can put the exact previous value back.
        record = record_path()
        try:
            previous, changed = begin(adb, serial, args.stay_on, record)
        except StayOnError as exc:
            print(f"phone-prepare: {exc}", file=sys.stderr)
            return 3
        except OSError as exc:
            print(
                f"phone-prepare: cannot write the stay-on record {record}: "
                f"{exc}; refusing to change the setting",
                file=sys.stderr,
            )
            return 2
        except AdbError as exc:
            print(f"phone-prepare: {exc}", file=sys.stderr)
            return 3
        _log(args.verbose, f"previous stay_on_while_plugged_in={previous}")
        if changed and previous is not None:
            undo_after = (previous, record)
        else:
            undo_after = None

        # Step 3: unlock with the shared bounded loop.
        outcome: Outcome = unlock(
            adb, device, pin, source, args.attempts, args.verbose
        )
        if outcome.code != 0:
            if changed and previous is not None:
                _undo(adb, serial, previous, record, args.verbose)
            else:
                clear_record(record)
            undo_after = None
            try:
                final = collect(adb, device)
            except AdbError:
                final = outcome.state
            _emit(args, device, final, source, previous, "failed")
            return outcome.code

        final = collect(adb, device)
        _emit(args, device, final, source, previous, "prepared")
        return 0
    except AdbError as exc:
        if undo_after is not None:
            _undo(adb, serial, undo_after[0], undo_after[1], args.verbose)
        print(f"phone-prepare: {exc}", file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        if undo_after is not None:
            _undo(adb, serial, undo_after[0], undo_after[1], args.verbose)
        raise


if __name__ == "__main__":
    raise SystemExit(main())
