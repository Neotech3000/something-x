"""CLI formatting, argument aliases, and Waybar JSON for Something X."""

from __future__ import annotations

import json

from .protocol import (
    ANCMode,
    CODEC_NAMES,
    EQ_PRESETS,
    HEADPHONE_EQ_PRESETS,
    DeviceState,
    is_headphone_name,
)

ANC_ALIASES = {
    "off": ANCMode.OFF,
    "0": ANCMode.OFF,
    "on": ANCMode.NOISE_CANCELLATION,
    "anc": ANCMode.NOISE_CANCELLATION,
    "noise": ANCMode.NOISE_CANCELLATION,
    "high": ANCMode.HIGH,
    "strong": ANCMode.HIGH,
    "mid": ANCMode.MID,
    "medium": ANCMode.MID,
    "low": ANCMode.LOW,
    "weak": ANCMode.LOW,
    "adaptive": ANCMode.ADAPTIVE,
    "transparency": ANCMode.TRANSPARENCY,
    "trans": ANCMode.TRANSPARENCY,
    "passthrough": ANCMode.TRANSPARENCY,
}

EQ_ALIASES = {
    "balanced": "Balanced",
    "bass": "More Bass",
    "morebass": "More Bass",
    "treble": "More Treble",
    "moretreble": "More Treble",
    "voice": "Voice",
    "custom": "Custom",
    "advanced": "Advanced",
}

CLI_FLAGS = {
    "--battery",
    "--anc",
    "--eq",
    "--waybar",
    "--spatial",
    "--bass",
    "--latency",
    "--multipoint",
    "--wear",
    "--codec",
    "--status",
}


def resolve_anc(value: str, headphone: bool = False) -> int | None:
    mode = ANC_ALIASES.get(value.lower())
    if mode is None:
        return None
    if headphone and mode == ANCMode.NOISE_CANCELLATION:
        return ANCMode.HIGH
    if not headphone and mode in (ANCMode.HIGH, ANCMode.MID, ANCMode.LOW, ANCMode.ADAPTIVE):
        return ANCMode.NOISE_CANCELLATION
    return mode


def resolve_eq(value: str) -> str | None:
    return EQ_ALIASES.get(value.lower().replace(" ", "").replace("-", ""))


def is_single_unit(state: DeviceState, name: str = "") -> bool:
    return (
        state.headphone_battery >= 0
        or state.model_base == "B170"
        or is_headphone_name(name or state.device_name)
    )


def format_battery(state: DeviceState, name: str = "") -> str:
    if is_single_unit(state, name):
        pct = state.headphone_battery if state.headphone_battery >= 0 else state.left_battery
        if pct < 0:
            return "No battery data received."
        extra = []
        if state.headphone_charging or state.left_charging:
            extra.append("charging")
        if state.headphone_wearing or state.left_wearing:
            extra.append("worn")
        suffix = f" ({', '.join(extra)})" if extra else ""
        return f"Headphone: {pct}%{suffix}"

    parts = []
    if state.left_battery >= 0:
        charge = " charging" if state.left_charging else ""
        parts.append(f"Left: {state.left_battery}%{charge}")
    if state.right_battery >= 0:
        charge = " charging" if state.right_charging else ""
        parts.append(f"Right: {state.right_battery}%{charge}")
    if state.case_battery >= 0:
        charge = " charging" if state.case_charging else ""
        parts.append(f"Case: {state.case_battery}%{charge}")
    return "  ".join(parts) if parts else "No battery data received."


def battery_percent(state: DeviceState) -> int | None:
    if state.headphone_battery >= 0:
        return state.headphone_battery
    values = [v for v in (state.left_battery, state.right_battery) if v >= 0]
    if not values:
        return None
    return min(values)


def anc_class(mode: int) -> str:
    return {
        ANCMode.OFF: "anc-off",
        ANCMode.TRANSPARENCY: "anc-transparency",
        ANCMode.NOISE_CANCELLATION: "anc-on",
        ANCMode.HIGH: "anc-high",
        ANCMode.MID: "anc-mid",
        ANCMode.LOW: "anc-low",
        ANCMode.ADAPTIVE: "anc-adaptive",
    }.get(mode, "anc-off")


def format_waybar(state: DeviceState, name: str = "Something X", connected: bool = True) -> str:
    pct = battery_percent(state)
    anc = ANCMode.LABELS.get(state.anc_mode, "Off")
    charging = state.headphone_charging or state.left_charging or state.right_charging
    worn = state.headphone_wearing or (state.left_wearing and state.right_wearing)
    if not connected:
        payload = {
            "text": "󰋋 --",
            "tooltip": f"{name}\nDisconnected",
            "class": "disconnected",
            "percentage": 0,
        }
        return json.dumps(payload)

    text = f"{pct}%" if pct is not None else "--"
    if charging:
        text = f"{text} 󰂄"
    classes = ["connected", anc_class(state.anc_mode)]
    if pct is not None and pct <= 20:
        classes.append("battery-low")
    elif pct is not None and pct <= 50:
        classes.append("battery-mid")
    else:
        classes.append("battery-high")
    if charging:
        classes.append("charging")
    if worn:
        classes.append("worn")

    tooltip_lines = [name]
    if is_single_unit(state, name):
        hp = state.headphone_battery if state.headphone_battery >= 0 else pct
        line = f"Headphone: {hp}%" if hp is not None and hp >= 0 else "Headphone: --"
        if state.headphone_charging:
            line += " (charging)"
        if state.headphone_wearing:
            line += " · worn"
        tooltip_lines.append(line)
    else:
        if state.left_battery >= 0:
            tooltip_lines.append(f"Left: {state.left_battery}%")
        if state.right_battery >= 0:
            tooltip_lines.append(f"Right: {state.right_battery}%")
        if state.case_battery >= 0:
            tooltip_lines.append(f"Case: {state.case_battery}%")
    tooltip_lines.append(f"ANC: {anc}")
    tooltip_lines.append(f"EQ: {state.eq_preset}")
    payload = {
        "text": text,
        "tooltip": "\n".join(tooltip_lines),
        "class": " ".join(classes),
        "percentage": pct if pct is not None else 0,
    }
    return json.dumps(payload)


def format_status(state: DeviceState, name: str = "", address: str | None = None) -> str:
    from . import profiles
    from .protocol import resolve_colorway

    lines = [format_battery(state, name)]
    lines.append(f"ANC: {ANCMode.LABELS.get(state.anc_mode, state.anc_mode)}")
    lines.append(f"EQ: {state.eq_preset}")
    if state.model_base:
        lines.append(f"Model: {state.model_base}")
    if is_single_unit(state, name):
        lines.append(f"Spatial: {state.spatial_mode}")
        bass = f"on {state.bass_level}" if state.bass_enabled else "off"
        lines.append(f"Bass Boost: {bass}")
        lines.append(f"Low Latency: {'on' if state.low_latency else 'off'}")
        lines.append(f"Multipoint: {'on' if state.multipoint else 'off'}")
        lines.append(f"Wear Detection: {'on' if state.in_ear_detection else 'off'}")
        lines.append(f"Codec: {CODEC_NAMES.get(state.codec, state.codec)}")
        override = profiles.get_colorway(address) if address else "auto"
        colorway = resolve_colorway(override, state.detected_colorway, state.serial_number)
        if colorway:
            lines.append(f"Colorway: {colorway.capitalize()}")
    return "\n".join(lines)


def known_eq_names(headphone: bool = False) -> list[str]:
    return list(HEADPHONE_EQ_PRESETS if headphone else EQ_PRESETS)
