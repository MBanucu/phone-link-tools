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
| `window_policy.txt` | `dumpsys window policy` |
| `stay_on.txt` | `settings get global stay_on_while_plugged_in` |
| `boot_completed.txt` | `getprop sys.boot_completed` |

`test/harness.py` copies `_default` and the case into a temporary directory,
sets `FAKE_ADB_DIR` there, and reads every argv from `calls.log` so the tests
can prove what was (and was not) passed to adb.

## Wake and unlock fixtures

The fake also simulates state changes, so a case can describe a whole flow:

| file | effect |
| --- | --- |
| `correct_pin.txt` | the PIN the fake keyguard accepts; never logged |
| `bouncer_systemui.txt` | copied over `systemui.txt` by `wm dismiss-keyguard` |
| `lockout_systemui.txt` | copied over `systemui.txt` after a wrong PIN |
| `reject_first` | the first PIN entry counts as wrong |
| `wake_noop` | `KEYCODE_WAKEUP` leaves `display.txt`/`power.txt` off |
| `reboot_boot_completed.txt` | `boot_completed.txt` after `adb reboot` (default `0`) |
| `pm_ready_after.txt` | `pm path android` fails until this many polls (default `0`) |

`svc power stayon usb|ac|wireless` rewrites `stay_on.txt` to the matching
bitmask, and `settings put/delete global stay_on_while_plugged_in` rewrites it
verbatim, so a prepare/restore test can assert the exact value that came back.
The stay-on record itself is not a fixture: the harness points
`$PHONE_TOOLS_STATE` at a per-test file.

`screen_off_locked/` starts with the panel off, the keyguard showing and no
bouncer; `lockout_after_wrong/` has the normal bouncer plus a lockout dump for
the fake to switch to; `wake_fail/` keeps the panel off. `avd_systemui/` is the
API 35 AOSP shape: the SystemUI dump names the bouncer but not the keyguard, so
`window_policy.txt`'s `KeyguardServiceDelegate` is the only source;
`no_keyguard_source/` has neither and must stay `unknown`. The fake compares
the stdin PIN with `correct_pin.txt` and records `pin_attempts.txt`, a counter
only; it never writes the value it received.

The field shapes are the AOSP ones this parser targets, narrowed to the lines
it reads. The vendor-dependent ones (`lockout`, and the exact SystemUI keyguard
lines) still need one recorded run on the real XPLORE 2; see the README.
