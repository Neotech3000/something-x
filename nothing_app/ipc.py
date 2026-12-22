"""Session D-Bus IPC so CLI / Waybar can talk to a running Something X instance.

The Headphone (1) RFCOMM service accepts only one client. When the GUI or
background tray already holds that connection, CLI flags are forwarded here
instead of opening a second socket (which would fail with EBUSY).
"""

from __future__ import annotations

import json

from gi.repository import Gio, GLib

APP_ID = "com.something.x.omarchy"
OBJECT_PATH = "/com/something/x"
INTERFACE = "com.something.x.Control"

_INTROSPECT_XML = f"""
<node>
  <interface name="{INTERFACE}">
    <method name="Command">
      <arg type="s" name="payload" direction="in"/>
      <arg type="s" name="result" direction="out"/>
    </method>
    <method name="Ping">
      <arg type="s" name="result" direction="out"/>
    </method>
  </interface>
</node>
"""


def instance_running() -> bool:
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        variant = bus.call_sync(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "NameHasOwner",
            GLib.Variant("(s)", (APP_ID,)),
            GLib.VariantType.new("(b)"),
            Gio.DBusCallFlags.NONE,
            1000,
            None,
        )
        return bool(variant.unpack()[0])
    except Exception:
        return False


def send_command(payload: dict, timeout_ms: int = 8000) -> dict | None:
    """Send a command to the running instance. Returns None if no instance."""
    if not instance_running():
        return None
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        variant = bus.call_sync(
            APP_ID,
            OBJECT_PATH,
            INTERFACE,
            "Command",
            GLib.Variant("(s)", (json.dumps(payload),)),
            GLib.VariantType.new("(s)"),
            Gio.DBusCallFlags.NONE,
            timeout_ms,
            None,
        )
        return json.loads(variant.unpack()[0])
    except Exception as exc:
        return {"ok": False, "error": str(exc), "busy": True}


class ControlService:
    """Export Command/Ping on the session bus for the lifetime of the GUI."""

    def __init__(self, handler):
        self._handler = handler
        self._conn: Gio.DBusConnection | None = None
        self._reg_id = 0
        self._owner_id = 0

    def start(self):
        try:
            self._conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            node = Gio.DBusNodeInfo.new_for_xml(_INTROSPECT_XML)
            self._reg_id = self._conn.register_object(
                OBJECT_PATH,
                node.interfaces[0],
                self._on_method,
                None,
                None,
            )
        except Exception as exc:
            print(f"[ipc] failed to export control interface: {exc}")

    def stop(self):
        if self._conn and self._reg_id:
            try:
                self._conn.unregister_object(self._reg_id)
            except Exception:
                pass
            self._reg_id = 0

    def _on_method(self, _conn, _sender, _path, _iface, method, params, invocation):
        try:
            if method == "Ping":
                invocation.return_value(GLib.Variant("(s)", ("ok",)))
                return
            if method == "Command":
                raw = params.unpack()[0]
                payload = json.loads(raw) if raw else {}
                result = self._handler(payload)
                invocation.return_value(GLib.Variant("(s)", (json.dumps(result),)))
                return
            invocation.return_dbus_error(f"{INTERFACE}.UnknownMethod", method)
        except Exception as exc:
            invocation.return_dbus_error(f"{INTERFACE}.Failed", str(exc))
