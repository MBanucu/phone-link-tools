"""adb plumbing: run the binary, parse `adb devices -l`, pick one phone.

The selection rule is deliberately conservative. Two transports of the same
phone (USB plus wireless debugging) are normal and the USB one is preferred;
two different phones are ambiguous even when only one is on USB, because
picking the "convenient" one is still a guess.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass

DEFAULT_TIMEOUT = 60.0


class AdbError(RuntimeError):
    """adb could not be executed, timed out, or exited non-zero."""


class SelectionError(RuntimeError):
    """No single device can be chosen without guessing."""

    def __init__(self, message: str, devices: list["Device"]) -> None:
        super().__init__(message)
        self.devices = devices


@dataclass(frozen=True)
class Device:
    serial: str
    state: str
    transport: str
    model: str
    device: str

    @property
    def label(self) -> str:
        return (
            f"{self.serial} ({self.state}, {self.transport}, "
            f"model={self.model or '?'}, device={self.device or '?'})"
        )


def parse_devices(output: str) -> list[Device]:
    """Parse the `adb devices -l` listing.

    Lines before the header (the daemon's "starting now" notices) and comment
    lines are ignored. The state is kept verbatim: only `device` is usable, but
    `offline`/`unauthorized` entries still belong in an error listing.
    """
    devices: list[Device] = []
    in_list = False
    for raw in output.replace("\r\n", "\n").splitlines():
        line = raw.strip()
        if line == "List of devices attached":
            in_list = True
            continue
        if not in_list or not line or line.startswith("*"):
            continue
        fields = line.split()
        if len(fields) < 2:
            continue
        serial, state = fields[0], fields[1]
        props: dict[str, str] = {}
        for token in fields[2:]:
            key, sep, value = token.partition(":")
            if sep:
                props[key] = value
        if "usb" in props:
            transport = "usb"
        elif ":" in serial:
            transport = "tcp"
        else:
            transport = "unknown"
        devices.append(
            Device(
                serial=serial,
                state=state,
                transport=transport,
                model=props.get("model", ""),
                device=props.get("device", ""),
            )
        )
    return devices


def identity(device: Device) -> tuple[str, ...]:
    """A fingerprint that survives a USB/TCP transport change.

    The serial does not: a USB phone is `R58M...` while its wireless debugging
    entry is `192.0.2.5:5555`. The model/device pair does. Without it, the
    serial is the identity.
    """
    if device.model and device.device:
        return ("fingerprint", device.model.lower(), device.device.lower())
    return ("serial", device.serial)


def _prefer_usb(candidates: list[Device], all_devices: list[Device]) -> Device:
    usb = [device for device in candidates if device.transport == "usb"]
    if len(usb) == 1:
        return usb[0]
    if len(usb) > 1:
        raise SelectionError("more than one USB transport is attached", all_devices)
    if len(candidates) == 1:
        return candidates[0]
    raise SelectionError(
        "more than one transport is attached and none of them is USB", all_devices
    )


def choose(devices: list[Device], requested: str | None = None) -> Device:
    """Return the one usable device, or raise SelectionError.

    `requested` comes from --serial or $ANDROID_SERIAL. It names a phone, not a
    transport: if that phone is also attached over USB, the USB entry wins. When
    it has several TCP transports and no USB, the requested transport is used;
    it is the only thing left to disambiguate.
    """
    usable = [device for device in devices if device.state == "device"]
    if requested:
        match = next((device for device in usable if device.serial == requested), None)
        if match is None:
            raise SelectionError(
                f"device {requested!r} is not attached and ready", devices
            )
        same_phone = [
            device for device in usable if identity(device) == identity(match)
        ]
        if not any(device.transport == "usb" for device in same_phone):
            return match
        return _prefer_usb(same_phone, devices)

    if not usable:
        raise SelectionError("no adb device is attached and ready", devices)

    groups: dict[tuple[str, ...], list[Device]] = {}
    for device in usable:
        groups.setdefault(identity(device), []).append(device)
    if len(groups) > 1:
        raise SelectionError(
            f"{len(groups)} different devices are attached; pass --serial", devices
        )
    return _prefer_usb(next(iter(groups.values())), devices)


def describe(devices: list[Device]) -> str:
    if not devices:
        return "adb devices -l reported no devices"
    lines = "\n".join(f"  {device.label}" for device in devices)
    return f"adb devices -l reported:\n{lines}"


class Adb:
    def __init__(self, executable: str = "adb", timeout: float = DEFAULT_TIMEOUT) -> None:
        self.executable = executable
        self.timeout = timeout

    def run(self, argv: list[str], stdin: str | None = None) -> str:
        try:
            proc = subprocess.run(
                [self.executable, *argv],
                capture_output=True,
                text=True,
                input=stdin,
                timeout=self.timeout,
            )
        except FileNotFoundError:
            raise AdbError(f"cannot find the adb executable {self.executable!r}") from None
        except PermissionError:
            raise AdbError(
                f"cannot execute the adb executable {self.executable!r}"
            ) from None
        except subprocess.TimeoutExpired:
            raise AdbError(
                f"{self.executable} {argv[0]} timed out after {self.timeout:g}s"
            ) from None
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip().splitlines()
            reason = detail[-1] if detail else f"exit {proc.returncode}"
            raise AdbError(f"{self.executable} {' '.join(argv)} failed: {reason}")
        return proc.stdout.replace("\r\n", "\n")

    def devices(self) -> str:
        return self.run(["devices", "-l"])

    def attached(self, serial: str) -> bool:
        """True when adb already has a live transport for this serial."""
        try:
            return self.run(["-s", serial, "get-state"]).strip() == "device"
        except AdbError:
            return False

    def connect(self, serial: str) -> bool:
        """Ask the adb server to reach a TCP serial again.

        `adb connect` exits 0 even when the directory is not listening
        ("failed to connect"), so the reply decides. Only TCP serials are
        reconnected; USB is enumerated by the server itself.
        """
        try:
            reply = self.run(["connect", serial])
        except AdbError:
            return False
        return reply.startswith("connected to") or reply.startswith(
            "already connected to"
        )

    def shell(self, serial: str, *argv: str) -> str:
        """Run one shell command, returning "" when adb fails.

        State reads are allowed to come back empty: a missing line becomes
        `unknown`, which is the honest answer, and one failed dumpsys must not
        hide the fields the other dumps did provide.
        """
        try:
            return self.run(["-s", serial, "shell", *argv])
        except AdbError:
            return ""

    def shell_script(
        self, serial: str, script: str, stdin: str | None = None
    ) -> str:
        """Run a shell script on the device, optionally feeding its stdin.

        The script travels as one argument, so the remote shell owns the
        quoting. `stdin` is for values that must not appear in any argv (the
        PIN): the local adb call only ever sees the script text.
        """
        return self.run(["-s", serial, "shell", script], stdin=stdin)
