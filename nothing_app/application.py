import os
import shutil
import subprocess
import sys
import importlib.resources
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Gtk, Adw, Gdk, Gio, GLib

from .bluetooth import BluetoothManager
from .window import SomethingXWindow
from .splash import SplashScreen
from .tray import SomethingXTray

QUIT_ACCEL = "<Control>q"
QUIT_TOOLTIP = "Quit Something X"


def _install_desktop_file():
    dest_dir = os.path.expanduser("~/.local/share/applications")
    dest = os.path.join(dest_dir, "com.something.x.omarchy.desktop")
    if os.path.exists(dest):
        return
    try:
        ref = importlib.resources.files("nothing_app.data").joinpath("com.something.x.omarchy.desktop")
        os.makedirs(dest_dir, exist_ok=True)
        with importlib.resources.as_file(ref) as src:
            shutil.copy2(src, dest)
        subprocess.run(["update-desktop-database", dest_dir], capture_output=True)
        print("[app] desktop file installed to ~/.local/share/applications/")
    except Exception as exc:
        print(f"[app] desktop file install skipped: {exc}")


def _css_path() -> str:
    try:
        ref = importlib.resources.files("nothing_app.data").joinpath("style.css")
        return str(ref)
    except Exception:
        return os.path.join(os.path.dirname(__file__), "data", "style.css")


class SomethingXApplication(Adw.Application):
    def __init__(self):
        super().__init__(
            application_id="com.something.x.omarchy",
            flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
        )
        self._bt: BluetoothManager | None = None
        self._splash: SplashScreen | None = None
        self._window: SomethingXWindow | None = None
        self._tray: SomethingXTray | None = None
        self._theme_provider: Gtk.CssProvider | None = None
        self._current_theme = None
        self._theme_save_id: int | None = None
        self._ipc = None
        self._quitting = False
        self.connect("activate", self._on_activate)
        self.connect("shutdown", self._on_shutdown)
        self._install_quit_action()

    def _on_activate(self, _app):
        # Second launch while already running: just show the existing window
        if self._window is not None:
            self._window.present()
            return

        _install_desktop_file()
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        self._load_css()
        self._load_theme_css()
        self._bt = BluetoothManager()
        self._start_ipc()

        if getattr(self, "_start_background", False):
            win = SomethingXWindow(bt_manager=self._bt, application=self)
            win.connect("close-request", self._on_window_close)
            self._window = win
            self._tray = SomethingXTray(
                self._bt, on_show_window=win.present, window=win, on_quit=self.quit_app
            )
            return

        splash = SplashScreen(on_done=self._on_splash_done)
        splash.set_application(self)
        self._splash = splash
        splash.present()
        splash.start()

    def _on_splash_done(self):
        win = SomethingXWindow(bt_manager=self._bt, application=self)
        win.connect("close-request", self._on_window_close)
        self._window = win
        if self._current_theme is not None:
            win.set_opacity(max(0.05, min(1.0, self._current_theme.window_opacity)))
        self._tray = SomethingXTray(self._bt, on_show_window=win.present, window=win, on_quit=self.quit_app)
        win.present()
        if self._splash:
            self._splash.destroy()
            self._splash = None

    def _install_quit_action(self):
        action = Gio.SimpleAction.new("quit", None)
        action.connect("activate", lambda *_: self.quit_app())
        self.add_action(action)
        self.set_accels_for_action("app.quit", [QUIT_ACCEL])

    def quit_app(self):
        """Exit the process: close RFCOMM, drop tray/background mode, then quit."""
        if self._quitting:
            return
        self._quitting = True
        if self._window is not None:
            self._window.close_rfcomm()
        if self._tray is not None:
            self._tray.shutdown()
            self._tray = None
        self.quit()

    def _on_window_close(self, _win):
        if self._quitting:
            return False
        # Hide instead of destroy so the app keeps running in background
        self._window.hide()
        subprocess.Popen(
            [
                "notify-send",
                "-i",
                "audio-headphones",
                "Something X",
                "Running in background. Launch again to reopen.",
            ],
            start_new_session=True,
        )
        return True  # prevent default close/destroy

    def _load_theme_css(self):
        from . import theme as _theme_mod

        self._current_theme = _theme_mod.load()
        self._theme_provider = Gtk.CssProvider()
        css = _theme_mod.generate_css(self._current_theme)
        try:
            self._theme_provider.load_from_string(css)
        except AttributeError:
            self._theme_provider.load_from_data(css.encode())

        display = Gdk.Display.get_default()
        if display:
            Gtk.StyleContext.add_provider_for_display(
                display,
                self._theme_provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1,
            )

    def apply_theme(self, t):
        from . import theme as _theme_mod

        self._current_theme = t
        css = _theme_mod.generate_css(t)
        try:
            self._theme_provider.load_from_string(css)
        except AttributeError:
            self._theme_provider.load_from_data(css.encode())

        if self._window is not None:
            self._window.set_opacity(max(0.05, min(1.0, t.window_opacity)))

        if self._theme_save_id is not None:
            GLib.source_remove(self._theme_save_id)
        self._theme_save_id = GLib.timeout_add(500, self._flush_theme_save)

    def _flush_theme_save(self):
        from . import theme as _theme_mod

        _theme_mod.save(self._current_theme)
        self._theme_save_id = None
        return False

    def _start_ipc(self):
        from .ipc import ControlService

        if self._ipc is None:
            self._ipc = ControlService(self._handle_ipc_command)
            self._ipc.start()

    def _on_shutdown(self, _app):
        if self._window is not None:
            self._window.close_rfcomm()
        if self._ipc is not None:
            self._ipc.stop()
            self._ipc = None

    def _primary_device(self, address: str | None = None):
        if self._window is None:
            return None, None
        devices = self._window._nothing_devices
        bt_devices = self._bt.devices if self._bt else {}
        chosen = None
        chosen_bt = None
        if address:
            for path, nd in devices.items():
                if nd.address.lower() == address.lower():
                    return nd, bt_devices.get(path)
        for path, nd in devices.items():
            bt = bt_devices.get(path)
            if bt and bt.connected:
                return nd, bt
            if chosen is None:
                chosen, chosen_bt = nd, bt
        return chosen, chosen_bt

    def _handle_ipc_command(self, payload: dict) -> dict:
        from .cli import format_battery, format_status, format_waybar, resolve_anc, resolve_eq
        from .protocol import ANCMode, CODEC_LDAC

        address = payload.get("device")
        nd, bt = self._primary_device(address)
        name = ""
        if bt is not None:
            name = bt.name
        elif nd is not None:
            name = nd.state.device_name or nd.address
        if nd is None:
            if payload.get("waybar"):
                from .protocol import DeviceState

                text = format_waybar(DeviceState(), name or "Something X", connected=False)
                return {"ok": True, "text": text}
            return {"ok": False, "error": "No connected Nothing device in the running app."}

        if payload.get("anc"):
            mode = resolve_anc(str(payload["anc"]), headphone=nd.is_headphone)
            if mode is None:
                return {"ok": False, "error": f"Unknown ANC value '{payload['anc']}'"}
            nd.set_anc_mode(mode)
        if payload.get("eq"):
            preset = resolve_eq(str(payload["eq"]))
            if preset is None:
                return {"ok": False, "error": f"Unknown EQ preset '{payload['eq']}'"}
            nd.set_eq_preset(preset)
        if payload.get("spatial"):
            nd.set_spatial_mode(str(payload["spatial"]))
        if "bass" in payload:
            bass = payload["bass"]
            if isinstance(bass, dict):
                nd.set_bass_boost(bool(bass.get("enabled", True)), bass.get("level"))
            elif str(bass).lower() in ("off", "0", "false"):
                nd.set_bass_boost(False)
            else:
                try:
                    nd.set_bass_boost(True, int(bass))
                except (TypeError, ValueError):
                    nd.set_bass_boost(True)
        if "latency" in payload:
            nd.set_low_latency(str(payload["latency"]).lower() in ("1", "on", "true", "yes"))
        if "multipoint" in payload:
            nd.set_multipoint(str(payload["multipoint"]).lower() in ("1", "on", "true", "yes"))
        if "wear" in payload:
            nd.set_in_ear_detection(str(payload["wear"]).lower() in ("1", "on", "true", "yes"))
        if payload.get("codec"):
            if not payload.get("confirm_codec"):
                return {
                    "ok": False,
                    "error": "Changing codec reboots the headphones. Re-run with --confirm-codec.",
                }
            codec = str(payload["codec"]).lower()
            nd.set_codec(CODEC_LDAC if codec == "ldac" else 0)

        state = nd.state
        if payload.get("waybar"):
            text = format_waybar(state, name or "Something X", connected=True)
        elif payload.get("status"):
            text = format_status(state, name, nd.address)
        elif payload.get("battery") and not any(
            payload.get(k) for k in ("anc", "eq", "spatial", "bass", "latency", "multipoint", "wear", "codec")
        ):
            text = format_battery(state, name)
        else:
            parts = []
            if payload.get("battery"):
                parts.append(format_battery(state, name))
            if payload.get("anc"):
                parts.append(f"ANC → {ANCMode.LABELS.get(nd.state.anc_mode)}")
            if payload.get("eq"):
                parts.append(f"EQ → {nd.state.eq_preset}")
            if payload.get("spatial"):
                parts.append(f"Spatial → {nd.state.spatial_mode}")
            text = "\n".join(parts) if parts else format_status(state, name, nd.address)
        return {"ok": True, "text": text}

    def _load_css(self):
        provider = Gtk.CssProvider()
        css = _css_path()
        try:
            provider.load_from_path(css)
        except Exception as exc:
            print(f"[app] CSS load failed ({css}): {exc}")

        display = Gdk.Display.get_default()
        if display:
            Gtk.StyleContext.add_provider_for_display(
                display,
                provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )


# ── CLI quick-toggle mode ─────────────────────────────────────────────────────


def _flag_value(argv: list[str], flag: str) -> str | None:
    if flag not in argv:
        return None
    idx = argv.index(flag)
    if idx + 1 < len(argv) and not argv[idx + 1].startswith("--"):
        return argv[idx + 1]
    return ""


def _cli_payload(argv: list[str]) -> dict:
    payload: dict = {}
    if "--device" in argv:
        payload["device"] = _flag_value(argv, "--device")
    if "--battery" in argv:
        payload["battery"] = True
    if "--waybar" in argv:
        payload["waybar"] = True
    if "--status" in argv:
        payload["status"] = True
    for flag, key in (
        ("--anc", "anc"),
        ("--eq", "eq"),
        ("--spatial", "spatial"),
        ("--bass", "bass"),
        ("--latency", "latency"),
        ("--multipoint", "multipoint"),
        ("--wear", "wear"),
        ("--codec", "codec"),
    ):
        if flag in argv:
            payload[key] = _flag_value(argv, flag) or ""
    if "--confirm-codec" in argv:
        payload["confirm_codec"] = True
    return payload


def _run_cli_via_ipc(argv: list[str]) -> int | None:
    from .ipc import instance_running, send_command

    if not instance_running():
        return None
    result = send_command(_cli_payload(argv))
    if result is None:
        return None
    if not result.get("ok"):
        print(result.get("error") or "Running instance could not handle the command.", file=sys.stderr)
        return 1
    text = result.get("text")
    if text:
        print(text)
    return 0


def _run_cli(argv: list[str]) -> int:
    from . import protocol as _proto

    ipc_code = _run_cli_via_ipc(argv)
    if ipc_code is not None:
        return ipc_code

    _proto._QUIET = "--waybar" not in argv
    from .protocol import NothingDevice, ANCMode
    from .cli import format_battery, format_status, format_waybar, resolve_anc, resolve_eq
    from . import profiles

    address = None
    if "--device" in argv:
        idx = argv.index("--device")
        if idx + 1 < len(argv):
            address = argv[idx + 1]

    if address is None:
        address = profiles.get_last_device()

    if address is None:
        if "--waybar" in argv:
            from .protocol import DeviceState

            print(format_waybar(DeviceState(), connected=False))
            return 0
        print(
            "No known device. Open the GUI and connect to a device first,\n"
            "or pass --device AA:BB:CC:DD:EE:FF.",
            file=sys.stderr,
        )
        return 1

    loop = GLib.MainLoop()
    dev = NothingDevice(address)
    exit_code = [0]
    _acted = [False]
    payload = _cli_payload(argv)

    def _act():
        if _acted[0]:
            return False
        _acted[0] = True
        headphone = dev.is_headphone or dev.is_single_unit

        if payload.get("anc"):
            mode = resolve_anc(str(payload["anc"]), headphone=headphone)
            if mode is None:
                print(
                    "Unknown ANC value. Use: off, on, high, mid, low, adaptive, transparency",
                    file=sys.stderr,
                )
                exit_code[0] = 1
            else:
                dev.set_anc_mode(mode)
                if not payload.get("waybar"):
                    print(f"ANC → {ANCMode.LABELS.get(mode)}")

        if payload.get("eq"):
            preset = resolve_eq(str(payload["eq"]))
            if preset is None:
                print(
                    "Unknown EQ preset. Use: balanced, bass, treble, voice, custom, advanced",
                    file=sys.stderr,
                )
                exit_code[0] = 1
            else:
                dev.set_eq_preset(preset)
                if not payload.get("waybar"):
                    print(f"EQ → {preset}")

        if payload.get("spatial"):
            dev.set_spatial_mode(str(payload["spatial"]))
            if not payload.get("waybar"):
                print(f"Spatial → {payload['spatial']}")
        if "bass" in payload:
            raw = str(payload["bass"]).lower()
            if raw in ("off", "0"):
                dev.set_bass_boost(False)
            else:
                try:
                    dev.set_bass_boost(True, int(raw) if raw not in ("on", "1", "") else None)
                except ValueError:
                    dev.set_bass_boost(True)
            if not payload.get("waybar"):
                print(f"Bass Boost → {payload['bass']}")
        if "latency" in payload:
            dev.set_low_latency(str(payload["latency"]).lower() in ("on", "1", "true"))
        if "multipoint" in payload:
            dev.set_multipoint(str(payload["multipoint"]).lower() in ("on", "1", "true"))
        if "wear" in payload:
            dev.set_in_ear_detection(str(payload["wear"]).lower() in ("on", "1", "true"))
        if payload.get("codec"):
            if not payload.get("confirm_codec"):
                print(
                    "Changing codec reboots the headphones. Re-run with --confirm-codec.",
                    file=sys.stderr,
                )
                exit_code[0] = 1
            else:
                dev.set_codec(str(payload["codec"]))
                if not payload.get("waybar"):
                    print(f"Codec → {payload['codec']} (device will reboot)")

        if payload.get("waybar"):
            print(format_waybar(dev.state, dev.state.device_name or "Something X"))
        elif payload.get("status"):
            print(format_status(dev.state, dev.state.device_name, dev.address))
        elif payload.get("battery") and not any(
            payload.get(k) for k in ("anc", "eq", "spatial", "bass", "latency", "multipoint", "wear", "codec")
        ):
            print(format_battery(dev.state, dev.state.device_name))
        elif payload.get("battery"):
            print(format_battery(dev.state, dev.state.device_name))

        GLib.timeout_add(600, loop.quit)
        return False

    def _ready() -> bool:
        s = dev.state
        if payload.get("waybar") or payload.get("battery") or payload.get("status"):
            return s.left_battery >= 0 or s.right_battery >= 0 or s.headphone_battery >= 0
        return dev._activated or s.left_battery >= 0 or s.model_base is not None

    def _on_state_changed(_d):
        if _ready():
            _act()

    def _on_timeout():
        if payload.get("waybar"):
            connected = dev.state.left_battery >= 0 or dev.state.headphone_battery >= 0
            print(format_waybar(dev.state, connected=connected))
            loop.quit()
            return False
        print("Timeout: device did not respond in time.", file=sys.stderr)
        exit_code[0] = 1
        loop.quit()
        return False

    dev.connect("state-changed", _on_state_changed)
    dev.connect_rfcomm()
    GLib.timeout_add(12000, _on_timeout)
    loop.run()
    dev.disconnect_rfcomm()
    return exit_code[0]


def _print_help():
    from . import __version__

    print(
        f"Something X {__version__}\n"
        "\nUsage:\n"
        "  something-x                             launch GUI\n"
        "  something-x --background                start in tray only (no window)\n"
        "  something-x --battery                   print battery levels\n"
        "  something-x --status                    print battery, ANC, EQ, extras\n"
        "  something-x --waybar                    Waybar JSON (text, tooltip, class)\n"
        "  something-x --anc off|high|mid|low|adaptive|transparency\n"
        "  something-x --eq balanced|bass|treble|voice|custom|advanced\n"
        "  something-x --spatial off|fixed|head    Headphone (1) spatial audio\n"
        "  something-x --bass off|1-5              Headphone (1) bass boost\n"
        "  something-x --latency on|off            low latency\n"
        "  something-x --multipoint on|off         dual connection\n"
        "  something-x --wear on|off               wear detection\n"
        "  something-x --codec aac|ldac --confirm-codec\n"
        "  something-x --device AA:BB:CC:DD:EE:FF  target specific device\n"
        "  something-x --version                   print version and exit\n"
        "\nWhen the GUI or tray is already running, CLI commands reuse that\n"
        "RFCOMM session instead of opening a second connection.\n"
    )


def main():
    argv = sys.argv[1:]
    from .cli import CLI_FLAGS

    if "--help" in argv or "-h" in argv:
        _print_help()
        sys.exit(0)

    if "--version" in argv or "-V" in argv:
        from . import __version__

        print(f"something-x {__version__}")
        sys.exit(0)

    if any(f in argv for f in CLI_FLAGS):
        sys.exit(_run_cli(argv))

    start_background = "--background" in argv or "-B" in argv

    clean_argv = [sys.argv[0]] + [a for a in argv if a not in ("--background", "-B")]

    app = SomethingXApplication()
    app._start_background = start_background
    sys.exit(app.run(clean_argv))
