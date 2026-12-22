import os
import dbus
import dbus.service
import dbus.mainloop.glib
from gi.repository import GLib, GObject

from .bluetooth import BluetoothManager, device_icon_name

_ITEM_IFACE = "org.kde.StatusNotifierItem"
_WATCHER_IFACE = "org.kde.StatusNotifierWatcher"
_WATCHER_SERVICE = "org.kde.StatusNotifierWatcher"
_ITEM_PATH = "/StatusNotifierItem"
_MENU_IFACE = "com.canonical.dbusmenu"
_MENU_PATH = "/MenuBar"
MENU_OPEN_ID = 1
MENU_QUIT_ID = 2

_EMPTY_PIXMAPS = dbus.Array([], signature="(iiay)")


def dispatch_tray_menu(item_id: int, on_show, on_quit):
    """Route a tray menu click. Quit must fully exit, matching the header button."""
    if item_id == MENU_OPEN_ID and on_show:
        on_show()
    elif item_id == MENU_QUIT_ID and on_quit:
        on_quit()


class _DBusMenu(dbus.service.Object):
    def __init__(self, bus_name, on_show, on_quit):
        super().__init__(bus_name, _MENU_PATH)
        self._on_show = on_show
        self._on_quit = on_quit

    def _item(self, item_id: int, label: str):
        props = dbus.Dictionary(
            {
                "label": dbus.String(label),
                "enabled": dbus.Boolean(True),
                "visible": dbus.Boolean(True),
            },
            signature="sv",
        )
        return dbus.Struct(
            (dbus.Int32(item_id), props, dbus.Array([], signature="v")),
            signature="ia{sv}av",
        )

    @dbus.service.method(_MENU_IFACE, in_signature="iias", out_signature="u(ia{sv}av)")
    def GetLayout(self, parent_id, _depth, _names):
        children = dbus.Array(
            [
                dbus.Variant(self._item(MENU_OPEN_ID, "Open")),
                dbus.Variant(self._item(MENU_QUIT_ID, "Quit")),
            ],
            signature="v",
        )
        root_props = dbus.Dictionary({"children-display": dbus.String("submenu")}, signature="sv")
        layout = dbus.Struct(
            (dbus.Int32(0), root_props, children),
            signature="ia{sv}av",
        )
        return dbus.UInt32(1), layout

    @dbus.service.method(_MENU_IFACE, in_signature="aias", out_signature="a(ia{sv})")
    def GetGroupProperties(self, ids, _names):
        labels = {MENU_OPEN_ID: "Open", MENU_QUIT_ID: "Quit"}
        result = []
        for item_id in ids or labels:
            label = labels.get(int(item_id))
            if not label:
                continue
            props = dbus.Dictionary(
                {
                    "label": dbus.String(label),
                    "enabled": dbus.Boolean(True),
                    "visible": dbus.Boolean(True),
                },
                signature="sv",
            )
            result.append(dbus.Struct((dbus.Int32(int(item_id)), props), signature="ia{sv}"))
        return result

    @dbus.service.method(_MENU_IFACE, in_signature="isvu", out_signature="")
    def Event(self, item_id, event_id, _data, _timestamp):
        if str(event_id) == "clicked":
            GLib.idle_add(dispatch_tray_menu, int(item_id), self._on_show, self._on_quit)

    @dbus.service.method(_MENU_IFACE, in_signature="i", out_signature="b")
    def AboutToShow(self, _item_id):
        return False

    @dbus.service.method(_MENU_IFACE, in_signature="is", out_signature="v")
    def GetProperty(self, item_id, name):
        if name == "label":
            return dbus.String("Quit" if int(item_id) == MENU_QUIT_ID else "Open")
        return dbus.String("")


class _SNIItem(dbus.service.Object):
    def __init__(self, bus, service_name, on_activate, on_quit):
        bus_name = dbus.service.BusName(service_name, bus)
        super().__init__(bus_name, _ITEM_PATH)
        self._on_activate = on_activate
        self._on_quit = on_quit
        self._menu = _DBusMenu(bus_name, on_activate, on_quit)
        self._icon_name = "audio-headphones"
        self._tooltip_title = "Something X"
        self._tooltip_body = ""

    # ── SNI methods ────────────────────────────────────────────────────────────

    @dbus.service.method(_ITEM_IFACE, in_signature="ii")
    def Activate(self, x, y):
        GLib.idle_add(self._on_activate)

    @dbus.service.method(_ITEM_IFACE, in_signature="ii")
    def SecondaryActivate(self, x, y):
        pass

    @dbus.service.method(_ITEM_IFACE, in_signature="ii")
    def ContextMenu(self, x, y):
        pass

    @dbus.service.method(_ITEM_IFACE, in_signature="is")
    def Scroll(self, delta, orientation):
        pass

    # ── SNI signals ───────────────────────────────────────────────────────────

    @dbus.service.signal(_ITEM_IFACE)
    def NewIcon(self):
        pass

    @dbus.service.signal(_ITEM_IFACE)
    def NewToolTip(self):
        pass

    @dbus.service.signal(_ITEM_IFACE, signature="s")
    def NewStatus(self, status):
        pass

    # ── D-Bus Properties ──────────────────────────────────────────────────────

    @dbus.service.method(dbus.PROPERTIES_IFACE, in_signature="ss", out_signature="v")
    def Get(self, interface, prop):
        return self._props()[prop]

    @dbus.service.method(dbus.PROPERTIES_IFACE, in_signature="s", out_signature="a{sv}")
    def GetAll(self, interface):
        return self._props()

    def _props(self):
        tooltip = dbus.Struct(
            (
                dbus.String(""),
                _EMPTY_PIXMAPS,
                dbus.String(self._tooltip_title),
                dbus.String(self._tooltip_body),
            ),
            signature="sa(iiay)ss",
        )
        return {
            "Id": dbus.String("something-x"),
            "Category": dbus.String("Hardware"),
            "Title": dbus.String("Something X"),
            "Status": dbus.String("Active"),
            "WindowId": dbus.UInt32(0),
            "IconName": dbus.String(self._icon_name),
            "IconPixmap": _EMPTY_PIXMAPS,
            "OverlayIconName": dbus.String(""),
            "OverlayIconPixmap": _EMPTY_PIXMAPS,
            "AttentionIconName": dbus.String(""),
            "AttentionIconPixmap": _EMPTY_PIXMAPS,
            "AttentionMovieName": dbus.String(""),
            "ToolTip": tooltip,
            "ItemIsMenu": dbus.Boolean(False),
            "Menu": dbus.ObjectPath(_MENU_PATH),
        }

    # ── update helpers ────────────────────────────────────────────────────────

    def set_icon(self, icon_name: str):
        if icon_name != self._icon_name:
            self._icon_name = icon_name
            self.NewIcon()

    def set_tooltip(self, title: str, body: str):
        self._tooltip_title = title
        self._tooltip_body = body
        self.NewToolTip()


class SomethingXTray(GObject.Object):
    """StatusNotifierItem tray icon. Shows battery on hover; icon adapts to device type."""

    def __init__(self, bt_manager: BluetoothManager, on_show_window, window=None, on_quit=None):
        super().__init__()
        self._bt = bt_manager
        self._on_show = on_show_window
        self._on_quit = on_quit
        self._window = window
        self._item: _SNIItem | None = None
        self._nd_handler = 0
        self._watched = None
        self._setup()
        bt_manager.connect("devices-changed", self._on_devices_changed)

    def _setup(self):
        try:
            dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
            bus = dbus.SessionBus()
            service_name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
            self._item = _SNIItem(bus, service_name, self._on_show, self._quit_from_tray)
            try:
                watcher = bus.get_object(_WATCHER_SERVICE, "/StatusNotifierWatcher")
                dbus.Interface(watcher, _WATCHER_IFACE).RegisterStatusNotifierItem(service_name)
            except dbus.exceptions.DBusException:
                pass  # watcher not running; item is still exported on the bus
        except Exception as exc:
            print(f"[tray] SNI setup failed: {exc}")

    def _quit_from_tray(self):
        if self._on_quit:
            self._on_quit()

    def shutdown(self):
        if self._item is not None:
            try:
                self._item.remove_from_connection()
            except Exception:
                pass
            self._item = None

    def _watch_protocol(self, nd):
        if nd is self._watched:
            return
        if self._watched is not None and self._nd_handler:
            try:
                self._watched.disconnect(self._nd_handler)
            except Exception:
                pass
        self._watched = nd
        self._nd_handler = 0
        if nd is not None:
            self._nd_handler = nd.connect("state-changed", lambda *_: self._on_devices_changed(self._bt))

    def _on_devices_changed(self, _manager):
        if not self._item:
            return
        from .cli import format_battery
        from .protocol import ANCMode

        nothing_devs = self._bt.get_nothing_devices()
        connected = [d for d in nothing_devs if d.connected]
        nd = None
        if self._window is not None:
            nd, _bt = self._window.connected_nothing_device()
        self._watch_protocol(nd)
        if connected:
            dev = connected[0]
            parts = [dev.name]
            if nd is not None:
                batt = format_battery(nd.state, dev.name)
                if batt and batt != "No battery data received.":
                    parts.append(batt)
                anc = ANCMode.LABELS.get(nd.state.anc_mode)
                if anc:
                    parts.append(f"ANC: {anc}")
            elif dev.battery is not None:
                parts.append(f"{dev.battery}%")
            self._item.set_tooltip("Something X", "\n".join(parts) if parts else "Connected")
            self._item.set_icon(device_icon_name(dev))
        else:
            # fall back to first paired Nothing device, or generic icon
            paired = nothing_devs[0] if nothing_devs else None
            icon = device_icon_name(paired) if paired else "audio-headphones"
            self._item.set_tooltip("Something X", "No devices connected")
            self._item.set_icon(icon)
