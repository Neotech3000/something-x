import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GLib, GObject

from .. import profiles
from ..assets import headphone_picture
from ..bluetooth import BluetoothDevice, BluetoothManager, device_icon_name
from ..protocol import resolve_colorway
from .device import DevicePage


class HomePage(Gtk.Box):
    __gsignals__ = {
        "device-selected": (GObject.SignalFlags.RUN_FIRST, None, (GObject.TYPE_PYOBJECT,)),
        "open-theme": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "open-bluetooth": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self, bt_manager: BluetoothManager, nothing_devices: dict | None = None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._bt = bt_manager
        self._nothing_devices = nothing_devices if nothing_devices is not None else {}
        self._scanning = False
        self._selected: BluetoothDevice | None = None
        self._device_page: DevicePage | None = None
        self._chips: list[tuple[str, Gtk.Button]] = []
        self._state_nd = None
        self._state_handler = 0
        self._build()
        bt_manager.connect("devices-changed", self._on_devices_changed)
        self._refresh()

    def _build(self):
        self.add_css_class("nx-page")

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        header.set_margin_top(8)
        header.set_margin_bottom(8)
        title = Gtk.Label(label="My devices")
        title.add_css_class("nx-title")
        title.set_xalign(0)
        title.set_hexpand(True)
        header.append(title)

        profile = Gtk.Button()
        profile.add_css_class("nx-icon-btn")
        profile.set_child(Gtk.Image.new_from_icon_name("avatar-default-symbolic"))
        profile.connect("clicked", lambda *_: self.emit("open-theme"))
        header.append(profile)
        self.append(header)

        strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        strip.set_margin_bottom(8)
        self._strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self._strip.set_hexpand(True)
        strip.append(self._strip)
        add = Gtk.Button()
        add.add_css_class("nx-icon-btn")
        add.set_child(Gtk.Image.new_from_icon_name("list-add-symbolic"))
        add.connect("clicked", self._on_scan_clicked)
        strip.append(add)
        self.append(strip)

        self._body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._body.set_vexpand(True)
        self.append(self._body)

        self._empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self._empty.set_valign(Gtk.Align.CENTER)
        self._empty.set_vexpand(True)
        empty_title = Gtk.Label(label="No devices")
        empty_title.add_css_class("nx-device-name")
        empty_sub = Gtk.Label(label="Pair a Nothing device, then tap + to scan")
        empty_sub.add_css_class("nx-muted")
        self._empty.append(empty_title)
        self._empty.append(empty_sub)
        self._body.append(self._empty)

        self._bt_warning = Gtk.Label(label="Bluetooth unavailable — is bluetoothd running?")
        self._bt_warning.add_css_class("nx-muted")
        self._bt_warning.set_visible(not self._bt.available)
        self.append(self._bt_warning)

    def _clear(self, box: Gtk.Box):
        while True:
            child = box.get_first_child()
            if child is None:
                break
            box.remove(child)

    def _refresh(self):
        devices = [d for d in self._bt.get_all() if d.is_nothing]
        self._clear(self._strip)
        self._chips = []
        for dev in devices:
            chip = Gtk.Button()
            chip.add_css_class("nx-device-chip")
            overlay = Gtk.Overlay()
            thumb = None
            if getattr(dev, "is_headphone", False):
                thumb = headphone_picture(36, 36, self._colorway_for(dev))
            if thumb is not None:
                thumb.set_hexpand(False)
                overlay.set_child(thumb)
            else:
                icon = Gtk.Image.new_from_icon_name(device_icon_name(dev))
                icon.set_pixel_size(22)
                overlay.set_child(icon)
            if dev.connected:
                dot = Gtk.Box()
                dot.add_css_class("nx-connected-dot")
                dot.set_halign(Gtk.Align.END)
                dot.set_valign(Gtk.Align.START)
                overlay.add_overlay(dot)
            chip.set_child(overlay)
            chip.set_tooltip_text(dev.name)
            chip.connect("clicked", self._on_chip, dev)
            if self._selected and self._selected.path == dev.path:
                chip.add_css_class("selected")
            self._strip.append(chip)
            self._chips.append((dev.path, chip))

        if not devices:
            self._show_empty()
            return

        preferred = None
        if self._selected:
            preferred = next((d for d in devices if d.path == self._selected.path), None)
        if preferred is None:
            preferred = next((d for d in devices if d.connected), devices[0])
        self._select(preferred)

    def _disconnect_state(self):
        if self._state_nd is not None and self._state_handler:
            try:
                self._state_nd.disconnect(self._state_handler)
            except Exception:
                pass
        self._state_nd = None
        self._state_handler = 0

    def _show_empty(self):
        self._disconnect_state()
        if self._device_page:
            self._device_page.cleanup()
            self._device_page = None
        self._clear(self._body)
        self._body.append(self._empty)
        self._selected = None

    def _on_chip(self, _btn, device: BluetoothDevice):
        self._select(device)

    def _select(self, device: BluetoothDevice):
        same = self._selected and self._selected.path == device.path and self._device_page
        self._selected = device
        for path, chip in self._chips:
            if path == device.path:
                chip.add_css_class("selected")
            else:
                chip.remove_css_class("selected")
        if same:
            return
        self._disconnect_state()
        if self._device_page:
            self._device_page.cleanup()
        self._clear(self._body)
        nothing = self._nothing_devices.get(device.path)
        self._device_page = DevicePage(bt_device=device, bt_manager=self._bt, nothing_dev=nothing)
        if nothing is not None:
            self._state_nd = nothing
            self._state_handler = nothing.connect("state-changed", self._on_device_state)
        self._body.append(self._device_page)
        self.emit("device-selected", device)

    def _on_device_state(self, _dev):
        # Colorway can arrive after the first chip paint; refresh thumbnails only.
        selected = self._selected
        self._refresh_thumbs()
        if selected is not None:
            self._selected = selected

    def _refresh_thumbs(self):
        devices = {d.path: d for d in self._bt.get_all() if d.is_nothing}
        for path, chip in self._chips:
            dev = devices.get(path)
            if dev is None or not getattr(dev, "is_headphone", False):
                continue
            overlay = chip.get_child()
            if overlay is None:
                continue
            child = overlay.get_child()
            if child is not None and hasattr(child, "set_colorway"):
                child.set_colorway(self._colorway_for(dev))

    def _colorway_for(self, device: BluetoothDevice) -> str:
        nothing = self._nothing_devices.get(device.path)
        state = nothing.state if nothing is not None else None
        detected = getattr(state, "detected_colorway", None)
        serial = getattr(state, "serial_number", None)
        return resolve_colorway(profiles.get_colorway(device.address), detected, serial) or "white"

    def _on_devices_changed(self, _manager):
        self._refresh()

    def _on_scan_clicked(self, _btn):
        if self._scanning:
            self.emit("open-bluetooth")
            return
        self._scanning = True
        self._bt.start_discovery()
        GLib.timeout_add_seconds(30, self._scan_done)

    def _scan_done(self):
        self._scanning = False
        self._refresh()
        return False
