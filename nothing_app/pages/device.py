import json
import re
import subprocess
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk, GLib

from ..bluetooth import BluetoothDevice, BluetoothManager
from ..protocol import (
    ADVANCED_EQ_BANDS,
    ADVANCED_EQ_RANGE,
    ANCMode,
    CODEC_AAC,
    CODEC_LDAC,
    CODEC_NAMES,
    EQ_PRESETS,
    HEADPHONE_EQ_PRESETS,
    HP_CONTROL_ACTIONS,
    HP_ROLLER_ACTIONS,
    LISTENING_MODES,
    DeviceState,
    NothingDevice,
    SPATIAL_FIXED,
    SPATIAL_HEAD,
    SPATIAL_OFF,
    is_headphone_name,
)
from .. import profiles
from ..assets import apply_headphone_colorway, is_wide_layout
from ..protocol import resolve_colorway
from .widgets import (
    BatteryBar,
    CircleGlyph,
    EarbudHero,
    EqDial,
    EqGraph,
    glyph,
    make_headphone_hero,
)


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


def _label(text: str, css: str, xalign: float = 0.0) -> Gtk.Label:
    lbl = Gtk.Label(label=text)
    lbl.add_css_class(css)
    lbl.set_xalign(xalign)
    lbl.set_wrap(True)
    return lbl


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
        self._updating_ui = False
        self._vol_debounce_id: int | None = None
        self._custom_eq_debounce_id: int | None = None
        self._adv_eq_debounce_id: int | None = None
        self._vol_handler: int | None = None
        named = getattr(bt_device, "is_headphone", False) or is_headphone_name(bt_device.name)
        self._headphone_ui = bool(named)
        self._bt_conn_handler = bt_manager.connect("device-connected", self._on_bt_device_connected)
        self._bt_disc_handler = bt_manager.connect("device-disconnected", self._on_bt_device_disconnected)
        self._anc_circles: dict[str, Gtk.Button] = {}
        self._anc_levels: dict[int, Gtk.Button] = {}
        self._spatial_circles: dict[str, Gtk.Button] = {}
        self._eq_pills: dict[str, Gtk.Button] = {}
        self._adv_scales: dict[int, Gtk.Scale] = {}
        self._adv_selected = ADVANCED_EQ_BANDS[0]
        self._eq_tab = "simple"
        self._wide_layout = False
        initial_state = nothing_dev.state if nothing_dev is not None else None
        self._colorway = self._active_colorway(initial_state)
        self._controls_hero = None
        self._build()
        if bt_device.is_nothing:
            self._connect_nothing(nothing_dev)
        if bt_device.connected:
            GLib.timeout_add(800, self._query_volume)

    def _build(self):
        self._stack = Gtk.Stack()
        self._stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        self._stack.set_vexpand(True)
        self.append(self._stack)
        self._stack.add_named(self._build_dashboard(), "dashboard")
        self._stack.add_named(self._build_bass_page(), "bass")
        self._stack.add_named(self._build_eq_page(), "eq")
        self._stack.add_named(self._build_controls_page(), "controls")
        self._stack.add_named(self._build_settings_page(), "settings")
        self._stack.add_named(self._build_about_page(), "about")
        self._stack.set_visible_child_name("dashboard")

    def _scroll(self, child: Gtk.Widget, clamp: bool = False) -> Gtk.ScrolledWindow:
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        if clamp:
            wrapper = Adw.Clamp()
            wrapper.set_maximum_size(640)
            wrapper.set_tightening_threshold(480)
            wrapper.set_child(child)
            scroll.set_child(wrapper)
        else:
            scroll.set_child(child)
        return scroll

    def do_size_allocate(self, width, height, baseline):
        Gtk.Box.do_size_allocate(self, width, height, baseline)
        self._apply_dashboard_layout(is_wide_layout(width))

    def _page_box(self) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.add_css_class("nx-page")
        return box

    def _sub_header(self, title: str) -> Gtk.Box:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.set_margin_bottom(12)
        back = Gtk.Button()
        back.add_css_class("nx-back")
        back.set_child(Gtk.Image.new_from_icon_name("go-previous-symbolic"))
        back.connect("clicked", lambda *_: self._stack.set_visible_child_name("dashboard"))
        row.append(back)
        title_lbl = _label(title, "nx-title")
        title_lbl.set_hexpand(True)
        row.append(title_lbl)
        return row

    def _round_choice(self, kind: str, caption: str, on_click, key):
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        col.set_halign(Gtk.Align.CENTER)
        btn = Gtk.Button()
        btn.add_css_class("nx-round")
        icon = CircleGlyph(kind)
        btn.set_child(icon)
        btn.connect("clicked", on_click, key)
        cap = _label(caption, "nx-round-label", 0.5)
        col.append(btn)
        col.append(cap)
        btn._glyph = icon
        return col, btn

    def _build_dashboard(self) -> Gtk.Widget:
        page = self._page_box()
        self._dash_split = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self._dash_left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self._dash_left.set_hexpand(True)
        self._dash_right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._dash_right.set_hexpand(True)

        if self._headphone_ui:
            self._hero = make_headphone_hero(220, 180, self._colorway)
        else:
            self._hero = EarbudHero()
        self._dash_left.append(self._hero)

        nick = profiles.get_nickname(self._bt_device.address)
        self._name_label = _label(nick or self._bt_device.name, "nx-device-name", 0.5)
        self._name_label.set_halign(Gtk.Align.CENTER)
        self._name_label.set_margin_top(8)
        self._dash_left.append(self._name_label)

        bat_row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        bat_row.set_halign(Gtk.Align.CENTER)
        bat_row.set_margin_top(10)
        bat_row.set_margin_bottom(8)
        self._battery_bar = BatteryBar()
        self._battery_pct = _label("—", "nx-muted", 0.5)
        self._quick_status = _label("", "nx-muted", 0.5)
        bat_row.append(self._battery_bar)
        bat_row.append(self._battery_pct)
        bat_row.append(self._quick_status)
        self._dash_left.append(bat_row)

        self._dash_right.append(self._build_anc_card())
        self._spatial_card = self._build_spatial_card()
        self._spatial_card.set_visible(self._headphone_ui)
        self._dash_right.append(self._spatial_card)
        self._dash_right.append(self._build_tile_grid())

        self._dash_split.append(self._dash_left)
        self._dash_split.append(self._dash_right)
        page.append(self._dash_split)
        probe = Gtk.DrawingArea()
        probe.set_content_height(1)
        probe.set_hexpand(True)
        probe.set_draw_func(self._on_layout_probe)
        page.append(probe)
        return self._scroll(page)

    def _on_layout_probe(self, _area, _cr, width, _height):
        # Draw only runs on map/resize, so this stays idle when the window is still.
        wide = is_wide_layout(width + 36)
        if wide != self._wide_layout:
            GLib.idle_add(self._apply_dashboard_layout, wide)

    def _apply_dashboard_layout(self, wide: bool):
        if not hasattr(self, "_dash_split") or wide == self._wide_layout:
            return
        self._wide_layout = wide
        self._dash_split.set_orientation(Gtk.Orientation.HORIZONTAL if wide else Gtk.Orientation.VERTICAL)
        self._dash_left.set_valign(Gtk.Align.START)
        if wide:
            self._dash_left.set_size_request(320, -1)
            self._dash_right.set_size_request(360, -1)
        else:
            self._dash_left.set_size_request(-1, -1)
            self._dash_right.set_size_request(-1, -1)

    def _build_anc_card(self) -> Gtk.Box:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        card.add_css_class("nx-card")
        card.append(_label("Noise cancellation", "nx-card-title"))
        self._anc_status = _label("Off", "nx-card-sub")
        card.append(self._anc_status)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        row.set_halign(Gtk.Align.CENTER)
        row.set_homogeneous(True)
        for key, caption in (
            ("nc", "Noise cancellation"),
            ("trans", "Transparency"),
            ("off", "Off"),
        ):
            col, btn = self._round_choice(key, caption, self._on_anc_circle, key)
            row.append(col)
            self._anc_circles[key] = btn
        card.append(row)

        self._anc_level_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._anc_level_box.set_margin_top(8)
        self._anc_level_box.set_homogeneous(True)
        for mode, caption in (
            (ANCMode.LOW, "Low"),
            (ANCMode.MID, "Mid"),
            (ANCMode.HIGH, "High"),
            (ANCMode.ADAPTIVE, "Adaptive"),
        ):
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            btn = Gtk.Button()
            btn.add_css_class("nx-level")
            btn.set_hexpand(True)
            btn.connect("clicked", self._on_anc_level, mode)
            lab = _label(caption, "nx-level-label", 0.5)
            col.append(btn)
            col.append(lab)
            self._anc_level_box.append(col)
            self._anc_levels[mode] = btn
            setattr(self, f"_anc_level_lbl_{mode}", lab)
        card.append(self._anc_level_box)
        return card

    def _build_spatial_card(self) -> Gtk.Box:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        card.add_css_class("nx-card")
        card.append(_label("Spatial audio", "nx-card-title"))
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        row.set_halign(Gtk.Align.CENTER)
        row.set_homogeneous(True)
        for key, caption in (
            (SPATIAL_HEAD, "Head-tracking"),
            (SPATIAL_FIXED, "Fixed"),
            (SPATIAL_OFF, "Off"),
        ):
            kind = "head" if key == SPATIAL_HEAD else ("fixed" if key == SPATIAL_FIXED else "off")
            col, btn = self._round_choice(kind, caption, self._on_spatial_clicked, key)
            row.append(col)
            self._spatial_circles[key] = btn
        card.append(row)
        return card

    def _tile(self, title: str, subtitle_attr: str, kind: str, page: str) -> Gtk.Button:
        btn = Gtk.Button()
        btn.add_css_class("nx-tile")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(_label(title, "nx-tile-title"))
        sub = _label("—", "nx-tile-sub")
        setattr(self, subtitle_attr, sub)
        box.append(sub)
        spacer = Gtk.Box()
        spacer.set_vexpand(True)
        box.append(spacer)
        box.append(glyph(kind))
        btn.set_child(box)
        btn.connect("clicked", lambda *_: self._stack.set_visible_child_name(page))
        return btn

    def _build_tile_grid(self) -> Gtk.Grid:
        grid = Gtk.Grid()
        grid.set_column_spacing(12)
        grid.set_row_spacing(12)
        grid.set_margin_top(12)
        grid.set_column_homogeneous(True)
        self._bass_tile = self._tile("Bass Enhancement", "_bass_tile_sub", "bass", "bass")
        self._eq_tile = self._tile("Equalizer", "_eq_tile_sub", "eq", "eq")
        self._ctrl_tile = self._tile("Controls", "_ctrl_tile_sub", "controls", "controls")
        self._settings_tile = self._tile("Device settings", "_settings_tile_sub", "settings", "settings")
        self._about_tile = self._tile("About", "_about_tile_sub", "about", "about")
        grid.attach(self._bass_tile, 0, 0, 1, 1)
        grid.attach(self._eq_tile, 1, 0, 1, 1)
        grid.attach(self._ctrl_tile, 0, 1, 1, 1)
        grid.attach(self._settings_tile, 1, 1, 1, 1)
        grid.attach(self._about_tile, 0, 2, 1, 1)
        self._bass_tile.set_visible(self._headphone_ui)
        self._ctrl_tile.set_visible(self._headphone_ui)
        return grid

    def _build_bass_page(self) -> Gtk.Widget:
        page = self._page_box()
        page.append(self._sub_header("Bass Enhancement"))
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        card.add_css_class("nx-card")
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        row.append(_label("Bass Enhancement", "nx-row-title"))
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        row.append(spacer)
        self._bass_switch = Gtk.Switch()
        self._bass_switch.connect("state-set", self._on_bass_toggled)
        row.append(self._bass_switch)
        card.append(row)
        levels = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        levels.set_homogeneous(True)
        self._bass_level_btns = []
        for level in range(1, 6):
            btn = Gtk.Button(label=str(level))
            btn.add_css_class("nx-pill")
            btn.connect("clicked", self._on_bass_level_clicked, level)
            levels.append(btn)
            self._bass_level_btns.append(btn)
        card.append(levels)
        page.append(card)
        return self._scroll(page, clamp=True)

    def _build_eq_page(self) -> Gtk.Widget:
        page = self._page_box()
        page.append(self._sub_header("Equalizer"))
        tabs = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=18)
        self._tab_simple = Gtk.Button(label="Simple")
        self._tab_advanced = Gtk.Button(label="Advanced")
        for tab, name in ((self._tab_simple, "simple"), (self._tab_advanced, "advanced")):
            tab.add_css_class("nx-tab")
            tab.connect("clicked", self._on_eq_tab, name)
            tabs.append(tab)
        page.append(tabs)
        self._tab_simple.add_css_class("selected")

        self._eq_simple = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self._eq_dial = EqDial(self._on_dial_changed)
        self._eq_simple.append(self._eq_dial)
        pills = Gtk.Grid()
        pills.set_column_spacing(10)
        pills.set_row_spacing(10)
        pills.set_column_homogeneous(True)
        preset_names = ["Balanced", "More Bass", "More Treble", "Voice"]
        for i, name in enumerate(preset_names):
            btn = Gtk.Button(label=name.upper())
            btn.add_css_class("nx-pill")
            btn.connect("clicked", self._on_eq_clicked, name)
            pills.attach(btn, i % 2, i // 2, 1, 1)
            self._eq_pills[name] = btn
        self._eq_simple.append(pills)
        custom = Gtk.Button(label="CUSTOM")
        custom.add_css_class("nx-pill")
        custom.add_css_class("custom")
        custom.connect("clicked", self._on_eq_clicked, "Custom")
        self._eq_pills["Custom"] = custom
        self._eq_simple.append(custom)
        page.append(self._eq_simple)

        self._eq_advanced = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self._eq_advanced.append(_label("Profiles", "nx-muted"))
        self._eq_advanced.append(_label("Custom 1", "nx-row-title"))
        graph_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        graph_card.add_css_class("nx-graph-card")
        self._eq_graph = EqGraph()
        graph_card.append(self._eq_graph)
        self._eq_advanced.append(graph_card)
        sliders = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        sliders.set_homogeneous(True)
        sliders.set_size_request(-1, 220)
        for freq in ADVANCED_EQ_BANDS:
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            plus = _label("+", "nx-muted", 0.5)
            scale = Gtk.Scale.new_with_range(
                Gtk.Orientation.VERTICAL, ADVANCED_EQ_RANGE[0], ADVANCED_EQ_RANGE[1], 1
            )
            scale.set_inverted(True)
            scale.set_draw_value(False)
            scale.set_vexpand(True)
            scale.add_css_class("nx-adv-slider")
            scale.connect("value-changed", self._on_adv_slider, freq)
            minus = _label("−", "nx-muted", 0.5)
            zero = _label("0", "nx-muted", 0.5)
            col.append(plus)
            col.append(scale)
            col.append(zero)
            col.append(minus)
            sliders.append(col)
            self._adv_scales[freq] = scale
        self._eq_advanced.append(sliders)
        meta = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        freq_btn = Gtk.Button(label="FREQUENCY")
        q_btn = Gtk.Button(label="Q FACTOR")
        freq_btn.add_css_class("nx-pill")
        q_btn.add_css_class("nx-pill")
        meta.append(freq_btn)
        meta.append(q_btn)
        self._eq_advanced.append(meta)
        reset = Gtk.Button(label="Reset")
        reset.add_css_class("nx-pill")
        reset.connect("clicked", self._on_adv_reset)
        self._eq_advanced.append(reset)
        self._eq_advanced.set_visible(False)
        page.append(self._eq_advanced)
        self._tab_advanced.set_visible(self._headphone_ui)
        return self._scroll(page, clamp=True)

    def _control_row(self, title: str, subtitle: str, slot: str | None) -> Gtk.Button:
        btn = Gtk.Button()
        btn.add_css_class("nx-group-row")
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text.set_hexpand(True)
        text.append(_label(title, "nx-row-title"))
        sub = _label(subtitle, "nx-row-sub")
        text.append(sub)
        row.append(text)
        row.append(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        btn.set_child(row)
        if slot:
            btn.connect("clicked", self._pick_control_action, slot, sub)
        else:
            btn.set_sensitive(False)
        return btn

    def _build_controls_page(self) -> Gtk.Widget:
        page = self._page_box()
        page.append(self._sub_header("Controls"))
        hero = make_headphone_hero(240, 190, self._colorway) if self._headphone_ui else EarbudHero()
        if not self._headphone_ui:
            hero.set_size_request(280, 180)
        self._controls_hero = hero
        page.append(hero)
        page.append(_label("Roller", "nx-section"))
        roller = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        roller.add_css_class("nx-group")
        roller.append(self._control_row("Single press", "Play / Pause", None))
        roller.append(Gtk.Box())  # placeholder replaced below
        page.append(roller)
        # rebuild grouped cards cleanly
        page.remove(roller)
        page.append(
            self._group_card(
                [
                    self._control_row("Single press", "Play / Pause", None),
                    self._control_row("Press & hold", "Noise control", "roller_hold"),
                    self._control_row("Roll", "Volume control", None),
                ]
            )
        )
        page.append(_label("Button", "nx-section"))
        self._button_press_sub = None
        page.append(
            self._group_card(
                [
                    self._control_row("Press", "Voice assistant", "button_press"),
                    self._control_row("Press & hold", "Noise control", "button_hold"),
                ]
            )
        )
        page.append(_label("Paddle", "nx-section"))
        page.append(
            self._group_card(
                [
                    self._control_row("Paddle right / left", "Skip forward / Skip back", None),
                ]
            )
        )
        return self._scroll(page, clamp=True)

    def _group_card(self, rows: list[Gtk.Widget]) -> Gtk.Box:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card.add_css_class("nx-group")
        for i, row in enumerate(rows):
            card.append(row)
            if i < len(rows) - 1:
                div = Gtk.Box()
                div.add_css_class("nx-divider")
                card.append(div)
        return card

    def _settings_row(self, icon: str, title: str, subtitle: str, right: Gtk.Widget) -> Gtk.Box:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        row.add_css_class("nx-row")
        img = Gtk.Image.new_from_icon_name(icon)
        img.set_pixel_size(22)
        row.append(img)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text.set_hexpand(True)
        text.append(_label(title, "nx-row-title"))
        if subtitle:
            text.append(_label(subtitle, "nx-row-sub"))
        row.append(text)
        row.append(right)
        return row

    def _build_settings_page(self) -> Gtk.Widget:
        page = self._page_box()
        page.append(self._sub_header("Device settings"))

        self._latency_switch = Gtk.Switch()
        self._latency_switch.connect("state-set", self._on_latency_toggled)
        self._latency_row = self._settings_row(
            "media-playlist-consecutive-symbolic",
            "Low lag mode",
            "Minimise latency for an improved gaming experience.",
            self._latency_switch,
        )
        page.append(self._latency_row)

        codec_btn = Gtk.Button()
        codec_btn.add_css_class("nx-back")
        codec_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._codec_value = _label("AAC", "nx-muted")
        codec_box.append(self._codec_value)
        codec_box.append(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        codec_btn.set_child(codec_box)
        codec_btn.connect("clicked", self._on_codec_row_clicked)
        self._codec_row = self._settings_row(
            "audio-speakers-symbolic",
            "High-quality audio",
            "LDAC needs host support. Changing codec reboots the headphones.",
            codec_btn,
        )
        page.append(self._codec_row)

        self._in_ear_switch = Gtk.Switch()
        self._in_ear_switch.set_active(True)
        self._in_ear_switch.connect("state-set", self._on_in_ear_toggled)
        wear_title = "Over-ear detection" if self._headphone_ui else "In-ear detection"
        wear_sub = (
            "Automatically play audio when headphones are worn and pause when removed."
            if self._headphone_ui
            else "Pause when earbuds are removed."
        )
        page.append(
            self._settings_row("audio-headphones-symbolic", wear_title, wear_sub, self._in_ear_switch)
        )

        self._multipoint_switch = Gtk.Switch()
        self._multipoint_switch.connect("state-set", self._on_multipoint_toggled)
        self._multipoint_row = self._settings_row(
            "network-wireless-symbolic",
            "Dual connection",
            "Connect up to 2 devices at the same time. This can impact battery life.",
            self._multipoint_switch,
        )
        page.append(self._multipoint_row)

        self._vol_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        self._vol_scale.set_hexpand(True)
        self._vol_scale.set_draw_value(False)
        self._vol_scale.add_css_class("volume-slider")
        self._vol_scale.set_value(70)
        self._vol_handler = self._vol_scale.connect("value-changed", self._on_volume_changed)
        self._vol_label = _label("70%", "nx-muted")
        vol_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        vol_box.set_hexpand(True)
        vol_box.append(self._vol_scale)
        vol_box.append(self._vol_label)
        page.append(
            self._settings_row("audio-volume-high-symbolic", "Volume", "System output level", vol_box)
        )

        self._auto_pause_switch = Gtk.Switch()
        self._auto_pause_switch.set_active(
            profiles.get_notify_prefs(self._bt_device.address).get("wear_mpris", False)
        )
        self._auto_pause_switch.connect("state-set", self._on_auto_pause_toggled)
        page.append(
            self._settings_row(
                "media-playback-pause-symbolic",
                "Auto-pause",
                "Pause and resume media with wear detection.",
                self._auto_pause_switch,
            )
        )

        from ..theme import load as load_theme

        self._omarchy_switch = Gtk.Switch()
        self._omarchy_switch.set_active(load_theme().omarchy_sync)
        self._omarchy_switch.connect("state-set", self._on_omarchy_toggled)
        page.append(
            self._settings_row(
                "preferences-desktop-theme-symbolic",
                "Omarchy theme sync",
                "Follow the active Omarchy palette instead of the Nothing X look.",
                self._omarchy_switch,
            )
        )

        self._colorway_drop = Gtk.DropDown.new_from_strings(["Auto", "Black", "White"])
        saved_colorway = profiles.get_colorway(self._bt_device.address)
        self._colorway_drop.set_selected({"auto": 0, "black": 1, "white": 2}.get(saved_colorway, 0))
        self._colorway_drop.connect("notify::selected", self._on_colorway_selected)
        self._colorway_row = self._settings_row(
            "applications-graphics-symbolic",
            "Colorway",
            "Auto uses the headphone colour. Black or White overrides the product image.",
            self._colorway_drop,
        )
        page.append(self._colorway_row)

        nick_entry = Gtk.Entry()
        nick_entry.set_hexpand(True)
        saved_nick = profiles.get_nickname(self._bt_device.address)
        if saved_nick:
            nick_entry.set_text(saved_nick)
        nick_entry.set_placeholder_text(self._bt_device.name)
        nick_entry.connect("activate", self._on_nickname_activate)
        nick_entry.connect("notify::has-focus", self._on_nickname_focus_lost)
        self._nick_entry = nick_entry
        page.append(self._settings_row("avatar-default-symbolic", "Nickname", "", nick_entry))

        forget = Gtk.Button(label="Disconnect")
        forget.add_css_class("nx-forget")
        forget.connect("clicked", self._on_forget_clicked)
        page.append(forget)

        show_hp = self._headphone_ui
        self._latency_row.set_visible(show_hp)
        self._codec_row.set_visible(show_hp)
        self._multipoint_row.set_visible(show_hp)
        self._colorway_row.set_visible(show_hp)
        return self._scroll(page, clamp=True)

    def _build_about_page(self) -> Gtk.Widget:
        page = self._page_box()
        page.append(self._sub_header("About"))
        self._about_name = _label(self._bt_device.name, "nx-device-name")
        page.append(self._about_name)
        self._model_label = _label("—", "nx-row-title")
        self._fw_label = _label("—", "nx-row-title")
        self._sn_label = _label("—", "nx-row-title")
        self._colorway_label = _label("—", "nx-row-title")
        for title, widget in (
            ("Model", self._model_label),
            ("Firmware", self._fw_label),
            ("Serial number", self._sn_label),
            ("Colorway", self._colorway_label),
            ("MAC address", _label(self._bt_device.address, "nx-row-title")),
        ):
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            card.add_css_class("nx-row")
            card.append(_label(title, "nx-muted"))
            card.append(widget)
            page.append(card)
        return self._scroll(page, clamp=True)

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
        elif self._nothing_dev.state.headphone_battery >= 0 or self._nothing_dev.state.left_battery >= 0:
            self._on_state_changed(self._nothing_dev)

    def _battery_percent(self, state) -> int:
        if state.headphone_battery >= 0:
            return state.headphone_battery
        vals = [v for v in (state.left_battery, state.right_battery) if v >= 0]
        return min(vals) if vals else (self._bt_device.battery or -1)

    def _on_state_changed(self, dev: NothingDevice):
        state = dev.state
        headphone = self._headphone_ui or dev.is_single_unit or dev.is_headphone
        self._headphone_ui = headphone
        pct = self._battery_percent(state)
        self._battery_bar.set_percent(max(pct, 0) if pct >= 0 else 0)
        extra = []
        if pct >= 0:
            extra.append(f"{pct}%")
        if state.headphone_charging or state.left_charging:
            extra.append("charging")
        if state.headphone_wearing or (state.left_wearing and state.right_wearing):
            extra.append("worn")
        self._battery_pct.set_label(" · ".join(extra) if extra else "—")
        status_bits = [ANCMode.LABELS.get(state.anc_mode, "Off"), state.eq_preset]
        if headphone:
            status_bits.append(state.spatial_mode)
        self._quick_status.set_label(" · ".join(status_bits))
        if isinstance(self._hero, EarbudHero):
            self._hero.update(state.left_battery, state.right_battery)
        self._sync_anc_ui(state)
        self._sync_spatial_ui(state.spatial_mode)
        self._sync_eq_ui(state.eq_preset)
        self._eq_dial.set_values(*state.custom_eq)
        self._apply_adv_eq_display(state.advanced_eq)
        self._updating_ui = True
        self._in_ear_switch.set_active(state.in_ear_detection)
        self._bass_switch.set_active(state.bass_enabled)
        self._latency_switch.set_active(state.low_latency)
        self._multipoint_switch.set_active(state.multipoint)
        self._updating_ui = False
        self._codec_value.set_label(CODEC_NAMES.get(state.codec, "AAC"))
        self._fw_label.set_label(state.firmware_version or "—")
        self._sn_label.set_label(state.serial_number or "—")
        self._model_label.set_label(state.model_base or ("B170" if headphone else "—"))
        self._sync_colorway(state)
        self._colorway_row.set_visible(headphone)
        bass = f"On · {state.bass_level}" if state.bass_enabled else "Off"
        self._bass_tile_sub.set_label(bass)
        self._eq_tile_sub.set_label(state.eq_preset)
        self._ctrl_tile_sub.set_label("Customised")
        self._settings_tile_sub.set_label(CODEC_NAMES.get(state.codec, "AAC") if headphone else "Audio")
        self._about_tile_sub.set_label(state.firmware_version or self._bt_device.name)
        self._spatial_card.set_visible(headphone)
        self._bass_tile.set_visible(headphone)
        self._ctrl_tile.set_visible(headphone)
        self._tab_advanced.set_visible(headphone)
        self._latency_row.set_visible(headphone)
        self._codec_row.set_visible(headphone)
        self._multipoint_row.set_visible(headphone)
        for i, btn in enumerate(self._bass_level_btns, start=1):
            if i == state.bass_level:
                btn.add_css_class("selected")
            else:
                btn.remove_css_class("selected")

    def _sync_anc_ui(self, state):
        mode = state.anc_mode
        nc_active = mode in (
            ANCMode.NOISE_CANCELLATION,
            ANCMode.HIGH,
            ANCMode.MID,
            ANCMode.LOW,
            ANCMode.ADAPTIVE,
        )
        mapping = {
            "nc": nc_active,
            "trans": mode == ANCMode.TRANSPARENCY,
            "off": mode == ANCMode.OFF,
        }
        for key, btn in self._anc_circles.items():
            if mapping[key]:
                btn.add_css_class("selected")
            else:
                btn.remove_css_class("selected")
            if hasattr(btn, "_glyph"):
                btn._glyph.set_selected(mapping[key])
        show_levels = self._headphone_ui and nc_active
        self._anc_level_box.set_visible(show_levels)
        active_level = mode if mode in self._anc_levels else ANCMode.HIGH
        for level, btn in self._anc_levels.items():
            selected = show_levels and level == active_level
            if selected:
                btn.add_css_class("selected")
            else:
                btn.remove_css_class("selected")
            lab = getattr(self, f"_anc_level_lbl_{level}")
            if selected:
                lab.add_css_class("selected")
            else:
                lab.remove_css_class("selected")
        if mode == ANCMode.OFF:
            self._anc_status.set_label("Off")
        elif mode == ANCMode.TRANSPARENCY:
            self._anc_status.set_label("Transparency")
        elif self._headphone_ui:
            self._anc_status.set_label(f"On · {ANCMode.LABELS.get(mode, 'High')}")
        else:
            self._anc_status.set_label("On")

    def _sync_spatial_ui(self, mode: str):
        for key, btn in self._spatial_circles.items():
            selected = key == mode
            if selected:
                btn.add_css_class("selected")
            else:
                btn.remove_css_class("selected")
            if hasattr(btn, "_glyph"):
                btn._glyph.set_selected(selected)

    def _sync_eq_ui(self, preset: str):
        for name, btn in self._eq_pills.items():
            if name == preset or (name == "Custom" and preset == "Custom"):
                btn.add_css_class("selected")
            else:
                btn.remove_css_class("selected")
        if preset == "Custom":
            self._eq_pills["Custom"].add_css_class("custom")

    def _on_anc_circle(self, _btn, key: str):
        if not self._nothing_dev:
            return
        if key == "off":
            self._nothing_dev.set_anc_mode(ANCMode.OFF)
        elif key == "trans":
            self._nothing_dev.set_anc_mode(ANCMode.TRANSPARENCY)
        elif self._headphone_ui:
            self._nothing_dev.set_anc_mode(ANCMode.HIGH)
        else:
            self._nothing_dev.set_anc_mode(ANCMode.NOISE_CANCELLATION)

    def _on_anc_level(self, _btn, mode: int):
        if self._nothing_dev:
            self._nothing_dev.set_anc_mode(mode)

    def _on_spatial_clicked(self, _btn, mode: str):
        if self._nothing_dev:
            self._nothing_dev.set_spatial_mode(mode)

    def _on_eq_tab(self, _btn, name: str):
        self._eq_tab = name
        self._eq_simple.set_visible(name == "simple")
        self._eq_advanced.set_visible(name == "advanced")
        if name == "simple":
            self._tab_simple.add_css_class("selected")
            self._tab_advanced.remove_css_class("selected")
        else:
            self._tab_advanced.add_css_class("selected")
            self._tab_simple.remove_css_class("selected")
            if self._nothing_dev:
                self._nothing_dev.set_eq_preset("Advanced")

    def _on_eq_clicked(self, _btn, preset: str):
        if self._nothing_dev:
            if preset == "Custom":
                self._nothing_dev.set_eq_preset("Custom")
            elif preset in EQ_PRESETS or preset in HEADPHONE_EQ_PRESETS or preset in LISTENING_MODES:
                self._nothing_dev.set_eq_preset(preset)
            else:
                self._nothing_dev.set_eq_preset(preset)

    def _on_dial_changed(self, bass, mid, treble):
        if self._custom_eq_debounce_id is not None:
            GLib.source_remove(self._custom_eq_debounce_id)
        self._custom_eq_debounce_id = GLib.timeout_add(200, self._do_set_custom_eq, bass, mid, treble)

    def _do_set_custom_eq(self, bass, mid, treble):
        self._custom_eq_debounce_id = None
        if self._nothing_dev:
            self._nothing_dev.set_eq_preset("Custom")
            self._nothing_dev.set_custom_eq(bass, mid, treble)
        return False

    def _on_adv_slider(self, scale: Gtk.Scale, freq: int):
        if self._updating_ui:
            return
        self._adv_selected = freq
        for f, sc in self._adv_scales.items():
            if f == freq:
                sc.add_css_class("selected")
            else:
                sc.remove_css_class("selected")
        if self._adv_eq_debounce_id is not None:
            GLib.source_remove(self._adv_eq_debounce_id)
        self._adv_eq_debounce_id = GLib.timeout_add(200, self._do_set_adv_eq)

    def _do_set_adv_eq(self):
        self._adv_eq_debounce_id = None
        gains = [int(self._adv_scales[f].get_value()) for f in ADVANCED_EQ_BANDS]
        self._eq_graph.set_gains(gains)
        if self._nothing_dev:
            self._nothing_dev.set_advanced_eq(gains)
        return False

    def _apply_adv_eq_display(self, values):
        self._updating_ui = True
        for freq, value in zip(ADVANCED_EQ_BANDS, values, strict=False):
            scale = self._adv_scales[freq]
            scale.set_value(value)
        self._eq_graph.set_gains(values)
        self._updating_ui = False

    def _on_adv_reset(self, _btn):
        for scale in self._adv_scales.values():
            scale.set_value(0)
        self._do_set_adv_eq()

    def _pick_control_action(self, _btn, slot: str, sub: Gtk.Label):
        table = HP_ROLLER_ACTIONS if slot == "roller_hold" else HP_CONTROL_ACTIONS
        dialog = Gtk.Dialog(title="Choose action", transient_for=self.get_root())
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        box = dialog.get_content_area()
        for name in table:
            b = Gtk.Button(label=name)
            b.connect("clicked", lambda _b, n=name: (self._apply_control(slot, n, sub), dialog.close()))
            box.append(b)
        dialog.present()

    def _apply_control(self, slot: str, name: str, sub: Gtk.Label):
        sub.set_label(name)
        if self._nothing_dev:
            self._nothing_dev.set_control_action(slot, name)

    def _on_bass_toggled(self, _switch, state: bool):
        if self._updating_ui:
            return False
        if self._nothing_dev:
            self._nothing_dev.set_bass_boost(state)
        return False

    def _on_bass_level_clicked(self, _btn, level: int):
        if self._nothing_dev:
            self._nothing_dev.set_bass_boost(True, level)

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

    def _on_in_ear_toggled(self, _switch, state: bool):
        if self._updating_ui:
            return False
        if self._nothing_dev:
            self._nothing_dev.set_in_ear_detection(state)
        return False

    def _on_codec_row_clicked(self, _btn):
        current = self._nothing_dev.state.codec if self._nothing_dev else CODEC_AAC
        nxt = CODEC_LDAC if current != CODEC_LDAC else CODEC_AAC
        dialog = Gtk.AlertDialog()
        dialog.set_message("Change codec?")
        dialog.set_detail("Switching AAC/LDAC reboots the headphones and drops the connection briefly.")
        dialog.set_buttons(["Cancel", "Change codec"])
        dialog.set_cancel_button(0)
        dialog.set_default_button(1)
        dialog.choose(self.get_root(), None, self._on_codec_confirmed, nxt)

    def _on_codec_confirmed(self, dialog, result, codec: int):
        try:
            idx = dialog.choose_finish(result)
        except Exception:
            return
        if idx == 1 and self._nothing_dev:
            self._nothing_dev.set_codec(codec)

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

    def _query_volume(self):
        def _run():
            pct = _get_sink_volume(self._bt_device.address)
            if pct is not None:
                GLib.idle_add(self._apply_vol_display, pct)

        threading.Thread(target=_run, daemon=True).start()
        return False

    def _apply_vol_display(self, pct: int):
        if self._vol_handler is None:
            return
        self._vol_scale.handler_block(self._vol_handler)
        self._vol_scale.set_value(pct)
        self._vol_label.set_label(f"{pct}%")
        self._vol_scale.handler_unblock(self._vol_handler)

    def _on_rfcomm_connected(self, _dev):
        GLib.timeout_add(800, self._query_volume)

    def _on_rfcomm_disconnected(self, _dev):
        pass

    def _on_auto_pause_toggled(self, _switch, state: bool):
        profiles.set_notify_prefs(self._bt_device.address, {"wear_mpris": state})
        return False

    def _on_omarchy_toggled(self, _switch, state: bool):
        from ..theme import Theme, load, save
        from dataclasses import replace

        theme = load()
        theme = replace(theme, omarchy_sync=state)
        save(theme)
        app = self.get_root().get_application() if self.get_root() else None
        if app is not None and hasattr(app, "apply_theme"):
            from ..theme import apply_omarchy_sync

            app.apply_theme(apply_omarchy_sync(theme) if state else Theme())
        return False

    def _save_nickname(self):
        text = self._nick_entry.get_text().strip()
        profiles.set_nickname(self._bt_device.address, text or None)
        self._name_label.set_label(text or self._bt_device.name)

    def _active_colorway(self, state=None) -> str:
        detected = getattr(state, "detected_colorway", None) if state is not None else None
        serial = getattr(state, "serial_number", None) if state is not None else None
        resolved = resolve_colorway(profiles.get_colorway(self._bt_device.address), detected, serial)
        return resolved or "white"

    def _sync_colorway(self, state):
        colorway = self._active_colorway(state)
        detected = resolve_colorway("auto", state.detected_colorway, state.serial_number)
        if detected:
            label = detected.capitalize()
            override = profiles.get_colorway(self._bt_device.address)
            if override in ("black", "white") and override != detected:
                label = f"{override.capitalize()} (override)"
            self._colorway_label.set_label(label)
        else:
            self._colorway_label.set_label("—")
        if colorway != self._colorway:
            self._colorway = colorway
            apply_headphone_colorway(self._hero, colorway)
            apply_headphone_colorway(self._controls_hero, colorway)

    def _on_colorway_selected(self, dropdown, _param):
        choice = ("auto", "black", "white")[dropdown.get_selected()]
        profiles.set_colorway(self._bt_device.address, choice)
        if self._nothing_dev is not None:
            self._sync_colorway(self._nothing_dev.state)
        else:
            self._sync_colorway(DeviceState())

    def _on_nickname_activate(self, _entry):
        self._save_nickname()

    def _on_nickname_focus_lost(self, entry, _param):
        if not entry.has_focus():
            self._save_nickname()

    def _on_forget_clicked(self, _btn):
        if self._bt_device.connected:
            self._bt.disconnect_device(self._bt_device.path)

    def _on_bt_device_connected(self, _manager, path: str):
        if path != self._bt_device.path:
            return
        if self._nothing_dev:
            profiles.set_last_device(self._bt_device.address)
            self._nothing_dev.connect_rfcomm()

    def _on_bt_device_disconnected(self, _manager, path: str):
        if path != self._bt_device.path:
            return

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
        data = profiles.export_profile(self._bt_device.address)
        try:
            with open(gfile.get_path(), "w") as f:
                json.dump(data, f, indent=2)
        except Exception as exc:
            print(f"[device] export failed: {exc}")

    def _on_import_clicked(self, _btn):
        dialog = Gtk.FileChooserNative(
            title="Import Profile",
            transient_for=self.get_root(),
            action=Gtk.FileChooserAction.OPEN,
        )
        dialog.connect("response", self._on_import_response, dialog)
        dialog.show()

    def _on_import_response(self, _dialog, response: int, dialog: Gtk.FileChooserNative):
        if response != Gtk.ResponseType.ACCEPT:
            return
        gfile = dialog.get_file()
        if not gfile:
            return
        try:
            with open(gfile.get_path()) as f:
                data = json.load(f)
            profiles.import_profile(self._bt_device.address, data)
        except Exception as exc:
            print(f"[device] import failed: {exc}")
