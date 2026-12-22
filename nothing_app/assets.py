"""Cached package assets. Decode each texture once and reuse it."""

from __future__ import annotations

import importlib.resources
import os

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gtk

_TEXTURES: dict[str, Gdk.Texture | None | bool] = {}
WIDE_LAYOUT_MIN_WIDTH = 680
_HEADPHONE_FILES = {
    "black": "headphone1-black.png",
    "white": "headphone1.png",
}


def is_wide_layout(width: int) -> bool:
    return width >= WIDE_LAYOUT_MIN_WIDTH


def normalize_colorway(colorway: str | None) -> str:
    return "black" if colorway == "black" else "white"


def headphone_png_name(colorway: str | None = "white") -> str:
    return _HEADPHONE_FILES[normalize_colorway(colorway)]


def headphone_png_path(colorway: str | None = "white") -> str | None:
    name = headphone_png_name(colorway)
    try:
        ref = importlib.resources.files("nothing_app.data").joinpath(name)
        with importlib.resources.as_file(ref) as path:
            resolved = str(path)
            if os.path.isfile(resolved):
                return resolved
    except Exception:
        pass
    fallback = os.path.join(os.path.dirname(__file__), "data", name)
    return fallback if os.path.isfile(fallback) else None


def headphone_texture(colorway: str | None = "white") -> Gdk.Texture | None:
    """Return the cached Headphone (1) texture for a colorway, or None if missing."""
    key = normalize_colorway(colorway)
    cached = _TEXTURES.get(key)
    if cached is False:
        return None
    if isinstance(cached, Gdk.Texture):
        return cached
    path = headphone_png_path(key)
    if not path:
        _TEXTURES[key] = False
        return None
    try:
        texture = Gdk.Texture.new_from_filename(path)
    except Exception:
        _TEXTURES[key] = False
        return None
    _TEXTURES[key] = texture
    return texture


class _SizedPicture(Gtk.Picture):
    """Picture that reports a fixed request so the 587×640 asset cannot dominate layout."""

    def __init__(self, texture: Gdk.Texture, width: int, height: int):
        super().__init__()
        self._req_w = width
        self._req_h = height
        self.set_paintable(texture)
        self.set_content_fit(Gtk.ContentFit.CONTAIN)
        self.set_can_shrink(True)
        self.set_hexpand(False)
        self.set_vexpand(False)
        self.set_halign(Gtk.Align.CENTER)
        self.add_css_class("nx-hero-picture")

    def do_measure(self, orientation, _for_size):
        size = self._req_w if orientation == Gtk.Orientation.HORIZONTAL else self._req_h
        return (size, size, -1, -1)

    def set_colorway(self, colorway: str | None):
        texture = headphone_texture(colorway)
        if texture is not None:
            self.set_paintable(texture)


def headphone_picture(
    width: int = 280, height: int = 260, colorway: str | None = "white"
) -> Gtk.Picture | None:
    texture = headphone_texture(colorway)
    if texture is None:
        return None
    return _SizedPicture(texture, width, height)


def headphone_hero(width: int = 240, height: int = 210, colorway: str | None = "white") -> Gtk.Widget | None:
    return headphone_picture(width, height, colorway)


def apply_headphone_colorway(widget: Gtk.Widget | None, colorway: str | None):
    if widget is not None and hasattr(widget, "set_colorway"):
        widget.set_colorway(colorway)
