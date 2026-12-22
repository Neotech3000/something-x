<div align="center">

# Something X

**A Linux-native companion app for Nothing and CMF Bluetooth devices.**  
Built for [Omarchy](https://omarchy.org) · GTK4 · Pure black · JetBrains Mono · Nothing Red

[![PyPI](https://img.shields.io/pypi/v/something-x?color=red)](https://pypi.org/project/something-x/)
[![AUR](https://img.shields.io/aur/version/something-x?color=red)](https://aur.archlinux.org/packages/something-x)
[![License: MIT](https://img.shields.io/badge/license-MIT-red.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-Linux-lightgrey)](https://github.com/Neotech3000/something-x)
[![CI](https://github.com/Neotech3000/something-x/actions/workflows/ci.yml/badge.svg)](https://github.com/Neotech3000/something-x/actions/workflows/ci.yml)

</div>

---

## Features

| | Feature | Details |
|---|---|---|
| 🎧 | **Device visual** | Cairo earbud rings (L / R / Case) or a single over-ear Headphone (1) battery ring |
| 🔇 | **ANC control** | Off · Transparency · Low · Mid · High · Adaptive on Headphone (1); Off · ANC · Transparency on earbuds |
| 🎵 | **EQ presets** | Balanced · Voice · More Treble · More Bass · Custom (3-band) · Advanced (8-band) on Headphone (1) |
| 🌐 | **Headphone extras** | Spatial Audio, Bass Boost, Low Latency, Multipoint, wear detection, control remapping, AAC/LDAC |
| 🔊 | **Volume slider** | Direct PulseAudio / PipeWire A2DP sink control via `pactl` |
| 💾 | **Per-device profiles** | ANC + EQ saved per device address, restored automatically on reconnect |
| 🔋 | **Battery notifications** | Desktop alerts at 20 %, 15 %, 10 %, and 5 % |
| 🔗 | **Auto-connect RFCOMM** | Connects to the device protocol as soon as BlueZ reports it paired |
| 🏃 | **Background mode** | Closing the window keeps the app running; relaunch to reopen |
| 💻 | **CLI + Waybar** | Control devices from the terminal; `--waybar` JSON for the Omarchy bar |
| 📱 | **Device discovery** | BlueZ D-Bus scan with Nothing / CMF devices highlighted |
| ℹ️ | **Device info** | Firmware version and serial number read over RFCOMM |

---

## Device support

| Device | Battery | ANC | EQ | Volume | Firmware |
|---|:---:|:---:|:---:|:---:|:---:|
| Nothing Ear (1) | ✅ | ✅ | ✅ | ✅ | ✅ |
| Nothing Ear (2) | ✅ | ✅ | ✅ | ✅ | ✅ |
| Nothing Ear (a) | ✅ | ✅ | ✅ | ✅ | ✅ |
| Nothing Ear (stick) | ✅ | — | ✅ | ✅ | ✅ |
| Nothing Headphone (1) | ✅ | ✅ | ✅ | ✅ | ✅ |
| CMF Buds / Buds Pro | ✅ | ✅ | ✅ | ✅ | ✅ |
| Nothing Phone (1/2) | ✅ | — | — | — | — |
| Other Bluetooth devices | ✅* | — | — | ✅ | — |

<sub>* via BlueZ `Battery1` interface · RFCOMM features require an active connection</sub>

Headphone (1) is detected by Bluetooth name and confirmed with model ID `B170` (`C01C` → `70 b1`).

---

## Installation

### Arch / Omarchy (recommended)

Install system dependencies first. PyGObject, GTK4, and libadwaita must come from pacman — do not pip-build them:

```bash
sudo pacman -S python python-gobject python-cairo python-dbus gtk4 libadwaita bluez libpulse libnotify
```

Then install from **AUR**:

```bash
yay -S something-x
# or: paru -S something-x
```

Or from source in a venv that can see the system GTK bindings:

```bash
git clone https://github.com/Neotech3000/something-x
cd something-x
python -m venv --system-site-packages .venv
.venv/bin/pip install -e .
.venv/bin/something-x
```

User install against system packages:

```bash
pip install --user --no-deps something-x
# PyGObject / GTK4 / libadwaita stay the pacman copies
```

### Other distros

<details>
<summary>Ubuntu 24.04+</summary>

```bash
sudo apt install python3-gi python3-dbus python3-cairo gir1.2-gtk-4.0 gir1.2-adw-1
pip install something-x
```

</details>

<details>
<summary>Fedora 39+</summary>

```bash
sudo dnf install python3-pip python3-gobject python3-dbus python3-cairo gtk4 libadwaita
pip install something-x
```

</details>

<details>
<summary>NixOS</summary>

```bash
nix run github:Neotech3000/something-x
```

A `flake.nix` is included for reproducible builds.

</details>

---

## Usage

### GUI

```bash
something-x
```

1. **Splash** — animated intro, main window appears after ~2 s
2. **Home** — lists all paired Bluetooth devices; Nothing / CMF devices get a `NOTHING` badge
3. **Scan** — tap `SCAN FOR DEVICES` to run a 30 s BlueZ discovery
4. **Device page** — tap a card to open controls:
   - Earbuds show L / R / Case rings; Headphone (1) shows one battery ring with charging and worn status
   - ANC and EQ apply immediately over RFCOMM and are saved to your profile
   - Headphone (1) also exposes Spatial Audio, Bass Boost, Low Latency, Multipoint, wear detection, button/roller remapping, and codec
   - Changing AAC/LDAC asks for confirmation because the headphones reboot
   - Volume slider drives the A2DP sink via `pactl`
5. **Close** — hides to background; run `something-x` again to reopen

The Headphone (1) RFCOMM channel accepts only one client. If the GUI or tray is running, CLI commands reuse that session.

### CLI

```bash
# Battery levels (prints "Headphone:" on Headphone (1))
something-x --battery

# ANC mode
something-x --anc off
something-x --anc high
something-x --anc mid
something-x --anc low
something-x --anc adaptive
something-x --anc transparency

# EQ preset
something-x --eq balanced
something-x --eq voice
something-x --eq treble
something-x --eq bass
something-x --eq custom

# Headphone (1) extras
something-x --spatial head
something-x --bass 3
something-x --latency on
something-x --multipoint on
something-x --wear on
something-x --codec ldac --confirm-codec

# Status bar
something-x --waybar
something-x --status

# Target a specific device by address
something-x --device AA:BB:CC:DD:EE:FF --battery
```

### Waybar

```json
"custom/something-x": {
    "exec": "something-x --waybar",
    "return-type": "json",
    "interval": 15,
    "tooltip": true
}
```

`--waybar` prints `text`, `tooltip`, `class`, and `percentage`. Classes include battery level plus ANC state (`anc-high`, `anc-off`, `charging`, `worn`, …).

### Omarchy theme

If `~/.config/something-x/theme.json` is absent, Something X reads Omarchy's active `colors.toml` from `~/.local/state/omarchy/current/theme/` (or the older `~/.config/omarchy/current/theme/` path) and applies accent and background. Missing theme files fall back to the built-in Nothing palette.

---

## Architecture

```
nothing_app/
├── application.py   Adw.Application — lifecycle, CSS, CLI arg handling, background mode
├── window.py        AdwNavigationView — home ↔ device routing, RFCOMM auto-connect manager
├── bluetooth.py     BlueZ D-Bus manager — device discovery, connect/disconnect signals
├── protocol.py      Nothing 0x55 RFCOMM protocol
├── ipc.py           Session D-Bus bridge so CLI/Waybar share the GUI RFCOMM connection
├── cli.py           Battery / Waybar / status formatting
├── profiles.py      Per-device ANC/EQ persistence (~/.config/something-x/profiles.json)
├── splash.py        Animated splash screen (Cairo, typewriter, ripple rings)
├── data/
│   └── style.css    Glass-morphism CSS theme
└── pages/
    ├── home.py      Device list + scan button
    └── device.py    ANC / EQ / volume / settings + Cairo device visual
```

### Protocol

Frame format: `[SOF=0x55][ctrl:2 LE][cmd:2 LE][len:2 LE][FSN:1][payload][CRC16:2 LE]`

All outgoing frames use `ctrl=0x0160` with CRC16-ARC. The device silently drops SET commands if any frame in the session was sent without CRC.

Enable raw frame logging:

```bash
SOMETHING_X_DEBUG=1 something-x
```

---

## Contributing

The RFCOMM protocol in [`nothing_app/protocol.py`](nothing_app/protocol.py) is reverse-engineered from the official Android APK. If your device uses different command IDs, channels, or ANC values, patches are very welcome — please include the raw RFCOMM dump (`SOMETHING_X_DEBUG=1`) in your issue or PR.

---

## License

[MIT](LICENSE)
