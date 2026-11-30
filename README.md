# phone-link-tools

Tooling for the Android side of phone-link: the autostart toggler, and the two
scripts needed to test anything before the first unlock.

- `autotoggle/` — accessibility service that drives DokeOS's per-app
  *Auto Start Management* list.
- `phone_tools/` — the stdlib-only Python package: `phone-state` reports the
  selected phone, `phone-wake` turns the panel on, `phone-unlock` clears the
  keyguard with a bounded, lockout-aware PIN entry, `phone-prepare` is the one
  preflight a suite calls, and `phone-reboot` waits for a usable boot.
- `reboot.sh` — the legacy restart helper (superseded by `phone-reboot`).
- `unlock.sh` — the legacy bash unlock helper (folded into `phone-unlock` by a
  later change).

## `phone-state`

`phone_tools/` is Python ≥3.10, standard library only, and shells out to `adb`;
it needs no Android SDK and no third-party package. `phone-state` prints one
JSON object and exits 0:

```json
{"serial":"R58M12345AB","transport":"usb","screen":"on","keyguard":"dismissed","bouncer":"hidden","lockout":"none","stay_on":"usb","pin_source":"file"}
```

| field | source |
| --- | --- |
| `serial`, `transport` | selected from `adb devices -l`; `transport` is `usb` or `tcp` |
| `screen` | `dumpsys display`'s `Display State=` and `dumpsys power`'s `mWakefulness=`; both must agree |
| `keyguard`, `bouncer` | one `dumpsys activity service com.android.systemui` dump: `mIsKeyguardShowing:` and `mBouncerVisible=` |
| `lockout` | lockout fields in the same SystemUI dump; `unknown` when the build exposes none |
| `stay_on` | `settings get global stay_on_while_plugged_in` read back as a bitmask |
| `pin_source` | `env` if `$PHONE_PIN` is set, else `file` if `$PHONE_SECRETS` has a `PHONE_PIN=` line, else `null` |

`unknown` is a real answer: a field the device does not expose prints
`unknown` (and `pin_source` prints `null`), never a guess. The PIN itself is
never read into the output, never printed, and never passed to `adb`;
`pin_source` only says where a PIN *could* come from.

### Device selection

`--serial` > `$ANDROID_SERIAL` > exactly one device. USB and TCP entries with
the same `model`/`device` fingerprint are one phone, and the USB transport is
chosen even when the requested serial was the TCP one. Two different phones,
no usable device, or a requested serial that is not attached is exit 3, with
the `adb devices -l` list on stderr. A phone that is attached twice under the
same fingerprint but only over TCP is also exit 3 rather than a coin flip.

```bash
pip install -e .
phone-state
phone-state --serial 192.168.77.232:5555
phone-state --version
```

## `phone-wake`

`phone-wake` turns the panel on with `KEYCODE_WAKEUP` and nothing else. The
power key is a toggle on this device — a retry with it can switch the panel
back off — so `KEYCODE_POWER` does not appear in the package at all. An
already-on panel is success and sends no key.

When the panel is off, one `adb shell` runs the retry loop **on the phone**:
`KEYCODE_WAKEUP`, then `dumpsys display` and `dumpsys power` must both report
`Display State=ON` and `mWakefulness=Awake`. There is no host-side sleeping
between attempts.

```bash
phone-wake                 # human text
phone-wake --json          # {"serial":...,"screen":"on","action":"woke"}
phone-wake --serial 192.168.77.232:5555
```

| option | meaning |
| --- | --- |
| `--serial SERIAL` | adb serial (default: `$ANDROID_SERIAL`, else the only attached phone) |
| `--adb PATH` | adb executable (default: `adb`) |
| `--json` | one JSON object instead of human text |
| `--verbose` | log the states and decisions on stderr |
| `--version` | print the package version |

Exit `0` means the panel is on (woken now or already on); `1` means it stayed
off; `2` is usage; `3` is no or ambiguous device.

## `phone-unlock`

`phone-unlock` resolves the device and PIN first, then reads the state. An
already-dismissed keyguard is success and the bouncer is never touched: no
`input text` is sent. Otherwise it wakes the panel, raises the PIN bouncer with
`wm dismiss-keyguard`, types the PIN **once**, polls the keyguard on the phone,
and re-reads the full state to verify.

```bash
PHONE_PIN=1234 phone-unlock
phone-unlock --pin-file ~/.phone-secrets --json
phone-unlock --attempts 3 --verbose
```

| option | meaning |
| --- | --- |
| `--serial SERIAL` | adb serial (default: `$ANDROID_SERIAL`, else the only attached phone) |
| `--adb PATH` | adb executable (default: `adb`) |
| `--pin-file PATH` | secrets file with a `PHONE_PIN=` line (default: `$PHONE_SECRETS`, else `/etc/nixos/phone-socks-secrets`) |
| `--attempts N` | PIN entries to allow, default 2, capped at 5 |
| `--json` | one JSON object instead of human text |
| `--verbose` | log the states and decisions on stderr |
| `--version` | print the package version |

There is deliberately **no `--pin`**: the PIN comes from `$PHONE_PIN` or a
secrets file, never from the command line. The value is piped to the remote
shell's `read` on stdin and passed to `input text` there, so it is absent from
every adb argv, from `ps` on the host, from stdout, from stderr and from
`--verbose`. The tool never calls `sudo`; an unreadable secrets file is one
actionable message naming the file and the two ways to provide the PIN.

After a wrong entry the state is read again. If it reports a lockout, the run
stops immediately with exit 4 instead of spending the remaining attempts.
Repeating the command cannot build a wrong-PIN loop, because every run starts
with a fresh lockout read.

| exit | meaning |
| --- | --- |
| `0` | unlocked, or already unlocked |
| `1` | still locked after the allowed attempts |
| `2` | usage error |
| `3` | no or ambiguous device |
| `4` | lockout; the PIN was not typed again |
| `5` | no usable PIN source |

### Field shapes to confirm on the real device

The fake-adb fixtures encode the AOSP shapes the parser targets, but these are
vendor dependent and need one recorded XPLORE 2 run:

- `lockout` — `mLockoutAttemptDeadline` / `mKeyguardLockoutDeadline` (elapsed
  realtime milliseconds, `> 0` means counting down) or a boolean lockout field
  in the SystemUI dump. A build that prints none reports `unknown`.
- `keyguard`/`bouncer` — `mIsKeyguardShowing:` and `mBouncerVisible=` in
  `dumpsys activity service com.android.systemui`. A dump missing either line
  is read once more, then the missing field reports `unknown`.
- `screen` — `Display State=ON|OFF` plus `mWakefulness=Awake|Asleep`. `DOZE`
  and the suspend states count as off; anything else is `unknown`.
- `stay_on` — a bitmask (`1` ac, `2` usb, `4` wireless); values outside `0..7`
  report `unknown`. The previous value is read from
  `settings get global stay_on_while_plugged_in`, not parsed from `svc`; the
  prepared run assumes the device writes that setting synchronously and
  accepts `svc power stayon ac|wireless`.
- `boot` — `getprop sys.boot_completed` plus a non-empty `pm path android`.
  A device that reports the old `1` before adbd goes down is a race the first
  poll can see; the fake and the timeout make that visible rather than hiding
  it.

### Tests

`test/fake_adb/adb` is an executable fake driven by the files in
`test/fixtures/`, so the suite needs neither adb nor a phone:

```bash
python3 -m unittest discover -s test -t .
```

The fake records every invocation to `calls.log`; the tests assert the exact
JSON line for each fixture and that a `$PHONE_PIN` never appears in argv,
stdout or stderr. The wake and unlock cases drive the same fake through a
state change (panel off, bouncer raised, wrong PIN, lockout), and count the
recorded `input text` scripts so an extra or missing PIN entry fails. The
suite runs with a `PATH` that contains the fake adb but no real one.


## `phone-prepare`

`phone-prepare` is **the one preflight a device suite calls** before it starts.
It does four things, in this order:

1. select the serial — the same implementation as `phone-state` (`--serial` >
   `$ANDROID_SERIAL` > one device > USB preferred over TCP; anything else is
   exit 3 with the device list);
2. wake the panel with `phone-wake`'s `KEYCODE_WAKEUP` verification;
3. apply `svc power stayon usb` (or `--stay-on ac|wireless|none`);
4. unlock with `phone-unlock`'s bounded, lockout-aware loop.

```bash
PHONE_PIN=1234 phone-prepare --json
phone-prepare --json --stay-on usb
phone-prepare --stay-on none          # leave the setting alone
phone-prepare --restore               # put the recorded value back
```

`--json` prints exactly one line with the same field values `phone-state`
reports (and never the PIN):

```json
{"serial":"R58M12345AB","transport":"usb","screen":"on","keyguard":"dismissed","stay_on":"usb","pin_source":"env"}
```

| option | meaning |
| --- | --- |
| `--serial SERIAL` | adb serial (default: `$ANDROID_SERIAL`, else the only attached phone) |
| `--adb PATH` | adb executable (default: `adb`) |
| `--pin-file PATH` | secrets file with a `PHONE_PIN=` line (default: `$PHONE_SECRETS`, else `/etc/nixos/phone-socks-secrets`) |
| `--attempts N` | PIN entries to allow, default 2, capped at 5 |
| `--stay-on MODE` | `usb` (default), `ac`, `wireless`, or `none`; bare `--stay-on` means `usb` |
| `--restore` | write the stay-on value recorded by the last run back |
| `--json` | one JSON object instead of human text |
| `--verbose` | log the states and decisions on stderr (never the PIN) |
| `--version` | print the package version |

### Stay-on and restore contract

`svc power stayon` overwrites `settings get global stay_on_while_plugged_in`,
so the old value is the useful one. Before changing it, `phone-prepare` reads
the raw value, prints it in human output, and records it in
`$PHONE_TOOLS_STATE` (default `$XDG_STATE_HOME/phone-tools/stay_on.json`, else
`~/.local/state/phone-tools/stay_on.json`):

```
phone-prepare: R58M12345AB usb screen=on keyguard=dismissed stay_on=usb; \
previous stay_on_while_plugged_in=7 (restore with phone-prepare --restore)
```

`phone-prepare --restore` writes that exact value back with `settings put`
(or `settings delete` when the recorded value was `null`) and removes the
record. Restoring with no record is a usage error (exit 2), not a guess; a
record that names another serial is refused the same way.

`--stay-on none` never calls `svc power stayon`. It still records the current
value so a following `--restore` is a successful no-op instead of an error.

Every non-zero exit leaves the setting untouched or restores it:

| exit | meaning |
| --- | --- |
| `0` | prepared: awake, stay-on applied (or left alone), keyguard dismissed |
| `1` | still locked or the panel would not wake |
| `2` | usage error, including `--restore` with no record |
| `3` | no or ambiguous device, or the stay-on setting could not be read |
| `4` | lockout; the PIN was not retried |
| `5` | no usable PIN source |

A suite that gets a non-zero code stops with that code instead of running and
failing three checks later.

## `phone-reboot`

`phone-reboot` sends `adb reboot`, then waits until **both**
`getprop sys.boot_completed` is `1` and `pm path android` answers. A boot flag
with an unresponsive package manager is not ready. `--timeout` defaults to
180 seconds; a timeout exits `1` and reports the last state it saw.

```bash
phone-reboot --yes
phone-reboot --yes --unlock --stay-on usb
phone-reboot --yes --timeout 300 --json
```

Without `--yes` and without a TTY, the command exits `2` before it runs any
adb command, so a suite that forgot the flag changes nothing. On a TTY it asks
once instead.

| option | meaning |
| --- | --- |
| `--serial SERIAL` | adb serial (default: `$ANDROID_SERIAL`, else the only attached phone) |
| `--adb PATH` | adb executable (default: `adb`) |
| `--timeout SECONDS` | boot and package-manager wait, default 180 |
| `--yes` | reboot without asking (required when stdin is not a TTY) |
| `--unlock` | run the shared unlock **once** after boot |
| `--pin-file PATH` | secrets file for `--unlock` |
| `--attempts N` | PIN entries for `--unlock`, default 2, capped at 5 |
| `--stay-on MODE` | apply after boot: `usb`, `ac`, `wireless`, or `none` (default `none`); recorded for `phone-prepare --restore` |
| `--json` | print the final state |
| `--verbose` | log the states and decisions on stderr (never the PIN) |
| `--version` | print the package version |

`--json` includes the `phone-state` fields plus the two wait signals:

```json
{"serial":"R58M12345AB","transport":"usb","boot_completed":true,"pm_ready":true,"screen":"on","keyguard":"dismissed","stay_on":"usb","pin_source":"env"}
```

| exit | meaning |
| --- | --- |
| `0` | booted and ready (and unlocked/stay-on applied if requested) |
| `1` | timed out waiting for boot or the package manager |
| `2` | usage error, or no `--yes` on a non-TTY stdin |
| `3` | no or ambiguous device, or adb failed |
| `4` | lockout during `--unlock` |
| `5` | no usable PIN source for `--unlock`; nothing was rebooted |


## Why the toggler exists

DokeOS gates boot starts per package, and the list behind that gate has no
public API. A row only takes effect for the copy of the app that was installed
when the row was written, so after every install the row has to go **off and
back on** and the app has to be opened once. Doing that by hand is slow and
misses things; this service does it over accessibility instead.

## Build and install

The build runs on the phone under Termux (`aapt`/`d8`/`javac`/`apksigner`); it
wants `android.jar` (in `./android.jar` or `$HOME/android-sdk/platforms/*/`) and
the debug keystore:

```bash
cd ~/phone-link-tools/autotoggle && bash build.sh
adb install -r build/phone-link-autotoggle.apk
```

**Installing resets the accessibility grant.** Re-enable it afterwards, or the
service binds nothing and every command silently does nothing:

```bash
adb shell settings put secure enabled_accessibility_services \
    org.phonelink.autotoggle/org.phonelink.autotoggle.ToggleService
adb shell settings put secure accessibility_enabled 1
adb shell dumpsys accessibility | grep -m1 'Bound services'
```

The same grant is cleared on every reboot; `wireless-adb-keeper` puts it back
from its boot-time `ensure` step.

## Command interface

Both commands go to the receiver `org.phonelink.autotoggle/.Command`.

**Toggle rows** (labels separated by `;`, matched against the list's own
labels):

```bash
adb shell "am broadcast -n org.phonelink.autotoggle/.Command \
    -a org.phonelink.autotoggle.TOGGLE --es labels 'Phone link proxy;Termux:Boot'"
```

For each label the service drives the switch off and back on, then launches the
app once and returns to the list. A run ends with a summary in logcat.

**List rows** — useful to discover the exact labels and their state:

```bash
adb shell "am broadcast -n org.phonelink.autotoggle/.Command \
    -a org.phonelink.autotoggle.LIST"
```

Results are logged under the tag `ATOGGLE`:

```bash
adb logcat -s ATOGGLE
# ROW on  Phone link proxy
# ROW off Termux:GUI
# rows=103
# Phone link proxy end=on
# summary=9/9 re-registered, 9 opened
# done in 11813 ms
```

Failures are reported per label: `=not found`, `=no switch`,
`=tap ignored (stale entry?)`.

## How it finds a row

The vendor draws each row as a label and a `Switch` with nothing tying them
together, so a text search misses rows that are plainly on screen. The service
pairs them by vertical overlap instead.

Every label found by a full scan is remembered with the page it was on
(`SharedPreferences` named `pages`), so a repeat run jumps straight there and
only falls back to scanning when the hint is stale. Waits poll the switch state
instead of sleeping, and a switch sitting at the screen edge is brought fully
into view with a half-page nudge.

## Boot workflow

`reboot.sh` sends the reboot and blocks until a **new** kernel boot id is there,
so callers never race the old adbd:

```bash
./reboot.sh                 # wait up to 300 s
./reboot.sh --timeout 120
PHONE_SERIAL=<serial> ./reboot.sh
```

The legacy `unlock.sh` clears the keyguard; it never stores the PIN. New code
should use `phone-unlock`, which does not accept the PIN as an argument:

```bash
PHONE_PIN=1234 ./unlock.sh          # legacy helper
phone-unlock                        # the shared tool, PIN from env or file
phone-unlock --pin-file ~/.phone-secrets --json
```

A typical pre-unlock check, remembering that the phone is the laptop's only
uplink and has to be unlocked again at the end of it:

```bash
./reboot.sh
sleep 30
adb shell dumpsys user | grep -m1 'State:'   # RUNNING_LOCKED
# ... inspect whatever is supposed to run while locked ...
phone-unlock
```

## Caveats

- Vendor specific: the list activity
  (`com.blackview.systemmanager/com.freeme.freemanager.autoboot.AutoStartMainActivity`)
  and the switch layout are Blackview/DokeOS details.
- Labels must match what the list prints — use `LIST` rather than guessing.
- Rows are per package: reinstalling an app means toggling its row again.
