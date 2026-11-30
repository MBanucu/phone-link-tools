"""phone_tools: device state helpers for an adb-attached Android phone.

The package is stdlib only and shells out to `adb`; it never talks to a
device itself. `phone_tools/VERSION` is the single version source: setuptools
reads it for pyproject.toml, the flake reads it for the Nix package, and the
release workflow compares the tag with it. Do not write the version anywhere
else.
"""

from importlib.resources import files

__version__ = (
    files("phone_tools").joinpath("VERSION").read_text(encoding="utf-8").strip()
)
