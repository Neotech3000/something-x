import subprocess
import threading
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw

from . import profiles
from .bluetooth import BluetoothDevice, BluetoothManager
from .protocol import NothingDevice
from .pages.device import DevicePage
from .pages.home import HomePage


def _send_notify(summary: str, body: str, icon: str = "audio-headphones"):
    threading.Thread(
        target=subprocess.run,
        args=(["notify-send", "-i", icon, summary, body],),
        kwargs={"capture_output": True},
        daemon=True,
    ).start()


class SomethingXWindow(Adw.ApplicationWindow):
    def __init__(self, bt_manager: BluetoothManager, **kwargs):
        super().__init__(**kwargs)
        self.set_default_size(840, 660)
        self.set_resizable(True)
        self._bt = bt_manager
        self._nothing_devices: dict[str, NothingDevice] = {}
        self._bt_conn_handler = bt_manager.connect("device-connected", self._on_bt_connected)
        self._bt_disc_handler = bt_manager.connect("device-disconnected", self._on_bt_disconnected)
        self.connect("map", self._on_map)
        self.connect("unmap", self._on_unmap)
        self._build()
        self._autoconnect_existing()

    def _on_map(self, *_args):
        from .protocol import set_ui_visible

        set_ui_visible(True)
        for nd in self._nothing_devices.values():
            nd.resume_wear_poll()

    def _on_unmap(self, *_args):
        from .protocol import set_ui_visible

        set_ui_visible(False)
        for nd in self._nothing_devices.values():
            nd.stop_wear_poll()

    def _autoconnect_existing(self):
        for dev in self._bt.get_nothing_devices():
            if dev.connected:
                self._start_nothing_device(dev.path, dev.address, dev.name)

    def _start_nothing_device(self, path: str, address: str, name: str = ""):
        if path in self._nothing_devices:
            return
        nd = NothingDevice(address, name=name)
        self._nothing_devices[path] = nd
        nd.connect_rfcomm()

    def connected_nothing_device(self):
        for path, nd in self._nothing_devices.items():
            bt = self._bt.devices.get(path)
            if bt and bt.connected:
                return nd, bt
        if self._nothing_devices:
            path, nd = next(iter(self._nothing_devices.items()))
            return nd, self._bt.devices.get(path)
        return None, None

    def _on_bt_connected(self, _mgr, path: str):
        dev = self._bt.devices.get(path)
        if dev and dev.is_nothing:
            self._start_nothing_device(path, dev.address, dev.name)
            if profiles.get_notify_prefs(dev.address).get("connect", True):
                name = profiles.get_nickname(dev.address) or dev.name
                _send_notify("Something X", f"{name} connected")

    def _on_bt_disconnected(self, _mgr, path: str):
        dev = self._bt.devices.get(path)
        nd = self._nothing_devices.pop(path, None)
        if nd:
            nd.disconnect_rfcomm()
        if dev and dev.is_nothing:
            if profiles.get_notify_prefs(dev.address).get("disconnect", True):
                name = profiles.get_nickname(dev.address) or dev.name
                _send_notify("Something X", f"{name} disconnected")

    def _build(self):
        overlay = Gtk.Overlay()

        # Background layer — CSS blur applies here only, not to content
        bg = Gtk.Box()
        bg.set_vexpand(True)
        bg.set_hexpand(True)
        bg.add_css_class("app-background")
        overlay.set_child(bg)

        nav = Adw.NavigationView()
        overlay.add_overlay(nav)
        overlay.set_measure_overlay(nav, True)
        overlay.set_clip_overlay(nav, True)
        self.set_content(overlay)
        self._nav = nav
        nav.push(self._make_home_nav_page())

    def _pack_quit_button(self, header: Adw.HeaderBar):
        btn = Gtk.Button()
        btn.add_css_class("nx-icon-btn")
        btn.set_child(Gtk.Image.new_from_icon_name("application-exit-symbolic"))
        btn.set_tooltip_text("Quit Something X")
        btn.set_action_name("app.quit")
        header.pack_end(btn)

    def close_rfcomm(self):
        for nd in list(self._nothing_devices.values()):
            nd.disconnect_rfcomm()
        self._nothing_devices.clear()

    def _make_home_nav_page(self) -> Adw.NavigationPage:
        nav_page = Adw.NavigationPage()
        nav_page.set_tag("home")
        nav_page.set_title("Something X")

        toolbar_view = Adw.ToolbarView()

        header = Adw.HeaderBar()
        header.add_css_class("nothing-header")
        header.set_show_title(False)
        self._pack_quit_button(header)
        toolbar_view.add_top_bar(header)

        home_page = HomePage(bt_manager=self._bt, nothing_devices=self._nothing_devices)
        home_page.connect("device-selected", self._on_device_selected)
        home_page.connect("open-theme", lambda *_: self._open_theme_page(None))
        home_page.connect("open-bluetooth", lambda *_: self._open_bt_settings(None))
        toolbar_view.set_content(home_page)

        nav_page.set_child(toolbar_view)
        return nav_page

    def _make_device_nav_page(self, bt_device: BluetoothDevice) -> Adw.NavigationPage:
        nav_page = Adw.NavigationPage()
        nav_page.set_tag("device")
        nav_page.set_title(bt_device.name)

        toolbar_view = Adw.ToolbarView()

        header = Adw.HeaderBar()
        header.add_css_class("nothing-header")
        self._pack_quit_button(header)
        toolbar_view.add_top_bar(header)

        nothing_dev = self._nothing_devices.get(bt_device.path)
        device_page = DevicePage(bt_device=bt_device, bt_manager=self._bt, nothing_dev=nothing_dev)
        toolbar_view.set_content(device_page)

        nav_page.set_child(toolbar_view)
        nav_page.connect("hidden", lambda _: device_page.cleanup())
        return nav_page

    def _open_theme_page(self, _btn):
        if self._nav.find_page("theme"):
            return
        self._nav.push(self._make_theme_nav_page())

    def _make_theme_nav_page(self) -> Adw.NavigationPage:
        nav_page = Adw.NavigationPage()
        nav_page.set_tag("theme")
        nav_page.set_title("Appearance")

        toolbar_view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.add_css_class("nothing-header")
        self._pack_quit_button(header)
        toolbar_view.add_top_bar(header)

        app = self.get_application()
        from .pages.theme import ThemePage

        theme_page = ThemePage(
            theme=app._current_theme,
            on_change=app.apply_theme,
        )
        toolbar_view.set_content(theme_page)
        nav_page.set_child(toolbar_view)
        return nav_page

    def _on_device_selected(self, _home, bt_device: BluetoothDevice):
        # Dashboard lives on the My devices page; keep the signal for compatibility.
        return

    def _open_bt_settings(self, _btn):
        import subprocess

        for cmd in (
            ["blueman-manager"],
            ["gnome-control-center", "bluetooth"],
            ["xdg-open", "settings://bluetooth"],
        ):
            try:
                subprocess.Popen(cmd, start_new_session=True)
                return
            except FileNotFoundError:
                continue
