"""phone_tools: device state helpers for an adb-attached Android phone.

The package is stdlib only and shells out to `adb`; it never talks to a
device itself. This variable is the single version source: pyproject.toml
reads it through setuptools' dynamic version.
"""

__version__ = "0.1.0"
