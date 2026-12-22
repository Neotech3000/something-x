import json
import math
import re
import subprocess
import threading
import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gtk, GLib, PangoCairo

from ..bluetooth import BluetoothDevice, BluetoothManager
from ..protocol import (
    NothingDevice,
    ANCMode,
    EQ_PRESETS,
    CUSTOM_EQ_BANDS,
    CUSTOM_EQ_RANGE,
    ADVANCED_EQ_BANDS,
    ADVANCED_EQ_RANGE,
    HEADPHONE_EQ_PRESETS,
    HP_CONTROL_ACTIONS,
    HP_CONTROL_ACTION_NAMES,
    HP_ROLLER_ACTIONS,
    SPATIAL_OFF,
    SPATIAL_FIXED,
    SPATIAL_HEAD,
    CODEC_AAC,
    CODEC_LDAC,
    is_headphone_name,
)
from .. import profiles


def _mono_font() -> str:
    available = {f.get_name() for f in PangoCairo.FontMap.get_default().list_families()}
    for name in ("JetBrainsMono", "Fira Mono", "DejaVu Sans Mono"):
        if name in available:
            return name
    return "monospace"


_MONO = _mono_font()


def _find_bt_sink(address: str) -> str | None:
    addr_key = address.replace(":", "_").lower()
    try:
        out = subprocess.run(
            ["pactl", "list", "short", "sinks"],
            capture_output=True,
            text=True,
            timeout=2,
        ).stdout
        for line in out.splitlines():
            if addr_key in line.lower():
                parts = line.split("\t")
                if len(parts) >= 2:
                    return parts[1].strip()
    except Exception:
        pass
    return None


def _get_sink_volume(address: str) -> int | None:
    sink = _find_bt_sink(address)
    if not sink:
        return None
    try:
        out = subprocess.run(
            ["pactl", "get-sink-volume", sink],
            capture_output=True,
            text=True,
            timeout=2,
        ).stdout
        m = re.search(r"(\d+)%", out)
        return int(m.group(1)) if m else None
    except Exception:
        return None


def _set_sink_volume(address: str, pct: int):
    sink = _find_bt_sink(address)
    if not sink:
        return
    try:
        subprocess.run(
            ["pactl", "set-sink-volume", sink, f"{pct}%"],
            capture_output=True,
            timeout=2,
        )
    except Exception:
        pass


def _battery_color(pct: int) -> tuple[float, float, float]:
    if pct < 0:
        return (0.18, 0.18, 0.18)
    if pct <= 20:
        return (0.91, 0.32, 0.32)
    if pct <= 50:
        return (0.94, 0.75, 0.25)
    return (0.56, 0.87, 0.45)


class EarbudVisual(Gtk.DrawingArea):
    def __init__(self):
        super().__init__()
        self.set_size_request(340, 190)
        self.set_draw_func(self._draw)
        self._left = -1
        self._right = -1
        self._case = -1
        self._left_wearing = False
        self._right_wearing = False

    def update(
        self, left: int, right: int, case: int, left_wearing: bool = False, right_wearing: bool = False
    ):
        self._left, self._right, self._case = left, right, case
        self._left_wearing, self._right_wearing = left_wearing, right_wearing
        self.queue_draw()

    def _draw(self, _area, cr, width, height):
        cx = width / 2
        cy = height / 2 - 8
        self._draw_bud(cr, cx - 92, cy, self._left, "L", self._left_wearing)
        self._draw_bud(cr, cx + 92, cy, self._right, "R", self._right_wearing)
        self._draw_case(cr, cx, cy + 54, self._case)

    def _draw_bud(self, cr, cx, cy, pct, label, wearing: bool = False):
        R = 42
        r = 29
        bc = _battery_color(pct) if pct >= 0 else (0.18, 0.18, 0.18)

        # outer diffuse glow — 4 layers for softer falloff
        for i in range(4):
            rg = cairo.RadialGradient(cx, cy, R - 2, cx, cy, R + 14 + i * 9)
            rg.add_color_stop_rgba(0, *bc, 0.088 - i * 0.018)
            rg.add_color_stop_rgba(1, *bc, 0)
            cr.set_source(rg)
            cr.arc(cx, cy, R + 14 + i * 9, 0, 2 * math.pi)
            cr.fill()

        # body: radial gradient for sphere depth
        body = cairo.RadialGradient(cx - R * 0.28, cy - R * 0.28, R * 0.08, cx, cy, R)
        body.add_color_stop_rgba(0, 0.24, 0.24, 0.24, 1.0)
        body.add_color_stop_rgba(0.7, 0.10, 0.10, 0.10, 1.0)
        body.add_color_stop_rgba(1, 0.04, 0.04, 0.04, 1.0)
        cr.set_source(body)
        cr.arc(cx, cy, R, 0, 2 * math.pi)
        cr.fill()

        # battery track (dim full ring)
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.07)
        cr.set_line_width(6)
        cr.arc(cx, cy, R - 3, 0, 2 * math.pi)
        cr.stroke()

        # battery arc bloom (wider, low alpha — behind the main arc)
        if pct > 0:
            angle_end = -math.pi / 2 + (pct / 100) * 2 * math.pi
            cr.set_source_rgba(*bc, 0.18)
            cr.set_line_width(10)
            cr.set_line_cap(cairo.LineCap.ROUND)
            cr.arc(cx, cy, R - 3, -math.pi / 2, angle_end)
            cr.stroke()

            # battery arc (solid colored progress on top)
            cr.set_source_rgba(*bc, 1.0)
            cr.set_line_width(6)
            cr.set_line_cap(cairo.LineCap.ROUND)
            cr.arc(cx, cy, R - 3, -math.pi / 2, angle_end)
            cr.stroke()

        # inner circle: radial gradient for glass depth
        inner = cairo.RadialGradient(cx - r * 0.32, cy - r * 0.32, r * 0.06, cx, cy, r)
        inner.add_color_stop_rgba(0, 0.17, 0.17, 0.17, 1.0)
        inner.add_color_stop_rgba(1, 0.03, 0.03, 0.03, 1.0)
        cr.set_source(inner)
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        cr.fill()

        # specular hot-spot (small point light in upper-left)
        spec = cairo.RadialGradient(cx - r * 0.42, cy - r * 0.42, 0, cx - r * 0.42, cy - r * 0.42, r * 0.40)
        spec.add_color_stop_rgba(0, 1.0, 1.0, 1.0, 0.10)
        spec.add_color_stop_rgba(1, 1.0, 1.0, 1.0, 0.0)
        cr.set_source(spec)
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        cr.fill()

        # glass highlight arc — primary crescent
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.12)
        cr.set_line_width(4)
        cr.set_line_cap(cairo.LineCap.ROUND)
        cr.arc(cx, cy, r - 4, math.pi * 1.05, math.pi * 1.72)
        cr.stroke()

        # glass highlight arc — secondary (fainter, tighter)
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.05)
        cr.set_line_width(2.5)
        cr.set_line_cap(cairo.LineCap.ROUND)
        cr.arc(cx, cy, r - 9, math.pi * 1.15, math.pi * 1.62)
        cr.stroke()

        # percentage text
        cr.set_source_rgba(1.0, 1.0, 1.0, 1.0 if pct >= 0 else 0.22)
        cr.select_font_face(_MONO, cairo.FontSlant.NORMAL, cairo.FontWeight.BOLD)
        text = f"{pct}%" if pct >= 0 else "—"
        cr.set_font_size(13 if pct >= 0 else 17)
        te = cr.text_extents(text)
        cr.move_to(cx - te.width / 2 - te.x_bearing, cy - te.height / 2 - te.y_bearing)
        cr.show_text(text)

        # in-ear indicator dot (always rendered; glows red when wearing)
        dot_y = cy + R + 8
        if wearing:
            rg = cairo.RadialGradient(cx, dot_y, 0, cx, dot_y, 9)
            rg.add_color_stop_rgba(0, 0.87, 0.18, 0.18, 0.26)
            rg.add_color_stop_rgba(1, 0.87, 0.18, 0.18, 0.0)
            cr.set_source(rg)
            cr.arc(cx, dot_y, 9, 0, 2 * math.pi)
            cr.fill()
            cr.set_source_rgba(0.87, 0.18, 0.18, 0.9)
        else:
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.07)
        cr.arc(cx, dot_y, 3, 0, 2 * math.pi)
        cr.fill()

        # L / R label below
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.20)
        cr.select_font_face(_MONO, cairo.FontSlant.NORMAL, cairo.FontWeight.BOLD)
        cr.set_font_size(9)
        te = cr.text_extents(label)
        cr.move_to(cx - te.width / 2 - te.x_bearing, cy + R + 20)
        cr.show_text(label)

    def _draw_case(self, cr, cx, cy, pct):
        R = 20
        bc = _battery_color(pct) if pct >= 0 else (0.18, 0.18, 0.18)

        # outer diffuse glow — 2 layers
        for i in range(2):
            rg = cairo.RadialGradient(cx, cy, R - 1, cx, cy, R + 14 + i * 9)
            rg.add_color_stop_rgba(0, *bc, 0.08 - i * 0.03)
            rg.add_color_stop_rgba(1, *bc, 0)
            cr.set_source(rg)
            cr.arc(cx, cy, R + 14 + i * 9, 0, 2 * math.pi)
            cr.fill()

        # body
        body = cairo.RadialGradient(cx - R * 0.28, cy - R * 0.28, R * 0.08, cx, cy, R)
        body.add_color_stop_rgba(0, 0.22, 0.22, 0.22, 1.0)
        body.add_color_stop_rgba(1, 0.05, 0.05, 0.05, 1.0)
        cr.set_source(body)
        cr.arc(cx, cy, R, 0, 2 * math.pi)
        cr.fill()

        # battery track
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.07)
        cr.set_line_width(4)
        cr.arc(cx, cy, R - 2, 0, 2 * math.pi)
        cr.stroke()

        # battery arc bloom (wider, lower alpha)
        if pct > 0:
            angle_end = -math.pi / 2 + (pct / 100) * 2 * math.pi
            cr.set_source_rgba(*bc, 0.16)
            cr.set_line_width(7)
            cr.set_line_cap(cairo.LineCap.ROUND)
            cr.arc(cx, cy, R - 2, -math.pi / 2, angle_end)
            cr.stroke()

            # battery arc (solid)
            cr.set_source_rgba(*bc, 1.0)
            cr.set_line_width(4)
            cr.set_line_cap(cairo.LineCap.ROUND)
            cr.arc(cx, cy, R - 2, -math.pi / 2, angle_end)
            cr.stroke()

        # specular hot-spot
        spec = cairo.RadialGradient(cx - R * 0.42, cy - R * 0.42, 0, cx - R * 0.42, cy - R * 0.42, R * 0.48)
        spec.add_color_stop_rgba(0, 1.0, 1.0, 1.0, 0.10)
        spec.add_color_stop_rgba(1, 1.0, 1.0, 1.0, 0.0)
        cr.set_source(spec)
        cr.arc(cx, cy, R, 0, 2 * math.pi)
        cr.fill()

        # glass highlight
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.11)
        cr.set_line_width(3)
        cr.set_line_cap(cairo.LineCap.ROUND)
        cr.arc(cx, cy, R - 4, math.pi * 1.05, math.pi * 1.72)
        cr.stroke()

        # percentage text
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.72 if pct >= 0 else 0.20)
        cr.select_font_face(_MONO, cairo.FontSlant.NORMAL, cairo.FontWeight.NORMAL)
        cr.set_font_size(9)
        text = f"{pct}%" if pct >= 0 else "—"
        te = cr.text_extents(text)
        cr.move_to(cx - te.width / 2 - te.x_bearing, cy - te.height / 2 - te.y_bearing)
        cr.show_text(text)

        # CASE label
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.18)
        cr.select_font_face(_MONO, cairo.FontSlant.NORMAL, cairo.FontWeight.BOLD)
        cr.set_font_size(8)
        te = cr.text_extents("CASE")
        cr.move_to(cx - te.width / 2 - te.x_bearing, cy + R + 14)
        cr.show_text("CASE")


class HeadphoneVisual(Gtk.DrawingArea):
    """Over-ear silhouette with a single battery ring, charging and wear state."""

    def __init__(self):
        super().__init__()
        self.set_size_request(340, 190)
        self.set_draw_func(self._draw)
        self._pct = -1
        self._charging = False
        self._wearing = False

    def update(self, pct: int, charging: bool = False, wearing: bool = False):
        self._pct = pct
        self._charging = charging
        self._wearing = wearing
        self.queue_draw()

    def _draw(self, _area, cr, width, height):
        cx = width / 2
        cy = height / 2 - 4
        pct = self._pct
        bc = _battery_color(pct) if pct >= 0 else (0.18, 0.18, 0.18)

        # headband
        cr.set_source_rgba(0.16, 0.16, 0.16, 1.0)
        cr.set_line_width(10)
        cr.set_line_cap(cairo.LineCap.ROUND)
        cr.arc(cx, cy + 8, 62, math.pi * 1.08, math.pi * 1.92)
        cr.stroke()
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.08)
        cr.set_line_width(3)
        cr.arc(cx, cy + 8, 62, math.pi * 1.12, math.pi * 1.88)
        cr.stroke()

        self._draw_cup(cr, cx - 78, cy + 18, 34)
        self._draw_cup(cr, cx + 78, cy + 18, 34)

        R = 46
        for i in range(4):
            rg = cairo.RadialGradient(cx, cy, R - 2, cx, cy, R + 14 + i * 9)
            rg.add_color_stop_rgba(0, *bc, 0.088 - i * 0.018)
            rg.add_color_stop_rgba(1, *bc, 0)
            cr.set_source(rg)
            cr.arc(cx, cy, R + 14 + i * 9, 0, 2 * math.pi)
            cr.fill()

        body = cairo.RadialGradient(cx - R * 0.28, cy - R * 0.28, R * 0.08, cx, cy, R)
        body.add_color_stop_rgba(0, 0.24, 0.24, 0.24, 1.0)
        body.add_color_stop_rgba(0.7, 0.10, 0.10, 0.10, 1.0)
        body.add_color_stop_rgba(1, 0.04, 0.04, 0.04, 1.0)
        cr.set_source(body)
        cr.arc(cx, cy, R, 0, 2 * math.pi)
        cr.fill()

        cr.set_source_rgba(1.0, 1.0, 1.0, 0.07)
        cr.set_line_width(6)
        cr.arc(cx, cy, R - 3, 0, 2 * math.pi)
        cr.stroke()

        if pct > 0:
            angle_end = -math.pi / 2 + (pct / 100) * 2 * math.pi
            cr.set_source_rgba(*bc, 0.18)
            cr.set_line_width(10)
            cr.set_line_cap(cairo.LineCap.ROUND)
            cr.arc(cx, cy, R - 3, -math.pi / 2, angle_end)
            cr.stroke()
            cr.set_source_rgba(*bc, 1.0)
            cr.set_line_width(6)
            cr.arc(cx, cy, R - 3, -math.pi / 2, angle_end)
            cr.stroke()

        cr.set_source_rgba(1.0, 1.0, 1.0, 1.0 if pct >= 0 else 0.22)
        cr.select_font_face(_MONO, cairo.FontSlant.NORMAL, cairo.FontWeight.BOLD)
        text = f"{pct}%" if pct >= 0 else "—"
        cr.set_font_size(14 if pct >= 0 else 17)
        te = cr.text_extents(text)
        cr.move_to(cx - te.width / 2 - te.x_bearing, cy - te.height / 2 - te.y_bearing - 4)
        cr.show_text(text)

        status = []
        if self._charging:
            status.append("CHARGING")
        if self._wearing:
            status.append("WORN")
        label = " · ".join(status) if status else "HEADPHONE"
        cr.set_source_rgba(0.87, 0.18, 0.18, 0.9) if self._wearing else cr.set_source_rgba(1, 1, 1, 0.28)
        cr.set_font_size(9)
        te = cr.text_extents(label)
        cr.move_to(cx - te.width / 2 - te.x_bearing, cy + 16)
        cr.show_text(label)

    def _draw_cup(self, cr, cx, cy, r):
        body = cairo.RadialGradient(cx - r * 0.3, cy - r * 0.3, r * 0.1, cx, cy, r)
        body.add_color_stop_rgba(0, 0.20, 0.20, 0.20, 1.0)
        body.add_color_stop_rgba(1, 0.05, 0.05, 0.05, 1.0)
        cr.set_source(body)
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        cr.fill()
        cr.set_source_rgba(1, 1, 1, 0.08)
        cr.set_line_width(2)
        cr.arc(cx, cy, r - 6, 0, 2 * math.pi)
        cr.stroke()


def _section(label: str) -> Gtk.Label:
    lbl = Gtk.Label(label=label)
    lbl.add_css_class("section-label")
    lbl.set_xalign(0)
    return lbl


def _settings_row(title: str, subtitle: str = "", right_widget: Gtk.Widget | None = None) -> Gtk.Box:
    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    row.add_css_class("settings-row")

    text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    text.set_hexpand(True)

    t = Gtk.Label(label=title)
    t.add_css_class("settings-row-title")
    t.set_xalign(0)
    text.append(t)

    if subtitle:
        s = Gtk.Label(label=subtitle)
        s.add_css_class("settings-row-subtitle")
        s.set_xalign(0)
        text.append(s)

    row.append(text)
    if right_widget:
        row.append(right_widget)
    return row


class DevicePage(Gtk.Box):
    def __init__(
        self,
        bt_device: BluetoothDevice,
        bt_manager: BluetoothManager,
        nothing_dev: NothingDevice | None = None,
    ):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._bt_device = bt_device
        self._bt = bt_manager
        self._nothing_dev: NothingDevice | None = None
        self._nd_handlers: list[int] = []
        self._anc_buttons: list[tuple[int, Gtk.Button]] = []
        self._eq_buttons: list[tuple[str, Gtk.Button]] = []
        self._updating_ui = False
        self._vol_debounce_id: int | None = None
        self._custom_eq_debounce_id: int | None = None
        self._custom_eq_scales: dict[str, Gtk.Scale] = {}
        self._custom_eq_labels: dict[str, Gtk.Label] = {}
        self._custom_eq_handlers: dict[str, int] = {}
        self._adv_eq_scales: dict[int, Gtk.Scale] = {}
        self._adv_eq_labels: dict[int, Gtk.Label] = {}
        self._adv_eq_handlers: dict[int, int] = {}
        self._adv_eq_debounce_id: int | None = None
        self._vol_handler: int | None = None
        named = getattr(bt_device, "is_headphone", False) or is_headphone_name(bt_device.name)
        self._headphone_ui = bool(named)
        self._bt_conn_handler = bt_manager.connect("device-connected", self._on_bt_device_connected)
        self._bt_disc_handler = bt_manager.connect("device-disconnected", self._on_bt_device_disconnected)
        self._build()
        if bt_device.is_nothing:
            self._connect_nothing(nothing_dev)
        if bt_device.connected:
            GLib.timeout_add(800, self._query_volume)

    def _build(self):
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)

        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.add_css_class("nothing-page")
        scroll.set_child(page)
        self.append(scroll)

        self._visual = HeadphoneVisual() if self._headphone_ui else EarbudVisual()
        self._visual.set_margin_top(16)
        self._visual.set_margin_bottom(8)
        page.append(self._visual)

        conn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        conn_box.set_halign(Gtk.Align.CENTER)
        conn_box.set_margin_bottom(4)

        self._conn_label = Gtk.Label()
        conn_box.append(self._conn_label)
        self._update_status_label()

        if self._bt_device.battery is not None:
            bat_lbl = Gtk.Label(label=f"  {self._bt_device.battery}%")
            bat_lbl.add_css_class("battery-pct")
            conn_box.append(bat_lbl)

        page.append(conn_box)

        if self._bt_device.is_nothing:
            self._build_nothing_controls(page)

        disc_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        disc_row.set_halign(Gtk.Align.CENTER)
        disc_row.set_margin_top(24)
        disc_row.set_margin_bottom(8)

        self._conn_btn = Gtk.Button()
        self._update_conn_button()
        self._conn_btn.connect("clicked", self._on_conn_btn_clicked)
        disc_row.append(self._conn_btn)
        page.append(disc_row)

    def _build_nothing_controls(self, page: Gtk.Box):
        page.append(_section("SOUND MODE"))

        anc_outer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        anc_outer.set_margin_bottom(4)
        anc_container = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        anc_container.add_css_class("anc-container")
        anc_container.set_hexpand(True)

        anc_modes = (
            [
                (ANCMode.OFF, "Off"),
                (ANCMode.TRANSPARENCY, "Transparency"),
                (ANCMode.LOW, "Low"),
                (ANCMode.MID, "Mid"),
                (ANCMode.HIGH, "High"),
                (ANCMode.ADAPTIVE, "Adaptive"),
            ]
            if self._headphone_ui
            else [
                (ANCMode.OFF, "Off"),
                (ANCMode.NOISE_CANCELLATION, "Noise Cancellation"),
                (ANCMode.TRANSPARENCY, "Transparency"),
            ]
        )
        if self._headphone_ui:
            anc_container.set_homogeneous(False)
        for mode, label in anc_modes:
            btn = Gtk.Button(label=label)
            btn.add_css_class("anc-button")
            btn.set_hexpand(True)
            btn.connect("clicked", self._on_anc_clicked, mode)
            anc_container.append(btn)
            self._anc_buttons.append((mode, btn))

        anc_outer.append(anc_container)
        page.append(anc_outer)

        page.append(_section("EQUALIZER"))

        eq_flow = Gtk.FlowBox()
        eq_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        eq_flow.set_column_spacing(8)
        eq_flow.set_row_spacing(8)
        eq_flow.set_max_children_per_line(4)
        eq_flow.set_margin_bottom(4)

        self._eq_flow = eq_flow
        self._populate_eq_buttons(list(HEADPHONE_EQ_PRESETS if self._headphone_ui else EQ_PRESETS))

        page.append(eq_flow)

        # Only meaningful while the Custom listening mode is selected, so the
        # whole block is hidden otherwise (and on models without listening
        # modes, which have no such curve).
        self._custom_eq_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self._custom_eq_box.set_margin_bottom(4)
        self._custom_eq_box.append(_section("CUSTOM CURVE"))
        for band_name, freq in CUSTOM_EQ_BANDS:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            name_lbl = Gtk.Label(label=f"{band_name} · {freq} Hz")
            name_lbl.add_css_class("info-value")
            name_lbl.set_xalign(0)
            name_lbl.set_width_chars(15)
            scale = Gtk.Scale.new_with_range(
                Gtk.Orientation.HORIZONTAL, CUSTOM_EQ_RANGE[0], CUSTOM_EQ_RANGE[1], 1
            )
            scale.set_hexpand(True)
            scale.set_draw_value(False)
            scale.add_css_class("volume-slider")
            val_lbl = Gtk.Label(label="0")
            val_lbl.add_css_class("volume-label")
            val_lbl.set_width_chars(3)
            val_lbl.set_xalign(1)
            handler = scale.connect("value-changed", self._on_custom_eq_changed)
            row.append(name_lbl)
            row.append(scale)
            row.append(val_lbl)
            self._custom_eq_box.append(row)
            self._custom_eq_scales[band_name] = scale
            self._custom_eq_labels[band_name] = val_lbl
            self._custom_eq_handlers[band_name] = handler
        self._custom_eq_box.set_visible(False)
        page.append(self._custom_eq_box)

        self._adv_eq_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self._adv_eq_box.set_margin_bottom(4)
        self._adv_eq_box.append(_section("ADVANCED EQ"))
        for freq in ADVANCED_EQ_BANDS:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            name_lbl = Gtk.Label(label=f"{freq} Hz")
            name_lbl.add_css_class("info-value")
            name_lbl.set_xalign(0)
            name_lbl.set_width_chars(10)
            scale = Gtk.Scale.new_with_range(
                Gtk.Orientation.HORIZONTAL, ADVANCED_EQ_RANGE[0], ADVANCED_EQ_RANGE[1], 1
            )
            scale.set_hexpand(True)
            scale.set_draw_value(False)
            scale.add_css_class("volume-slider")
            val_lbl = Gtk.Label(label="0")
            val_lbl.add_css_class("volume-label")
            val_lbl.set_width_chars(3)
            val_lbl.set_xalign(1)
            handler = scale.connect("value-changed", self._on_adv_eq_changed)
            row.append(name_lbl)
            row.append(scale)
            row.append(val_lbl)
            self._adv_eq_box.append(row)
            self._adv_eq_scales[freq] = scale
            self._adv_eq_labels[freq] = val_lbl
            self._adv_eq_handlers[freq] = handler
        self._adv_eq_box.set_visible(False)
        page.append(self._adv_eq_box)

        self._hp_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._build_headphone_controls(self._hp_box)
        self._hp_box.set_visible(self._headphone_ui)
        page.append(self._hp_box)

        page.append(_section("VOLUME"))

        vol_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        vol_row.set_margin_bottom(4)

        self._vol_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        self._vol_scale.set_hexpand(True)
        self._vol_scale.set_draw_value(False)
        self._vol_scale.add_css_class("volume-slider")
        self._vol_scale.set_value(70)
        self._vol_handler = self._vol_scale.connect("value-changed", self._on_volume_changed)

        self._vol_label = Gtk.Label(label="70%")
        self._vol_label.add_css_class("volume-label")
        self._vol_label.set_width_chars(4)
        self._vol_label.set_xalign(1)

        vol_row.append(self._vol_scale)
        vol_row.append(self._vol_label)
        page.append(vol_row)

        page.append(_section("SETTINGS"))

        settings_group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        settings_group.add_css_class("settings-group")
        settings_group.set_margin_bottom(4)

        self._in_ear_switch = Gtk.Switch()
        self._in_ear_switch.set_active(True)
        self._in_ear_switch.set_valign(Gtk.Align.CENTER)
        self._in_ear_switch.connect("state-set", self._on_in_ear_toggled)
        settings_group.append(
            _settings_row(
                "Wear Detection" if self._headphone_ui else "In-Ear Detection",
                "Pause when the headphones are removed"
                if self._headphone_ui
                else "Pause when earbuds are removed",
                self._in_ear_switch,
            )
        )

        self._auto_pause_switch = Gtk.Switch()
        self._auto_pause_switch.set_active(
            profiles.get_notify_prefs(self._bt_device.address).get("wear_mpris", False)
        )
        self._auto_pause_switch.set_valign(Gtk.Align.CENTER)
        self._auto_pause_switch.connect("state-set", self._on_auto_pause_toggled)
        settings_group.append(
            _settings_row(
                "Auto-Pause",
                "Pause/resume media with wear detection",
                self._auto_pause_switch,
            )
        )

        page.append(settings_group)

        page.append(_section("NOTIFICATIONS"))

        notif_group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        notif_group.add_css_class("settings-group")
        notif_group.set_margin_bottom(4)

        notify_prefs = profiles.get_notify_prefs(self._bt_device.address)

        self._notif_battery_switch = Gtk.Switch()
        self._notif_battery_switch.set_active(notify_prefs.get("battery_low", True))
        self._notif_battery_switch.set_valign(Gtk.Align.CENTER)
        self._notif_battery_switch.connect("state-set", self._on_notif_battery_toggled)
        notif_group.append(
            _settings_row("Battery Low", "Alert when battery drops below 20%", self._notif_battery_switch)
        )

        self._notif_connect_switch = Gtk.Switch()
        self._notif_connect_switch.set_active(notify_prefs.get("connect", True))
        self._notif_connect_switch.set_valign(Gtk.Align.CENTER)
        self._notif_connect_switch.connect("state-set", self._on_notif_connect_toggled)
        notif_group.append(
            _settings_row("Connected", "Alert when device connects", self._notif_connect_switch)
        )

        self._notif_disconnect_switch = Gtk.Switch()
        self._notif_disconnect_switch.set_active(notify_prefs.get("disconnect", True))
        self._notif_disconnect_switch.set_valign(Gtk.Align.CENTER)
        self._notif_disconnect_switch.connect("state-set", self._on_notif_disconnect_toggled)
        notif_group.append(
            _settings_row("Disconnected", "Alert when device disconnects", self._notif_disconnect_switch)
        )

        page.append(notif_group)

        page.append(_section("DEVICE INFO"))

        info_group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        info_group.add_css_class("settings-group")
        info_group.set_margin_bottom(4)

        nick_entry = Gtk.Entry()
        nick_entry.set_hexpand(True)
        nick_entry.set_valign(Gtk.Align.CENTER)
        saved_nick = profiles.get_nickname(self._bt_device.address)
        if saved_nick:
            nick_entry.set_text(saved_nick)
        nick_entry.set_placeholder_text(self._bt_device.name)
        nick_entry.connect("activate", self._on_nickname_activate)
        nick_entry.connect("notify::has-focus", self._on_nickname_focus_lost)
        self._nick_entry = nick_entry
        info_group.append(_settings_row("Nickname", right_widget=nick_entry))

        self._fw_label = Gtk.Label(label="—")
        self._fw_label.add_css_class("info-value")
        self._fw_label.set_xalign(1)
        info_group.append(_settings_row("Firmware", right_widget=self._fw_label))

        self._sn_label = Gtk.Label(label="—")
        self._sn_label.add_css_class("info-value")
        self._sn_label.set_xalign(1)
        info_group.append(_settings_row("Serial Number", right_widget=self._sn_label))

        addr_val = Gtk.Label(label=self._bt_device.address)
        addr_val.add_css_class("info-value")
        addr_val.set_xalign(1)
        info_group.append(_settings_row("Address", right_widget=addr_val))

        io_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        io_box.set_margin_top(4)

        export_btn = Gtk.Button(label="Export Profile")
        export_btn.add_css_class("settings-row-action")
        export_btn.set_hexpand(True)
        export_btn.connect("clicked", self._on_export_clicked)

        import_btn = Gtk.Button(label="Import Profile")
        import_btn.add_css_class("settings-row-action")
        import_btn.set_hexpand(True)
        import_btn.connect("clicked", self._on_import_clicked)

        io_box.append(export_btn)
        io_box.append(import_btn)
        info_group.append(io_box)

        page.append(info_group)

        self._sync_anc_ui(ANCMode.OFF)
        self._sync_eq_ui("Balanced")

    def _pill_row(
        self, options: list[tuple[str, str]], on_click
    ) -> tuple[Gtk.Box, list[tuple[str, Gtk.Button]]]:
        outer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        outer.set_margin_bottom(4)
        container = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        container.add_css_class("anc-container")
        container.set_hexpand(True)
        buttons: list[tuple[str, Gtk.Button]] = []
        for key, label in options:
            btn = Gtk.Button(label=label)
            btn.add_css_class("anc-button")
            btn.set_hexpand(True)
            btn.connect("clicked", on_click, key)
            container.append(btn)
            buttons.append((key, btn))
        outer.append(container)
        return outer, buttons

    def _build_headphone_controls(self, page: Gtk.Box):
        page.append(_section("SPATIAL AUDIO"))
        row, self._spatial_buttons = self._pill_row(
            [(SPATIAL_OFF, "Off"), (SPATIAL_FIXED, "Fixed"), (SPATIAL_HEAD, "Head Tracking")],
            self._on_spatial_clicked,
        )
        page.append(row)

        page.append(_section("BASS BOOST"))
        bass_group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        bass_group.add_css_class("settings-group")
        self._bass_switch = Gtk.Switch()
        self._bass_switch.set_valign(Gtk.Align.CENTER)
        self._bass_switch.connect("state-set", self._on_bass_toggled)
        bass_group.append(_settings_row("Bass Boost", "Enhance low frequencies", self._bass_switch))
        self._bass_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 1, 5, 1)
        self._bass_scale.set_hexpand(True)
        self._bass_scale.set_draw_value(False)
        self._bass_scale.add_css_class("volume-slider")
        self._bass_scale.set_value(1)
        self._bass_handler = self._bass_scale.connect("value-changed", self._on_bass_level_changed)
        self._bass_label = Gtk.Label(label="1")
        self._bass_label.add_css_class("volume-label")
        bass_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        bass_row.set_hexpand(True)
        bass_row.append(self._bass_scale)
        bass_row.append(self._bass_label)
        bass_group.append(_settings_row("Level", "1 – 5", bass_row))
        page.append(bass_group)

        page.append(_section("HEADPHONE"))
        hp_group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        hp_group.add_css_class("settings-group")

        self._latency_switch = Gtk.Switch()
        self._latency_switch.set_valign(Gtk.Align.CENTER)
        self._latency_switch.connect("state-set", self._on_latency_toggled)
        hp_group.append(_settings_row("Low Latency", "Reduce audio delay", self._latency_switch))

        self._multipoint_switch = Gtk.Switch()
        self._multipoint_switch.set_valign(Gtk.Align.CENTER)
        self._multipoint_switch.connect("state-set", self._on_multipoint_toggled)
        hp_group.append(_settings_row("Multipoint", "Connect to two devices", self._multipoint_switch))

        codec_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        codec_box.add_css_class("anc-container")
        self._codec_buttons: list[tuple[int, Gtk.Button]] = []
        for codec, label in ((CODEC_AAC, "AAC"), (CODEC_LDAC, "LDAC")):
            btn = Gtk.Button(label=label)
            btn.add_css_class("anc-button")
            btn.connect("clicked", self._on_codec_clicked, codec)
            codec_box.append(btn)
            self._codec_buttons.append((codec, btn))
        hp_group.append(_settings_row("Codec", "Changing codec reboots the headphones", codec_box))
        page.append(hp_group)

        page.append(_section("CONTROLS"))
        ctrl_group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        ctrl_group.add_css_class("settings-group")
        action_labels = list(HP_CONTROL_ACTIONS)
        self._button_press_dd = Gtk.DropDown.new_from_strings(action_labels)
        self._button_press_dd.connect("notify::selected", self._on_control_changed, "button_press")
        ctrl_group.append(_settings_row("Button press", right_widget=self._button_press_dd))
        self._button_hold_dd = Gtk.DropDown.new_from_strings(action_labels)
        self._button_hold_dd.connect("notify::selected", self._on_control_changed, "button_hold")
        ctrl_group.append(_settings_row("Button hold", right_widget=self._button_hold_dd))
        roller_labels = list(HP_ROLLER_ACTIONS)
        self._roller_hold_dd = Gtk.DropDown.new_from_strings(roller_labels)
        self._roller_hold_dd.connect("notify::selected", self._on_control_changed, "roller_hold")
        ctrl_group.append(_settings_row("Roller hold", "Press and hold the roller", self._roller_hold_dd))
        page.append(ctrl_group)

    def _update_conn_button(self):
        self._conn_btn.set_sensitive(True)
        if self._bt_device.connected:
            self._conn_btn.set_label("DISCONNECT")
            self._conn_btn.remove_css_class("connect-button")
            self._conn_btn.remove_css_class("connecting-button")
            self._conn_btn.add_css_class("disconnect-button")
        else:
            self._conn_btn.set_label("CONNECT")
            self._conn_btn.remove_css_class("disconnect-button")
            self._conn_btn.remove_css_class("connecting-button")
            self._conn_btn.add_css_class("connect-button")

    def _update_status_label(self):
        if self._bt_device.connected:
            self._conn_label.set_label("● Connected")
            self._conn_label.remove_css_class("status-disconnected")
            self._conn_label.add_css_class("status-connected")
        else:
            self._conn_label.set_label("○ Disconnected")
            self._conn_label.remove_css_class("status-connected")
            self._conn_label.add_css_class("status-disconnected")

    def cleanup(self):
        if self._nothing_dev:
            for h in self._nd_handlers:
                try:
                    self._nothing_dev.disconnect(h)
                except Exception:
                    pass
            self._nd_handlers = []
        self._bt.disconnect(self._bt_conn_handler)
        self._bt.disconnect(self._bt_disc_handler)

    def _connect_nothing(self, existing: NothingDevice | None):
        if existing is not None:
            self._nothing_dev = existing
        else:
            self._nothing_dev = NothingDevice(self._bt_device.address, name=self._bt_device.name)
            if self._bt_device.connected:
                self._nothing_dev.connect_rfcomm()

        self._nd_handlers = [
            self._nothing_dev.connect("state-changed", self._on_state_changed),
            self._nothing_dev.connect("connected", self._on_rfcomm_connected),
            self._nothing_dev.connect("disconnected", self._on_rfcomm_disconnected),
        ]
        if self._nothing_dev.rfcomm_connected:
            self._on_state_changed(self._nothing_dev)
            GLib.timeout_add(800, self._query_volume)

    def _on_state_changed(self, dev: NothingDevice):
        state = dev.state
        headphone = self._headphone_ui or dev.is_single_unit
        if headphone and not isinstance(self._visual, HeadphoneVisual):
            # Model confirmed after the page was built from a generic name.
            self._headphone_ui = True
        if isinstance(self._visual, HeadphoneVisual):
            pct = state.headphone_battery if state.headphone_battery >= 0 else state.left_battery
            self._visual.update(pct, state.headphone_charging or state.left_charging, state.headphone_wearing)
        else:
            self._visual.update(
                state.left_battery,
                state.right_battery,
                state.case_battery,
                state.left_wearing,
                state.right_wearing,
            )
        self._sync_anc_ui(state.anc_mode)
        presets = list(dev.eq_preset_map())
        if presets != getattr(self, "_eq_presets_shown", None):
            self._populate_eq_buttons(presets)
        self._sync_eq_ui(state.eq_preset)
        if hasattr(self, "_custom_eq_box"):
            show_custom = (dev.uses_listening_mode or dev.is_headphone) and state.eq_preset == "Custom"
            self._custom_eq_box.set_visible(show_custom)
            if show_custom and self._custom_eq_debounce_id is None:
                self._apply_custom_eq_display(state.custom_eq)
        if hasattr(self, "_adv_eq_box"):
            show_adv = dev.is_headphone and (state.eq_preset == "Advanced" or state.advanced_eq_enabled)
            self._adv_eq_box.set_visible(show_adv)
            if show_adv and self._adv_eq_debounce_id is None:
                self._apply_adv_eq_display(state.advanced_eq)
        if hasattr(self, "_hp_box"):
            self._hp_box.set_visible(dev.is_headphone or self._headphone_ui)
            if dev.is_headphone or self._headphone_ui:
                self._sync_headphone_ui(state)
        self._updating_ui = True
        if hasattr(self, "_in_ear_switch"):
            self._in_ear_switch.set_active(state.in_ear_detection)
        self._updating_ui = False
        if hasattr(self, "_fw_label"):
            self._fw_label.set_label(state.firmware_version or "—")
            self._sn_label.set_label(state.serial_number or "—")

    def _on_rfcomm_connected(self, _dev):
        GLib.timeout_add(800, self._query_volume)

    def _on_rfcomm_disconnected(self, _dev):
        pass

    def _query_volume(self):
        def _run():
            pct = _get_sink_volume(self._bt_device.address)
            if pct is not None:
                GLib.idle_add(self._apply_vol_display, pct)

        threading.Thread(target=_run, daemon=True).start()
        return False

    def _apply_vol_display(self, pct: int):
        if not hasattr(self, "_vol_scale") or self._vol_handler is None:
            return
        self._vol_scale.handler_block(self._vol_handler)
        self._vol_scale.set_value(pct)
        self._vol_label.set_label(f"{pct}%")
        self._vol_scale.handler_unblock(self._vol_handler)

    def _on_volume_changed(self, scale: Gtk.Scale):
        pct = int(scale.get_value())
        self._vol_label.set_label(f"{pct}%")
        if self._vol_debounce_id is not None:
            GLib.source_remove(self._vol_debounce_id)
        self._vol_debounce_id = GLib.timeout_add(150, self._do_set_volume, pct)

    def _do_set_volume(self, pct: int):
        self._vol_debounce_id = None
        threading.Thread(target=_set_sink_volume, args=(self._bt_device.address, pct), daemon=True).start()
        return False

    def _sync_anc_ui(self, active_mode: int):
        supported = self._nothing_dev.state.supported_anc_modes if self._nothing_dev else None
        for mode, btn in self._anc_buttons:
            btn.set_visible(supported is None or mode in supported)
            if mode == active_mode:
                btn.add_css_class("active")
            else:
                btn.remove_css_class("active")

    def _on_custom_eq_changed(self, _scale):
        for band_name, scale in self._custom_eq_scales.items():
            self._custom_eq_labels[band_name].set_label(f"{int(scale.get_value()):+d}")
        if self._custom_eq_debounce_id is not None:
            GLib.source_remove(self._custom_eq_debounce_id)
        self._custom_eq_debounce_id = GLib.timeout_add(250, self._do_set_custom_eq)

    def _do_set_custom_eq(self):
        self._custom_eq_debounce_id = None
        if self._nothing_dev:
            vals = {n: int(s.get_value()) for n, s in self._custom_eq_scales.items()}
            self._nothing_dev.set_custom_eq(vals["Bass"], vals["Mid"], vals["Treble"])
        return False

    def _apply_custom_eq_display(self, values: tuple[int, int, int]):
        for (band_name, _freq), value in zip(CUSTOM_EQ_BANDS, values, strict=True):
            scale = self._custom_eq_scales[band_name]
            scale.handler_block(self._custom_eq_handlers[band_name])
            scale.set_value(value)
            scale.handler_unblock(self._custom_eq_handlers[band_name])
            self._custom_eq_labels[band_name].set_label(f"{int(value):+d}")

    def _populate_eq_buttons(self, presets: list[str]):
        """(Re)build the preset buttons. Which presets exist depends on the
        model, which is only known once the device reports its serial."""
        if hasattr(self._eq_flow, "remove_all"):
            self._eq_flow.remove_all()
        else:  # GTK < 4.12
            while (child := self._eq_flow.get_first_child()) is not None:
                self._eq_flow.remove(child)
        self._eq_buttons = []
        for preset in presets:
            btn = Gtk.Button(label=preset)
            btn.add_css_class("eq-button")
            btn.connect("clicked", self._on_eq_clicked, preset)
            self._eq_flow.append(btn)
            self._eq_buttons.append((preset, btn))
        self._eq_presets_shown = list(presets)

    def _sync_eq_ui(self, active_preset: str):
        for preset, btn in self._eq_buttons:
            if preset == active_preset:
                btn.add_css_class("active")
            else:
                btn.remove_css_class("active")

    def _save_nickname(self):
        if not hasattr(self, "_nick_entry"):
            return
        text = self._nick_entry.get_text().strip()
        profiles.set_nickname(self._bt_device.address, text or None)

    def _on_nickname_activate(self, _entry):
        self._save_nickname()

    def _on_nickname_focus_lost(self, entry, _param):
        if not entry.has_focus():
            self._save_nickname()

    def _on_auto_pause_toggled(self, _switch, state: bool):
        profiles.set_notify_prefs(self._bt_device.address, {"wear_mpris": state})
        return False

    def _on_notif_battery_toggled(self, _switch, state: bool):
        profiles.set_notify_prefs(self._bt_device.address, {"battery_low": state})
        return False

    def _on_notif_connect_toggled(self, _switch, state: bool):
        profiles.set_notify_prefs(self._bt_device.address, {"connect": state})
        return False

    def _on_notif_disconnect_toggled(self, _switch, state: bool):
        profiles.set_notify_prefs(self._bt_device.address, {"disconnect": state})
        return False

    def _on_export_clicked(self, _btn):
        dialog = Gtk.FileChooserNative(
            title="Export Profile",
            transient_for=self.get_root(),
            action=Gtk.FileChooserAction.SAVE,
        )
        dialog.set_current_name(f"something-x-{self._bt_device.address.replace(':', '-')}.json")
        dialog.connect("response", self._on_export_response, dialog)
        dialog.show()

    def _on_export_response(self, _dialog, response: int, dialog: Gtk.FileChooserNative):
        if response != Gtk.ResponseType.ACCEPT:
            return
        gfile = dialog.get_file()
        if not gfile:
            return
        path = gfile.get_path()
        data = profiles.export_profile(self._bt_device.address)
        try:
            with open(path, "w") as f:
                json.dump(data, f, indent=2)
        except Exception as exc:
            print(f"[device] export failed: {exc}")

    def _on_import_clicked(self, _btn):
        dialog = Gtk.FileChooserNative(
            title="Import Profile",
            transient_for=self.get_root(),
            action=Gtk.FileChooserAction.OPEN,
        )
        filt = Gtk.FileFilter()
        filt.set_name("JSON files")
        filt.add_mime_type("application/json")
        filt.add_pattern("*.json")
        dialog.add_filter(filt)
        dialog.connect("response", self._on_import_response, dialog)
        dialog.show()

    def _on_import_response(self, _dialog, response: int, dialog: Gtk.FileChooserNative):
        if response != Gtk.ResponseType.ACCEPT:
            return
        gfile = dialog.get_file()
        if not gfile:
            return
        path = gfile.get_path()
        try:
            with open(path) as f:
                data = json.load(f)
            profiles.import_profile(self._bt_device.address, data)
            self._reload_notif_switches()
            if hasattr(self, "_nick_entry"):
                nick = profiles.get_nickname(self._bt_device.address)
                self._nick_entry.set_text(nick or "")
        except Exception as exc:
            print(f"[device] import failed: {exc}")

    def _reload_notif_switches(self):
        if not hasattr(self, "_notif_battery_switch"):
            return
        prefs = profiles.get_notify_prefs(self._bt_device.address)
        self._notif_battery_switch.set_active(prefs.get("battery_low", True))
        self._notif_connect_switch.set_active(prefs.get("connect", True))
        self._notif_disconnect_switch.set_active(prefs.get("disconnect", True))

    def _on_anc_clicked(self, _btn, mode: int):
        self._sync_anc_ui(mode)
        if self._nothing_dev:
            self._nothing_dev.set_anc_mode(mode)

    def _on_eq_clicked(self, _btn, preset: str):
        self._sync_eq_ui(preset)
        if self._nothing_dev:
            self._nothing_dev.set_eq_preset(preset)

    def _sync_headphone_ui(self, state):
        self._updating_ui = True
        for key, btn in getattr(self, "_spatial_buttons", []):
            if key == state.spatial_mode:
                btn.add_css_class("active")
            else:
                btn.remove_css_class("active")
        if hasattr(self, "_bass_switch"):
            self._bass_switch.set_active(state.bass_enabled)
            if self._bass_handler is not None:
                self._bass_scale.handler_block(self._bass_handler)
                self._bass_scale.set_value(state.bass_level)
                self._bass_scale.handler_unblock(self._bass_handler)
            self._bass_label.set_label(str(state.bass_level))
        if hasattr(self, "_latency_switch"):
            self._latency_switch.set_active(state.low_latency)
        if hasattr(self, "_multipoint_switch"):
            self._multipoint_switch.set_active(state.multipoint)
        for codec, btn in getattr(self, "_codec_buttons", []):
            if codec == state.codec:
                btn.add_css_class("active")
            else:
                btn.remove_css_class("active")
        self._select_dropdown(
            getattr(self, "_button_press_dd", None), HP_CONTROL_ACTION_NAMES, state.button_press_action
        )
        self._select_dropdown(
            getattr(self, "_button_hold_dd", None), HP_CONTROL_ACTION_NAMES, state.button_hold_action
        )
        roller_names = {v: k for k, v in HP_ROLLER_ACTIONS.items()}
        self._select_dropdown(getattr(self, "_roller_hold_dd", None), roller_names, state.roller_hold_action)
        self._updating_ui = False

    def _select_dropdown(self, dropdown, names: dict, action: int):
        if dropdown is None:
            return
        label = names.get(action)
        if not label:
            return
        model = dropdown.get_model()
        for i in range(model.get_n_items()):
            if model.get_string(i) == label:
                dropdown.set_selected(i)
                return

    def _on_spatial_clicked(self, _btn, mode: str):
        if self._nothing_dev:
            self._nothing_dev.set_spatial_mode(mode)

    def _on_bass_toggled(self, _switch, state: bool):
        if self._updating_ui:
            return False
        if self._nothing_dev:
            self._nothing_dev.set_bass_boost(state)
        return False

    def _on_bass_level_changed(self, scale: Gtk.Scale):
        level = int(scale.get_value())
        self._bass_label.set_label(str(level))
        if self._updating_ui or not self._nothing_dev:
            return
        enabled = self._bass_switch.get_active() if hasattr(self, "_bass_switch") else True
        self._nothing_dev.set_bass_boost(enabled or True, level)

    def _on_latency_toggled(self, _switch, state: bool):
        if self._updating_ui:
            return False
        if self._nothing_dev:
            self._nothing_dev.set_low_latency(state)
        return False

    def _on_multipoint_toggled(self, _switch, state: bool):
        if self._updating_ui:
            return False
        if self._nothing_dev:
            self._nothing_dev.set_multipoint(state)
        return False

    def _on_codec_clicked(self, _btn, codec: int):
        if self._nothing_dev and self._nothing_dev.state.codec == codec:
            return
        dialog = Gtk.AlertDialog()
        dialog.set_message("Change codec?")
        dialog.set_detail("Switching AAC/LDAC reboots the headphones and drops the connection briefly.")
        dialog.set_buttons(["Cancel", "Change codec"])
        dialog.set_cancel_button(0)
        dialog.set_default_button(1)
        dialog.choose(self.get_root(), None, self._on_codec_confirmed, codec)

    def _on_codec_confirmed(self, dialog, result, codec: int):
        try:
            idx = dialog.choose_finish(result)
        except Exception:
            return
        if idx == 1 and self._nothing_dev:
            self._nothing_dev.set_codec(codec)

    def _on_control_changed(self, dropdown, _pspec, slot: str):
        if self._updating_ui or not self._nothing_dev:
            return
        item = dropdown.get_selected_item()
        if item is None:
            return
        self._nothing_dev.set_control_action(slot, item.get_string())

    def _on_adv_eq_changed(self, _scale):
        for freq, scale in self._adv_eq_scales.items():
            self._adv_eq_labels[freq].set_label(f"{int(scale.get_value()):+d}")
        if self._adv_eq_debounce_id is not None:
            GLib.source_remove(self._adv_eq_debounce_id)
        self._adv_eq_debounce_id = GLib.timeout_add(250, self._do_set_adv_eq)

    def _do_set_adv_eq(self):
        self._adv_eq_debounce_id = None
        if self._nothing_dev:
            gains = [int(self._adv_eq_scales[f].get_value()) for f in ADVANCED_EQ_BANDS]
            self._nothing_dev.set_advanced_eq(gains)
        return False

    def _apply_adv_eq_display(self, values: tuple[int, ...]):
        for freq, value in zip(ADVANCED_EQ_BANDS, values, strict=False):
            scale = self._adv_eq_scales[freq]
            scale.handler_block(self._adv_eq_handlers[freq])
            scale.set_value(value)
            scale.handler_unblock(self._adv_eq_handlers[freq])
            self._adv_eq_labels[freq].set_label(f"{int(value):+d}")

    def _on_in_ear_toggled(self, switch: Gtk.Switch, state: bool):
        if self._updating_ui:
            return False
        if self._nothing_dev:
            self._nothing_dev.set_in_ear_detection(state)
        return False

    def _on_conn_btn_clicked(self, _btn):
        if self._bt_device.connected:
            self._bt.disconnect_device(self._bt_device.path)
        else:
            self._conn_btn.set_label("CONNECTING…")
            self._conn_btn.set_sensitive(False)
            self._conn_btn.remove_css_class("connect-button")
            self._conn_btn.add_css_class("connecting-button")
            self._bt.connect_device(self._bt_device.path, on_error=self._on_connect_failed)

    def _on_connect_failed(self):
        self._update_conn_button()

    def _on_bt_device_connected(self, _manager, path: str):
        if path != self._bt_device.path:
            return
        self._update_conn_button()
        self._update_status_label()
        if self._nothing_dev:
            from .. import profiles

            profiles.set_last_device(self._bt_device.address)
            self._nothing_dev.connect_rfcomm()

    def _on_bt_device_disconnected(self, _manager, path: str):
        if path != self._bt_device.path:
            return
        self._update_conn_button()
        self._update_status_label()
