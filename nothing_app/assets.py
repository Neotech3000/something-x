"""Cached package assets. Decode each texture once and reuse it."""

from __future__ import annotations

import importlib.resources
import os

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gtk

_HEADPHONE_TEXTURE: Gdk.Texture | None | bool = None
WIDE_LAYOUT_MIN_WIDTH = 680


def is_wide_layout(width: int) -> bool:
    return width >= WIDE_LAYOUT_MIN_WIDTH


def headphone_png_path() -> str | None:
    try:
        ref = importlib.resources.files("nothing_app.data").joinpath("headphone1.png")
        with importlib.resources.as_file(ref) as path:
            resolved = str(path)
            if os.path.isfile(resolved):
                return resolved
    except Exception:
        pass
    fallback = os.path.join(os.path.dirname(__file__), "data", "headphone1.png")
    return fallback if os.path.isfile(fallback) else None


def headphone_texture() -> Gdk.Texture | None:
    """Return the cached Headphone (1) texture, or None if the asset is missing."""
    global _HEADPHONE_TEXTURE
    if _HEADPHONE_TEXTURE is False:
        return None
    if isinstance(_HEADPHONE_TEXTURE, Gdk.Texture):
        return _HEADPHONE_TEXTURE
    path = headphone_png_path()
    if not path:
        _HEADPHONE_TEXTURE = False
        return None
    try:
        _HEADPHONE_TEXTURE = Gdk.Texture.new_from_filename(path)
    except Exception:
        _HEADPHONE_TEXTURE = False
        return None
    return _HEADPHONE_TEXTURE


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


def headphone_picture(width: int = 280, height: int = 260) -> Gtk.Picture | None:
    texture = headphone_texture()
    if texture is None:
        return None
    return _SizedPicture(texture, width, height)


def headphone_hero(width: int = 240, height: int = 210) -> Gtk.Widget | None:
    return headphone_picture(width, height)
