"""Cairo widgets for the Nothing X dashboard and equalizer pages."""

from __future__ import annotations

import math

import cairo
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk


def _serif(cr):
    cr.select_font_face("Liberation Serif", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)


def _sans(cr, bold=False):
    cr.select_font_face(
        "Sans",
        cairo.FONT_SLANT_NORMAL,
        cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL,
    )


def make_headphone_hero(width: int = 280, height: int = 260, colorway: str | None = "white") -> Gtk.Widget:
    """Official Headphone (1) render, with a Cairo fallback if the asset is missing."""
    from ..assets import headphone_hero

    picture = headphone_hero(width, height, colorway)
    if picture is not None:
        return picture
    hero = HeadphoneHero()
    hero.set_size_request(width, height)
    return hero


class HeadphoneHero(Gtk.DrawingArea):
    """Cairo fallback when the official Headphone (1) asset is unavailable."""

    def __init__(self):
        super().__init__()
        self.set_size_request(320, 250)
        self.set_draw_func(self._draw)
        self.set_hexpand(True)

    def _draw(self, _area, cr, width, height):
        cx, cy = width / 2, height / 2 + 8
        # headband
        cr.set_source_rgb(0.86, 0.86, 0.86)
        cr.set_line_width(16)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.arc(cx, cy + 18, 92, math.pi * 1.08, math.pi * 1.92)
        cr.stroke()
        cr.set_source_rgb(0.55, 0.55, 0.55)
        cr.set_line_width(4)
        cr.arc(cx, cy + 18, 92, math.pi * 1.12, math.pi * 1.88)
        cr.stroke()

        self._cup(cr, cx - 78, cy + 28, left=True)
        self._cup(cr, cx + 78, cy + 28, left=False)

    def _cup(self, cr, cx, cy, left: bool):
        w, h = 78, 108
        x, y = cx - w / 2, cy - h / 2
        # outer silver shell
        self._round_rect(cr, x, y, w, h, 16)
        grad = cairo.LinearGradient(x, y, x + w, y + h)
        grad.add_color_stop_rgb(0, 0.78, 0.78, 0.78)
        grad.add_color_stop_rgb(1, 0.42, 0.42, 0.42)
        cr.set_source(grad)
        cr.fill()
        # inner cushion
        self._round_rect(cr, x + 10, y + 12, w - 20, h - 24, 12)
        cr.set_source_rgb(0.10, 0.10, 0.10)
        cr.fill()
        # transparent-looking plate
        self._round_rect(cr, x + 18, y + 22, w - 36, h - 44, 8)
        cr.set_source_rgba(0.75, 0.75, 0.75, 0.18)
        cr.fill()
        # driver ring
        cr.set_source_rgba(0.9, 0.9, 0.9, 0.35)
        cr.set_line_width(2)
        cr.arc(cx, cy + 4, 16, 0, 2 * math.pi)
        cr.stroke()
        if not left:
            # roller
            cr.set_source_rgb(0.72, 0.72, 0.72)
            self._round_rect(cr, x + w - 8, cy - 16, 10, 32, 4)
            cr.fill()
            # paddles
            cr.set_source_rgb(0.62, 0.62, 0.62)
            self._round_rect(cr, x + w - 6, cy + 22, 8, 18, 3)
            cr.fill()

    def _round_rect(self, cr, x, y, w, h, r):
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
        cr.close_path()


class EarbudHero(Gtk.DrawingArea):
    """Simple Nothing-style earbud pair for non-headphone models."""

    def __init__(self):
        super().__init__()
        self.set_size_request(320, 220)
        self.set_draw_func(self._draw)
        self.set_hexpand(True)
        self._left = -1
        self._right = -1

    def update(self, left: int = -1, right: int = -1):
        if (left, right) == (self._left, self._right):
            return
        self._left, self._right = left, right
        self.queue_draw()

    def _draw(self, _area, cr, width, height):
        cx, cy = width / 2, height / 2
        self._bud(cr, cx - 70, cy, "L")
        self._bud(cr, cx + 70, cy, "R")

    def _bud(self, cr, cx, cy, label):
        cr.set_source_rgb(0.18, 0.18, 0.18)
        cr.arc(cx, cy - 8, 34, 0, 2 * math.pi)
        cr.fill()
        cr.set_source_rgb(0.82, 0.82, 0.82)
        cr.rectangle(cx - 7, cy + 18, 14, 46)
        cr.fill()
        cr.set_source_rgb(0.95, 0.95, 0.95)
        _sans(cr, True)
        cr.set_font_size(14)
        te = cr.text_extents(label)
        cr.move_to(cx - te.width / 2, cy - 4)
        cr.show_text(label)


class BatteryBar(Gtk.DrawingArea):
    def __init__(self):
        super().__init__()
        self.set_size_request(88, 18)
        self.set_draw_func(self._draw)
        self._pct = -1

    def set_percent(self, pct: int):
        if pct == self._pct:
            return
        self._pct = pct
        self.queue_draw()

    def _draw(self, _area, cr, width, height):
        y = height / 2
        cr.set_source_rgb(0.20, 0.20, 0.20)
        cr.set_line_width(3)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.move_to(4, y)
        cr.line_to(width - 4, y)
        cr.stroke()
        if self._pct > 0:
            cr.set_source_rgb(1, 1, 1)
            cr.move_to(4, y)
            cr.line_to(4 + (width - 8) * min(self._pct, 100) / 100, y)
            cr.stroke()


class EqDial(Gtk.DrawingArea):
    """Circular Bass / Mid / Treble dial with three draggable handles."""

    BANDS = (("Bass", 210), ("Mid", 90), ("Treble", 330))

    def __init__(self, on_change):
        super().__init__()
        self.set_size_request(300, 300)
        self.set_draw_func(self._draw)
        self._values = {"Bass": 0, "Mid": 0, "Treble": 0}
        self._on_change = on_change
        self._drag = None
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._drag_begin)
        drag.connect("drag-update", self._drag_update)
        drag.connect("drag-end", self._drag_end)
        self.add_controller(drag)
        click = Gtk.GestureClick()
        click.connect("pressed", self._pressed)
        self.add_controller(click)

    def set_values(self, bass: int, mid: int, treble: int):
        values = {"Bass": bass, "Mid": mid, "Treble": treble}
        if values == self._values:
            return
        self._values = values
        self.queue_draw()

    def values(self) -> tuple[int, int, int]:
        return self._values["Bass"], self._values["Mid"], self._values["Treble"]

    def _geom(self):
        w = self.get_width() or 300
        h = self.get_height() or 300
        return w / 2, h / 2, min(w, h) * 0.34

    def _handle_pos(self, name: str):
        cx, cy, radius = self._geom()
        angle = {"Bass": 210, "Mid": 90, "Treble": 330}[name]
        rad = math.radians(angle)
        # value -6..6 maps radius 0.55..1.0 of ring
        t = (self._values[name] + 6) / 12
        r = radius * (0.55 + 0.45 * t)
        return cx + math.cos(rad) * r, cy - math.sin(rad) * r

    def _pressed(self, _g, _n, x, y):
        self._drag = self._nearest(x, y)

    def _drag_begin(self, _g, x, y):
        self._drag = self._nearest(x, y)

    def _drag_update(self, gesture, dx, dy):
        if not self._drag:
            return
        ok, sx, sy = gesture.get_start_point()
        if not ok:
            return
        self._set_from_point(self._drag, sx + dx, sy + dy)

    def _drag_end(self, *_args):
        self._drag = None

    def _nearest(self, x, y) -> str | None:
        best, dist = None, 28
        for name, _ in self.BANDS:
            hx, hy = self._handle_pos(name)
            d = math.hypot(x - hx, y - hy)
            if d < dist:
                best, dist = name, d
        return best

    def _set_from_point(self, name: str, x: float, y: float):
        cx, cy, radius = self._geom()
        dist = math.hypot(x - cx, y - cy)
        t = (dist / radius - 0.55) / 0.45
        value = int(round(max(-6, min(6, t * 12 - 6))))
        if value != self._values[name]:
            self._values[name] = value
            self.queue_draw()
            self._on_change(*self.values())

    def _draw(self, _area, cr, width, height):
        cx, cy = width / 2, height / 2
        radius = min(width, height) * 0.34
        cr.set_source_rgb(0.11, 0.11, 0.11)
        cr.arc(cx, cy, radius + 46, 0, 2 * math.pi)
        cr.fill()
        cr.set_source_rgb(0.16, 0.16, 0.16)
        cr.arc(cx, cy, radius + 8, 0, 2 * math.pi)
        cr.fill()
        cr.set_source_rgb(0.08, 0.08, 0.08)
        cr.arc(cx, cy, 10, 0, 2 * math.pi)
        cr.fill()

        for name, angle in self.BANDS:
            rad = math.radians(angle)
            lx = cx + math.cos(rad) * (radius + 38)
            ly = cy - math.sin(rad) * (radius + 38)
            _sans(cr)
            cr.set_source_rgb(0.68, 0.68, 0.68)
            cr.set_font_size(13)
            label = f"{name} {self._values[name]:+d}"
            te = cr.text_extents(label)
            cr.save()
            cr.translate(lx, ly)
            rot = -rad + math.pi / 2
            cr.rotate(rot)
            cr.move_to(-te.width / 2, 0)
            cr.show_text(label)
            cr.restore()

            hx, hy = self._handle_pos(name)
            cr.set_source_rgb(1, 1, 1)
            cr.arc(hx, hy, 9, 0, 2 * math.pi)
            cr.fill()


class EqGraph(Gtk.DrawingArea):
    FREQ_LABELS = ("20", "50", "100", "500", "1K", "5K", "10K", "20K")

    def __init__(self):
        super().__init__()
        self.set_size_request(360, 120)
        self.set_draw_func(self._draw)
        self._gains = [0] * 8

    def set_gains(self, gains):
        values = list(gains)[:8] + [0] * max(0, 8 - len(gains))
        if values == self._gains:
            return
        self._gains = values
        self.queue_draw()

    def _draw(self, _area, cr, width, height):
        pad_x, pad_y = 16, 18
        plot_w = width - pad_x * 2
        plot_h = height - pad_y * 2
        mid = pad_y + plot_h / 2
        points = []
        for i, gain in enumerate(self._gains):
            x = pad_x + (plot_w * i / 7)
            y = mid - (gain / 12) * (plot_h / 2 - 4)
            points.append((x, y))
        cr.set_source_rgb(0.85, 0.85, 0.85)
        cr.set_dash([2, 4])
        cr.set_line_width(1.5)
        if points:
            cr.move_to(*points[0])
            for x, y in points[1:]:
                cr.line_to(x, y)
            cr.stroke()
        cr.set_dash([])
        _sans(cr)
        cr.set_font_size(10)
        cr.set_source_rgb(0.56, 0.56, 0.56)
        for i, label in enumerate(self.FREQ_LABELS):
            x = pad_x + (plot_w * i / 7)
            te = cr.text_extents(label)
            cr.move_to(x - te.width / 2, height - 4)
            cr.show_text(label)


class CircleGlyph(Gtk.DrawingArea):
    def __init__(self, kind: str):
        super().__init__()
        self._kind = kind
        self._selected = False
        self.set_size_request(36, 36)
        self.set_draw_func(self._draw)

    def set_selected(self, selected: bool):
        if selected == self._selected:
            return
        self._selected = selected
        self.queue_draw()

    def _draw(self, _area, cr, w, h):
        color = (0.07, 0.07, 0.07) if self._selected else (0.95, 0.95, 0.95)
        cr.set_source_rgb(*color)
        cr.set_line_width(2)
        cx, cy = w / 2, h / 2
        if self._kind == "nc":
            cr.arc(cx, cy, 11, 0, 2 * math.pi)
            cr.stroke()
            cr.arc(cx, cy, 4.5, 0, 2 * math.pi)
            cr.fill()
        elif self._kind == "trans":
            cr.arc(cx, cy, 3, 0, 2 * math.pi)
            cr.fill()
            for r in (7, 11):
                cr.arc(cx, cy, r, -0.7, 0.7)
                cr.stroke()
                cr.arc(cx, cy, r, math.pi - 0.7, math.pi + 0.7)
                cr.stroke()
        elif self._kind == "off":
            cr.arc(cx, cy - 2, 6, math.pi, 0)
            cr.stroke()
            cr.move_to(cx - 7, cy + 5)
            cr.line_to(cx + 7, cy + 5)
            cr.stroke()
            cr.move_to(cx - 9, cy + 9)
            cr.line_to(cx + 9, cy - 9)
            cr.stroke()
        elif self._kind == "head":
            cr.arc(cx, cy, 7, 0, 2 * math.pi)
            cr.stroke()
            cr.arc(cx - 11, cy, 2, 0, 2 * math.pi)
            cr.arc(cx + 11, cy, 2, 0, 2 * math.pi)
            cr.fill()
        elif self._kind == "fixed":
            cr.arc(cx, cy, 8, 0, 2 * math.pi)
            cr.stroke()
            cr.arc(cx, cy, 3, 0, 2 * math.pi)
            cr.fill()
        else:
            cr.arc(cx, cy, 8, 0, 2 * math.pi)
            cr.stroke()


def glyph(kind: str) -> Gtk.DrawingArea:
    area = Gtk.DrawingArea()
    area.set_size_request(28, 28)
    area.set_draw_func(lambda _a, cr, w, h: _draw_glyph(cr, w, h, kind))
    return area


def _draw_glyph(cr, w, h, kind: str):
    cr.set_source_rgb(0.95, 0.95, 0.95)
    cr.set_line_width(1.8)
    cx, cy = w / 2, h / 2
    if kind == "bass":
        for i, ht in enumerate((8, 14, 10, 16, 9)):
            cr.rectangle(4 + i * 4.5, cy - ht / 2, 2.2, ht)
        cr.fill()
    elif kind == "eq":
        cr.move_to(3, cy)
        cr.curve_to(8, cy - 8, 12, cy + 8, 17, cy)
        cr.curve_to(21, cy - 6, 24, cy + 4, 26, cy)
        cr.stroke()
    elif kind == "controls":
        cr.arc(cx, cy, 9, 0, 2 * math.pi)
        cr.stroke()
        cr.arc(cx, cy, 3, 0, 2 * math.pi)
        cr.fill()
    elif kind == "settings":
        cr.arc(cx, cy, 8, 0, 2 * math.pi)
        cr.stroke()
        cr.arc(cx, cy, 3, 0, 2 * math.pi)
        cr.stroke()
    elif kind == "about":
        cr.arc(cx, cy, 10, 0, 2 * math.pi)
        cr.stroke()
        cr.arc(cx, cy - 4, 1.3, 0, 2 * math.pi)
        cr.fill()
        cr.move_to(cx, cy - 1)
        cr.line_to(cx, cy + 6)
        cr.stroke()
    elif kind == "anc":
        cr.arc(cx, cy, 10, 0, 2 * math.pi)
        cr.stroke()
        cr.arc(cx, cy, 4, 0, 2 * math.pi)
        cr.fill()
    elif kind == "spatial":
        cr.arc(cx, cy, 8, 0, 2 * math.pi)
        cr.stroke()
        cr.arc(cx - 10, cy, 2, 0, 2 * math.pi)
        cr.arc(cx + 10, cy, 2, 0, 2 * math.pi)
        cr.fill()
    else:
        cr.arc(cx, cy, 8, 0, 2 * math.pi)
        cr.stroke()
