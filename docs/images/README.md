# Images

The pictures the README shows, where they came from and how to make them again.
House rules: [MBanucu/phone-link-proxy#141](https://github.com/MBanucu/phone-link-proxy/issues/141).

| file | alt text | provenance |
|---|---|---|
| `phone-state.png` | A terminal showing `nix run github:MBanucu/phone-tools -- --version` printing `phone-state 0.1.3`, then the same command's phone-state JSON with the serial redacted: transport usb, screen on, keyguard dismissed, bouncer hidden, lockout unknown, stay_on unknown, pin_source null | Host terminal still of a real run on 2026-11-30: phone-tools 0.1.3 from `nix run github:MBanucu/phone-tools`, Blackview XPLORE 2 on USB. The serial is replaced by `jq '.serial="redacted"'` in the command the picture shows; nothing else was painted. 720x288, 29 KB. |

## How the hero was made

The terminal is a 96-column xterm on a throwaway Xvfb display; the script that
was typed is the one the picture shows. The whole pipeline is real:

```console
$ nix run github:MBanucu/phone-tools -- --version
phone-state 0.1.3
$ nix run github:MBanucu/phone-tools | jq '.serial="redacted"'
{
  "serial": "redacted",
  "transport": "usb",
  "screen": "on",
  "keyguard": "dismissed",
  "bouncer": "hidden",
  "lockout": "unknown",
  "stay_on": "unknown",
  "pin_source": null
}
```

Cursor hidden with `tput civis`, the mouse excluded from the grab with
`x11grab -draw_mouse 0`, then cropped to the text.

## Not pictured

The `phone-prepare` skipped-check panel and the `phone-reboot` timeline are left
out: the first needs a phone in a state that makes a check skip, and the second
would mean a reboot the phone did not need. The skip is not green either way —
it exits 3 — and the code blocks in the README say so.
