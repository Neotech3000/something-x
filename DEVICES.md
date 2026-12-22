# Something X — Device & Platform Compatibility

---

## Supported devices

The RFCOMM `0x55` protocol is shared across the Nothing / CMF lineup. Confirmed working on **Nothing Ear (2)**; Headphone (1) uses the same framing with a single-unit battery/wear identity and extra Headphone commands.

| Device | Model | Protocol confirmed | Notes |
|---|---|---|---|
| Nothing Ear (2) | B155 | ✅ reverse-engineered from APK | earbuds + case |
| Nothing Ear (1) | B181 | ✅ same APK protocol class | needs field testing |
| Nothing Ear (a) | B162 | ✅ same APK protocol class | needs field testing |
| Nothing Ear (stick) | B157 | ✅ (no ANC cmd) | needs field testing |
| Nothing Headphone (1) | B170 | ✅ name + `C01C` (`70 b1`) | over-ear, RFCOMM ch 15, UUID `aeac4a03-dff5-498f-843a-34487cf133eb` |
| CMF Buds / Buds Pro | B168 / B163 | ⚠️ listening modes on B168 | needs field testing |
| CMF Buds Pro 2 | B172 | ✅ listening-mode EQ | |
| Nothing Ear (open) | B174 | ❓ ANC not applicable | not yet tested |
| CMF Watch | — | ❓ different protocol expected | not started |

### Nothing Headphone (1) (B170)

- Bluetooth Classic, advertised name `Nothing Headphone (1)`
- RFCOMM channel 15, Serial Port UUID plus Nothing vendor UUID `aeac4a03-dff5-498f-843a-34487cf133eb`
- Single battery (`C007`, entry id 6, bit 7 = charging) and wear (`C00A`, key 6, bit 2 = worn)
- ANC: 1 High, 2 Mid, 3 Low, 4 Adaptive, 5 Off, 7 Transparency
- EQ: 0 Balanced, 1 Voice, 2 More Treble, 3 More Bass, 5 Custom; Advanced via `C04C`/`F04F` and `C04D`/`F050`
- Also: Bass Boost `C04E`/`F051`, Spatial `C04F`/`F052`, Low Latency `C041`/`F040`, Multipoint `C027`/`F01A`, wear toggle `C00E`/`F004`, controls `C018`/`F003`, codec `C029`/`F01C` (write reboots)
- RFCOMM accepts **one** client. CLI and Waybar talk to the running GUI/tray when it is open.

**If your device doesn't work:** run with `SOMETHING_X_DEBUG=1 something-x` and include the raw RFCOMM dump.

---

## Linux distros

The app runs on any Linux system with BlueZ. System package names vary:

| Distro | Install command |
|---|---|
| Arch / Omarchy | `sudo pacman -S python-gobject python-dbus python-cairo gtk4 libadwaita bluez libpulse` |
| Ubuntu 24.04+ | `sudo apt install python3-gi python3-dbus python3-cairo gir1.2-gtk-4.0 gir1.2-adw-1` |
| Fedora 39+ | `sudo dnf install python3-gobject python3-dbus python3-cairo gtk4 libadwaita` |
| openSUSE | `sudo zypper install python3-gobject python3-dbus python3-cairo gtk4 libadwaita` |
| NixOS | see `flake.nix` |

On Omarchy, prefer a `--system-site-packages` venv or `pip install --user --no-deps` so PyGObject/GTK4/libadwaita stay the pacman builds.

Requirements: `bluetoothd` running, BlueZ ≥ 5.6, GTK4 ≥ 4.6, libadwaita ≥ 1.2.

Volume control requires `pactl` — available on any PulseAudio or PipeWire system (`libpulse` on Arch).

### Waybar

```json
"custom/something-x": {
    "exec": "something-x --waybar",
    "return-type": "json",
    "interval": 15,
    "tooltip": true
}
```
