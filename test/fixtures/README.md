# Test fixtures

`test/fake_adb/adb` serves these files. It needs no device and no Android SDK.

Every case starts from `_default/`, then the case directory overlays only the
files it changes:

| file | command it answers |
| --- | --- |
| `devices.txt` | `adb devices -l` |
| `display.txt` | `dumpsys display` |
| `power.txt` | `dumpsys power` |
| `systemui.txt` | `dumpsys activity service com.android.systemui` |
| `stay_on.txt` | `settings get global stay_on_while_plugged_in` |

`test/harness.py` copies `_default` and the case into a temporary directory,
sets `FAKE_ADB_DIR` there, and reads every argv from `calls.log` so the tests
can prove what was (and was not) passed to adb.

The field shapes are the AOSP ones this parser targets, narrowed to the lines
it reads. The vendor-dependent ones (`lockout`, and the exact SystemUI keyguard
lines) still need one recorded run on the real XPLORE 2; see the README.
