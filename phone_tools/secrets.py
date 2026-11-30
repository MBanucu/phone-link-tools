"""PIN resolution for phone-unlock: the environment first, then a file.

The value is returned to the caller and is never written to output or argv.
`phone-state` only reports the *source*; this module is the one place that
reads the digits, and it hands them straight to the stdin of the on-device
`input text` step.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

from .state import DEFAULT_SECRETS, _unquote


def pin_from_file(path: str) -> str | None:
    """The `PHONE_PIN=` value from a secrets file, or None.

    The file is the same shape `phone-state` looks for, so a working
    `$PHONE_SECRETS` needs no second format.
    """
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                key, sep, value = line.partition("=")
                if sep and key.strip() == "PHONE_PIN":
                    pin = _unquote(value)
                    if pin:
                        return pin
    except OSError:
        return None
    return None


def load_pin(
    env: Mapping[str, str] | None = None,
    pin_file: str | None = None,
    default_secrets: str = DEFAULT_SECRETS,
) -> tuple[str | None, str | None, str]:
    """Resolve the PIN as `(value, source, path)`.

    `$PHONE_PIN` wins. Otherwise `--pin-file`, then `$PHONE_SECRETS`, then the
    system secrets file. `path` is the file that was tried, which is what the
    exit-5 message names; it is None when the environment supplied the PIN.
    """
    env = os.environ if env is None else env
    env_pin = env.get("PHONE_PIN", "").strip()
    if env_pin:
        return env_pin, "env", None
    path = pin_file or env.get("PHONE_SECRETS", "").strip() or default_secrets
    pin = pin_from_file(path)
    if pin:
        return pin, "file", path
    return None, None, path
