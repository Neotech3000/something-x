import os
import socket
import struct
import subprocess
import threading
import time
from dataclasses import dataclass
from gi.repository import GLib, GObject

_DEBUG = bool(os.getenv("SOMETHING_X_DEBUG"))
_QUIET = False
_UI_VISIBLE = False
_WEAR_POLL_MS = 5000


def set_ui_visible(visible: bool):
    """Pause wear polling while the window is hidden in tray/background mode."""
    global _UI_VISIBLE
    _UI_VISIBLE = bool(visible)


def _log(*args, **kwargs):
    if not _QUIET:
        print(*args, **kwargs)


# ── 0x55 protocol (from APK decompilation: Nothing Ear 3 / Donphan) ────────────
#
# Frame layout (both directions):
#   [SOF:1=0x55][ctrl:2 LE][cmd:2 LE][len:2 LE][fsn:1][payload:len][crc:2 if ctrl&0x20]
#
# All outgoing frames use ctrl=0x0160 with CRC16-ARC appended.
# APK: sendDataNeedCrc()=true for all commands; device silently drops SETs if any
# non-CRC frames were sent in the session.
#
# TX: send raw 16-bit cmd ID as-is (bit 15 preserved).
# RX: device sends responses with bit 15 cleared; normalize: received_cmd | 0x8000.
#
# CRC covers: SOF + ctrl(2) + cmd(2) + len(2) + FSN + payload
# CRC16-IBM/ARC: init=0xFFFF, poly=0xA001 (reflected 0x8005)

_SOF = 0x55
_CTRL_HOST_CRC = 0x0160  # all outgoing frames: CRC + multiFrames + deviceType=1

# Query commands (0xC0xx) – app→device, response has bit15 cleared
_CMD_PROTO_VERSION = 0xC001  # activation handshake (isNeedActivate=true)
_CMD_REMOTE_CONF = 0xC006  # GET_REMOTE_CONFIGURATION — serial number (UTF-8 string)
_CMD_BATTERY = 0xC007
_CMD_EARPHONE = 0xC00A
_CMD_COLOR_ID = 0xC00C  # GET_REMOTE_COLOR_ID — 0x01 black, 0x09 white
_CMD_NOISE_RED = 0xC01E  # get ANC state; payload [0x03] = request 3 entries
_CMD_EQ_MODE = 0xC01F
_CMD_HOST_VERSION = 0xC042  # GET_HOST_VERSION_DEVICE — firmware version (UTF-8 string)
_CMD_MODEL_ID = 0xC01C  # GET device model; reply is 2 bytes LE (0xB170 → 70 b1)
_CMD_INEAR = 0xC00E  # GET extra-feature table (wear detection is feature id 1)
_CMD_GESTURES = 0xC018  # GET control mapping
_CMD_DUAL = 0xC027  # GET multipoint / dual connection
_CMD_CODEC = 0xC029  # GET audio codec
_CMD_LATENCY = 0xC041  # GET low-latency mode
_CMD_ADV_EQ_STATUS = 0xC04C  # GET advanced EQ switch
_CMD_ADV_EQ = 0xC04D  # GET advanced 8-band curve
_CMD_BASS = 0xC04E  # GET bass boost
_CMD_SPATIAL = 0xC04F  # GET spatial audio

# SET commands (0xF0xx) – app→device, ACK has bit15 cleared
_CMD_SET_ACTIVATED = 0xF001  # activation response; no payload
_CMD_SET_GESTURES = 0xF003  # payload: [0x01, side, control, gesture, action]
_CMD_SET_INEAR = 0xF004  # payload: [0x01, 0x01, on]
_CMD_SET_NOISE_RED = 0xF00F  # payload: [0x01, anc_val, 0x00]
_CMD_SET_EQ = 0xF010  # payload: [eq_val] or [eq_val, 0x00]
_CMD_SET_DUAL = 0xF01A  # payload: [on]
_CMD_SET_CODEC = 0xF01C  # payload: [codec]; writing reboots the headphones
_CMD_LISTENING_MODE = 0xC050  # GET listening-mode preset (B172 / B168)
_CMD_SET_LISTENING_MODE = 0xF01D  # SET listening mode; payload: [level, 0x00]
_CMD_SET_LATENCY = 0xF040  # payload: [1] on, [2] off
_CMD_CUSTOM_EQ = 0xC044  # GET the 3-band parametric curve behind "Custom"
_CMD_SET_CUSTOM_EQ = 0xF041  # SET that curve
_CMD_SET_ADV_EQ_STATUS = 0xF04F  # payload: [on, 0x00]
_CMD_SET_ADV_EQ = 0xF050  # SET advanced 8-band curve
_CMD_SET_BASS = 0xF051  # payload: [enabled, wire_level]
_CMD_SET_SPATIAL = 0xF052  # payload: [on, head_tracking]


def _crc16(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b & 0xFF
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if (crc & 1) else crc >> 1
    return crc & 0xFFFF


# Device event notifications (0xE0xx) – device→app, bit15 always set
_EVT_BATTERY = 0xE001
_EVT_STATUS = 0xE002
_EVT_NOISE_RED = 0xE003

# Battery payload: [type:1][val:1] pairs
#   type 2=left  3=right  4=case  6=stereo (single-unit devices: headphones)
#   val: bit7=charging, bits[6:0]=percent
_BAT_LEFT = 2
_BAT_RIGHT = 3
_BAT_CASE = 4
_BAT_STEREO = 6  # Nothing Headphone (1): one battery, no case, no left/right

# ANC wire values for SET_NOISE_RED payload byte [1] (type=1 = NOISE_REDUCTION_MODE triplet)
# These are MODE constants from DeviceNoiseReduction.java, NOT the VALUE constants.
# VALUE_NOISE_REDUCTION_CLOSE=0 and VALUE_PASS_THROUGH=0xFE are for type=2 (level) entries.
_ANC_OFF = 5  # MODE_NOISE_REDUCTION_CLOSE
_ANC_STRONG = 1  # MODE_NOISE_REDUCTION_STRONG  (confirmed working)
_ANC_MEDIUM = 2  # MODE_NOISE_REDUCTION_MEDIUM
_ANC_WEAK = 3  # MODE_NOISE_REDUCTION_WEAK
_ANC_ADAPTIVE = 4  # MODE_NOISE_REDUCTION_ADAPTIVE
_ANC_TRANSPARENCY = 7  # MODE_PASS_THROUGH

# ── Legacy 0x03/0x02 protocol (ch17 status-only stream) ──────────────────────
# Still used for battery parsing from the old status channel fallback.
_L_DEV_HDR = 0x03
_L_HOST_HDR = 0x02
_L_INIT = 0x01  # init handshake, echo back
_L_STATE = 0x02
_L_BATTERY = 0x03

# ── Channel probe priority ───────────────────────────────────────────────────
_PROBE_CHANNELS = [15, 17, 16, 18, 14, 13, 12, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1]


# ── Public enumerations ──────────────────────────────────────────────────────


class ANCMode:
    OFF = 0
    NOISE_CANCELLATION = 1
    TRANSPARENCY = 2
    HIGH = 3
    MID = 4
    LOW = 5
    ADAPTIVE = 6
    LABELS = {
        OFF: "Off",
        NOISE_CANCELLATION: "ANC",
        TRANSPARENCY: "Transparency",
        HIGH: "High",
        MID: "Mid",
        LOW: "Low",
        ADAPTIVE: "Adaptive",
    }


# Nothing Ear / Headphone EQ wire values (C01F / F010). Confirmed against
# swift-nothing-ear, BudsLink, and hardware notes: 0 Balanced, 1 Voice,
# 2 More Treble, 3 More Bass, 5 Custom. something-x previously swapped
# More Bass and Voice.
EQ_PRESETS = {
    "Balanced": 0,
    "Voice": 1,
    "More Treble": 2,
    "More Bass": 3,
}
EQ_PRESET_NAMES = {v: k for k, v in EQ_PRESETS.items()}
EQ_PRESET_NAMES[5] = "Custom"
EQ_PRESET_NAMES[6] = "Advanced"

HEADPHONE_EQ_PRESETS = {
    "Balanced": 0,
    "Voice": 1,
    "More Treble": 2,
    "More Bass": 3,
    "Custom": 5,
    "Advanced": 6,
}

HEADPHONE_MODELS = frozenset({"B170"})
MODEL_ID_B170 = 0xB170

SPATIAL_OFF = "off"
SPATIAL_FIXED = "fixed"
SPATIAL_HEAD = "head"
SPATIAL_MODES = (SPATIAL_OFF, SPATIAL_FIXED, SPATIAL_HEAD)

CODEC_AAC = 0
CODEC_LDAC = 2
CODEC_NAMES = {CODEC_AAC: "AAC", CODEC_LDAC: "LDAC"}

# Headphone (1) control slots: (side, control, gesture)
HP_CTRL_BUTTON_PRESS = (0x06, 0x0A, 0x01)
HP_CTRL_BUTTON_HOLD = (0x06, 0x0A, 0x07)
HP_CTRL_ROLLER_HOLD = (0x06, 0x01, 0x07)

HP_CONTROL_ACTIONS = {
    "None": 0x01,
    "Noise control": 0x0A,
    "Voice assistant": 0x0B,
    "Spatial audio": 0x1B,
    "Mic mute": 0x1D,
    "Channel hop": 0x20,
    "Next EQ preset": 0x22,
}
HP_CONTROL_ACTION_NAMES = {v: k for k, v in HP_CONTROL_ACTIONS.items()}
HP_ROLLER_ACTIONS = {
    "None": 0x01,
    "Noise control": 0x0A,
}

ADVANCED_EQ_BANDS = (55, 110, 220, 440, 1320, 3300, 6600, 13200)
ADVANCED_EQ_RANGE = (-12, 12)
ADVANCED_EQ_TYPES = (0, 1, 1, 1, 1, 1, 1, 2)  # low shelf, peaking..., high shelf

# CMF Buds Pro 2 / CMF Buds (B172 / B168) do not use the Nothing Ear EQ presets
# above. They expose "listening modes": a different command, a different value
# set, and a Custom slot backed by the 3-band parametric curve on the device.
LISTENING_MODES = {
    "Balanced": 0,
    "Rock": 1,
    "Electronic": 2,
    "Pop": 3,
    "Enhance Vocals": 4,
    "Classical": 5,
    "Custom": 6,
}
LISTENING_MODE_NAMES = {v: k for k, v in LISTENING_MODES.items()}

_LISTENING_MODE_MODELS = frozenset({"B172", "B168"})

# The "Custom" listening mode plays a 3-band parametric curve stored on the
# device. Only the three gains are user-editable; the frequencies and Q values
# below are fixed by the firmware and echoed back untouched.
CUSTOM_EQ_BANDS = (("Bass", 140), ("Mid", 980), ("Treble", 3500))
CUSTOM_EQ_RANGE = (-6, 6)

# Wire layout: [count][preamp f32][id][gain f32][freq f32][q f32] * 3 + padding.
# Gains sit at payload offsets 6, 19 and 32, in device band order: mid, treble,
# bass. Everything else is left exactly as the firmware sends it.
_CUSTOM_EQ_TEMPLATE = bytes(
    [
        0x03,
        0x00,
        0x00,
        0x00,
        0x00,
        0x01,
        0x00,
        0x00,
        0x00,
        0x00,
        0x00,
        0x00,
        0x75,
        0x44,
        0xC3,
        0xF5,
        0x28,
        0x3F,
        0x02,
        0x00,
        0x00,
        0x00,
        0x00,
        0x00,
        0xC0,
        0x5A,
        0x45,
        0x00,
        0x00,
        0x80,
        0x3F,
        0x00,
        0x00,
        0x00,
        0x00,
        0x00,
        0x00,
        0x00,
        0x0C,
        0x43,
        0xCD,
        0xCC,
        0x4C,
        0x3F,
        0x00,
        0x00,
        0x00,
        0x00,
        0x00,
        0x00,
        0x00,
        0x00,
        0x00,
    ]
)
_CUSTOM_EQ_GAIN_OFFSETS = (6, 19, 32)  # mid, treble, bass


def _eq_float(value: float, preamp: bool = False) -> bytes:
    """Encode a gain as the firmware expects: float32, byte-reversed, plus the
    two sign quirks the official app applies."""
    if preamp and value >= 0:
        return bytes([0x00, 0x00, 0x00, 0x80])  # -0.0
    be = bytearray(struct.pack(">f", value))
    if value != 0.0 and be[0] == 0 and be[1] == 0 and be[2] == 0:
        be[3] = (be[3] | 0x80) & 0xFF
    return bytes(reversed(be))


def _eq_float_decode(raw: bytes) -> float:
    return struct.unpack(">f", bytes(reversed(raw)))[0]


# Serial-number SKU -> model base. The serial arrives via _CMD_REMOTE_CONF.
_SKU_TO_MODEL_BASE = {
    sku: base
    for skus, base in (
        (("01", "02", "03", "04", "06", "07", "08", "10"), "B181"),
        (("14", "15", "16"), "B157"),
        (("17", "18", "19", "27", "28", "29"), "B155"),
        (("30", "31", "32", "33", "34", "35"), "B163"),
        (("48", "49", "50", "51", "52", "53"), "B164"),
        (("54", "55", "56", "57", "58", "59"), "B168"),
        (("61", "62", "69", "70", "74", "75"), "B171"),
        (("63", "64", "65", "66", "67", "68", "71", "72", "73"), "B162"),
        (("76", "77", "78", "79", "80", "81", "82", "83"), "B172"),
        (("11200005",), "B174"),
        (("B170",), "B170"),
    )
    for sku in skus
}


def _resolve_model_base(serial: str | None) -> str | None:
    """Map a device serial to its model base, e.g. "13...76..." -> "B172"."""
    if not serial:
        return None
    head = serial[:2]
    if head == "MA":
        year = serial[6:8]
        if year in ("22", "23"):
            sku = "14"
        elif year == "24":
            sku = "11200005"
        else:
            return None
    elif head in ("SH", "13"):
        sku = serial[4:6]
    else:
        return None
    return _SKU_TO_MODEL_BASE.get(sku)


COLORWAY_AUTO = "auto"
COLORWAY_BLACK = "black"
COLORWAY_WHITE = "white"
_COLOR_ID_MAP = {0x01: COLORWAY_BLACK, 0x09: COLORWAY_WHITE}
_SERIAL_SKU_COLORWAY = {"603": COLORWAY_BLACK, "606": COLORWAY_WHITE}


def parse_color_id(payload: bytes) -> str | None:
    """Decode a C00C reply. 0x01 is black and 0x09 is white."""
    if not payload:
        return None
    mapped = _COLOR_ID_MAP.get(payload[0])
    if mapped:
        return mapped
    for byte in payload[1:]:
        mapped = _COLOR_ID_MAP.get(byte)
        if mapped:
            return mapped
    return None


def colorway_from_serial(serial: str | None) -> str | None:
    """Headphone (1) serials starting with M3 encode SKU in characters 4–6."""
    if not serial:
        return None
    serial = serial.strip()
    if serial.startswith("M3") and len(serial) >= 6:
        return _SERIAL_SKU_COLORWAY.get(serial[3:6])
    return None


def resolve_colorway(
    override: str | None,
    detected: str | None,
    serial: str | None = None,
) -> str | None:
    """Manual override wins; otherwise C00C, then the M3 serial SKU."""
    if override in (COLORWAY_BLACK, COLORWAY_WHITE):
        return override
    if detected in (COLORWAY_BLACK, COLORWAY_WHITE):
        return detected
    return colorway_from_serial(serial)


def parse_model_id(payload: bytes) -> str | None:
    """Decode a C01C reply. Headphone (1) returns little-endian 0xB170 (`70 b1`)."""
    if not payload:
        return None
    if len(payload) >= 2:
        value = payload[0] | (payload[1] << 8)
        if value == MODEL_ID_B170:
            return "B170"
        # Some firmwares prefix a count/status byte.
        if len(payload) >= 3:
            value = payload[1] | (payload[2] << 8)
            if value == MODEL_ID_B170:
                return "B170"
    text = payload.decode(errors="ignore").upper()
    if "B170" in text:
        return "B170"
    hexed = payload.hex().upper()
    if "70B1" in hexed or "B170" in hexed:
        return "B170"
    return None


def is_headphone_name(name: str | None) -> bool:
    if not name:
        return False
    lowered = name.lower()
    return "nothing headphone (1)" in lowered and "pro" not in lowered


def anc_wire_value(mode: int) -> int:
    return {
        ANCMode.OFF: _ANC_OFF,
        ANCMode.TRANSPARENCY: _ANC_TRANSPARENCY,
        ANCMode.NOISE_CANCELLATION: _ANC_STRONG,
        ANCMode.HIGH: _ANC_STRONG,
        ANCMode.MID: _ANC_MEDIUM,
        ANCMode.LOW: _ANC_WEAK,
        ANCMode.ADAPTIVE: _ANC_ADAPTIVE,
    }.get(mode, _ANC_STRONG)


def encode_advanced_eq(gains: list[int] | tuple[int, ...], profile: int = 0) -> bytes:
    lo, hi = ADVANCED_EQ_RANGE
    values = [max(lo, min(hi, int(g))) for g in list(gains)[:8]]
    while len(values) < 8:
        values.append(0)
    buf = bytearray([profile & 0xFF, 8])
    buf += struct.pack("<f", 0.0)
    for gain, freq, typ in zip(values, ADVANCED_EQ_BANDS, ADVANCED_EQ_TYPES, strict=True):
        buf.append(typ)
        buf += struct.pack("<fff", float(gain), float(freq), 1.0)
    return bytes(buf)


def decode_advanced_eq(payload: bytes) -> tuple[int, ...] | None:
    if len(payload) < 6:
        return None
    nbands = payload[1]
    offset = 6
    gains: list[int] = []
    for _ in range(nbands):
        if offset + 13 > len(payload):
            break
        gain = struct.unpack_from("<f", payload, offset + 1)[0]
        gains.append(int(round(gain)))
        offset += 13
    if not gains:
        return None
    while len(gains) < 8:
        gains.append(0)
    return tuple(gains[:8])


@dataclass
class DeviceState:
    left_battery: int = -1
    right_battery: int = -1
    case_battery: int = -1
    headphone_battery: int = -1
    left_charging: bool = False
    right_charging: bool = False
    case_charging: bool = False
    headphone_charging: bool = False
    anc_mode: int = ANCMode.OFF
    eq_preset: str = "Balanced"
    in_ear_detection: bool = True
    auto_pause: bool = True
    firmware_version: str = "—"
    serial_number: str = "—"
    detected_colorway: str | None = None
    color_id_queried: bool = False
    left_wearing: bool = False
    right_wearing: bool = False
    headphone_wearing: bool = False
    # None = not yet determined (show all); frozenset = confirmed supported modes
    supported_anc_modes: frozenset | None = None
    # Model base resolved from the serial or C01C, e.g. "B172" / "B170".
    model_base: str | None = None
    # Custom-mode parametric gains in dB, as (bass, mid, treble).
    custom_eq: tuple[int, int, int] = (0, 0, 0)
    advanced_eq: tuple[int, ...] = (0, 0, 0, 0, 0, 0, 0, 0)
    advanced_eq_enabled: bool = False
    spatial_mode: str = SPATIAL_OFF
    bass_enabled: bool = False
    bass_level: int = 1
    low_latency: bool = False
    multipoint: bool = False
    codec: int = CODEC_AAC
    button_press_action: int = HP_CONTROL_ACTIONS["Voice assistant"]
    button_hold_action: int = HP_CONTROL_ACTIONS["Noise control"]
    roller_hold_action: int = HP_ROLLER_ACTIONS["Noise control"]
    device_name: str = ""


# ── Device class ─────────────────────────────────────────────────────────────


class NothingDevice(GObject.Object):
    __gsignals__ = {
        "state-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "connected": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "disconnected": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }
    _LOW_BAT_THRESHOLDS = (20, 15, 10, 5)

    def __init__(self, address: str, name: str = ""):
        super().__init__()
        self.address = address
        self.state = DeviceState()
        self._sock: socket.socket | None = None
        self._rfcomm_connected = False
        self._fsn = 0
        self._activated = False
        self._anc_debounce_id: int | None = None
        # Saved preset waiting for the model to be identified; the command to
        # use depends on it, and the serial arrives after activation.
        self._pending_eq_restore: str | None = None
        self._anc_pending_mode: int = ANCMode.OFF
        self._last_anc_level: int = _ANC_STRONG
        self._thread: threading.Thread | None = None
        self._low_bat_notified: dict[str, set[int]] = {}
        self._low_bat_seen: set[str] = set()
        self._wear_both_removed: bool = False
        self._wear_paused: bool = False
        self._wear_poll_id: int | None = None
        if name:
            self.state.device_name = name
            if is_headphone_name(name):
                self._apply_model_base("B170")

    # ── Public API ────────────────────────────────────────────────────────────

    def connect_rfcomm(self):
        if self._thread and self._thread.is_alive():
            return

        def _run():
            # Always fall through to the probe list: SDP may answer with
            # channels that exist but do not speak the Nothing protocol (e.g.
            # only AVRCP ch3 on some devices). Discovered channels keep
            # priority; dict.fromkeys dedupes while preserving order.
            channels = list(dict.fromkeys(list(self._discover_channels()) + _PROBE_CHANNELS))
            selected = self._select_channel(channels)
            if selected is not None:
                sock, initial, ch = selected
                self._sock = sock
                self._rfcomm_connected = True
                _log(f"[protocol] using ch{ch}")
                GLib.idle_add(self.emit, "connected")
                # The probe already sent GET_PROTOCOL_VERSION; the response is
                # in `initial` and will trigger activation + queries inside recv_loop.
                self._recv_loop(initial)
                return
            _log(
                f"[protocol] no responsive channel found for {self.address}\n"
                "[protocol] tip: sudo usermod -aG bluetooth $USER and re-login"
            )

        self._thread = threading.Thread(target=_run, daemon=True)
        self._thread.start()

    def disconnect_rfcomm(self):
        self.stop_wear_poll()
        self._rfcomm_connected = False
        if self._sock:
            try:
                self._sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    @property
    def rfcomm_connected(self) -> bool:
        return self._rfcomm_connected

    def set_anc_mode(self, mode: int):
        self.state.anc_mode = mode
        GLib.idle_add(self.emit, "state-changed")
        if self._anc_debounce_id is not None:
            GLib.source_remove(self._anc_debounce_id)
        self._anc_pending_mode = mode
        self._anc_debounce_id = GLib.timeout_add(300, self._do_set_anc)
        from . import profiles

        profiles.save(self.address, mode, self.state.eq_preset)

    def _do_set_anc(self):
        self._anc_debounce_id = None
        if not self._activated:
            return False
        mode = self._anc_pending_mode
        val = anc_wire_value(mode)
        label = ANCMode.LABELS.get(mode, mode)
        self._x55_send(_CMD_SET_NOISE_RED, bytes([0x01, val, 0x00]), label=f"ANC={label}")
        return False

    @property
    def uses_listening_mode(self) -> bool:
        """True when this model exposes listening modes instead of EQ presets."""
        return self.state.model_base in _LISTENING_MODE_MODELS

    @property
    def is_headphone(self) -> bool:
        return self.state.model_base in HEADPHONE_MODELS or is_headphone_name(self.state.device_name)

    @property
    def is_single_unit(self) -> bool:
        return self.is_headphone or self.state.headphone_battery >= 0

    def eq_preset_map(self) -> dict:
        if self.uses_listening_mode:
            return LISTENING_MODES
        if self.is_headphone:
            return HEADPHONE_EQ_PRESETS
        return EQ_PRESETS

    def _apply_serial_colorway(self) -> bool:
        """Use the M3 serial SKU when C00C is missing or unknown."""
        if self.state.detected_colorway in (COLORWAY_BLACK, COLORWAY_WHITE) and self.state.color_id_queried:
            return False
        color = colorway_from_serial(self.state.serial_number)
        if color and color != self.state.detected_colorway:
            self.state.detected_colorway = color
            _log(f"[protocol] colorway={color} (serial SKU)")
            return True
        return False

    def _apply_model_base(self, base: str):
        if not base or base == self.state.model_base:
            return
        self.state.model_base = base
        _log(f"[protocol] model={base}")
        if base in HEADPHONE_MODELS:
            self.state.supported_anc_modes = frozenset(
                [
                    ANCMode.OFF,
                    ANCMode.TRANSPARENCY,
                    ANCMode.LOW,
                    ANCMode.MID,
                    ANCMode.HIGH,
                    ANCMode.ADAPTIVE,
                ]
            )
            if self.state.anc_mode == ANCMode.NOISE_CANCELLATION:
                self.state.anc_mode = ANCMode.HIGH
        pending, self._pending_eq_restore = self._pending_eq_restore, None
        if pending:
            self._send_eq_preset(pending, prefix="restore ")
        if base in _LISTENING_MODE_MODELS:
            self._x55_send(_CMD_LISTENING_MODE)
            self._x55_send(_CMD_CUSTOM_EQ)
        elif base in HEADPHONE_MODELS:
            self._query_headphone_features()

    def _query_headphone_features(self):
        if not self._activated:
            return
        self._x55_send(_CMD_MODEL_ID)
        self._x55_send(_CMD_EQ_MODE)
        self._x55_send(_CMD_CUSTOM_EQ)
        self._x55_send(_CMD_ADV_EQ_STATUS)
        self._x55_send(_CMD_ADV_EQ, bytes([0x00]))
        self._x55_send(_CMD_BASS)
        self._x55_send(_CMD_SPATIAL)
        self._x55_send(_CMD_LATENCY)
        self._x55_send(_CMD_DUAL)
        self._x55_send(_CMD_CODEC)
        self._x55_send(_CMD_INEAR)
        self._x55_send(_CMD_GESTURES)
        self._x55_send(_CMD_COLOR_ID)

    def _send_eq_preset(self, preset: str, prefix: str = ""):
        if self.uses_listening_mode:
            if preset not in LISTENING_MODES:
                # A preset name saved against a different model. Leave the
                # device on whatever it is already set to rather than guessing.
                _log(f"[protocol] ignoring stale preset {preset!r} for {self.state.model_base}")
                return
            self._x55_send(
                _CMD_SET_LISTENING_MODE,
                bytes([LISTENING_MODES[preset], 0x00]),
                label=f"{prefix}listening mode={preset}",
            )
            return
        preset_map = self.eq_preset_map()
        if preset not in preset_map:
            _log(f"[protocol] ignoring unknown preset {preset!r}")
            return
        if preset == "Advanced" and self.is_headphone:
            self._x55_send(_CMD_SET_ADV_EQ_STATUS, bytes([0x01, 0x00]), label=f"{prefix}EQ=Advanced")
            self._x55_send(_CMD_ADV_EQ, bytes([0x00]))
            return
        if self.is_headphone:
            self._x55_send(_CMD_SET_ADV_EQ_STATUS, bytes([0x00, 0x00]), label="advanced EQ off")
            self._x55_send(
                _CMD_SET_EQ,
                bytes([preset_map[preset], 0x00]),
                label=f"{prefix}EQ={preset}",
            )
            if preset == "Custom":
                self._x55_send(_CMD_CUSTOM_EQ)
            return
        self._x55_send(_CMD_SET_EQ, bytes([preset_map.get(preset, 0)]), label=f"{prefix}EQ={preset}")

    def set_custom_eq(self, bass: int, mid: int, treble: int):
        """Write the 3-band curve used by the Custom listening mode."""
        lo, hi = CUSTOM_EQ_RANGE
        bass, mid, treble = (max(lo, min(hi, int(v))) for v in (bass, mid, treble))
        self.state.custom_eq = (bass, mid, treble)
        GLib.idle_add(self.emit, "state-changed")
        if not self._activated:
            return
        gains = (mid, treble, bass)  # device band order
        buf = bytearray(_CUSTOM_EQ_TEMPLATE)
        buf[1:5] = _eq_float(-max(gains), preamp=True)
        for offset, gain in zip(_CUSTOM_EQ_GAIN_OFFSETS, gains, strict=True):
            buf[offset : offset + 4] = _eq_float(float(gain))
        self._x55_send(
            _CMD_SET_CUSTOM_EQ,
            bytes(buf),
            label=f"custom EQ bass={bass:+d} mid={mid:+d} treble={treble:+d}",
        )
        if self.is_headphone:
            self._x55_send(_CMD_SET_EQ, bytes([EQ_PRESETS["Custom"], 0x00]), label="EQ=Custom")

    def set_advanced_eq(self, gains: list[int] | tuple[int, ...]):
        encoded = encode_advanced_eq(gains)
        decoded = decode_advanced_eq(encoded) or tuple(int(g) for g in gains)
        self.state.advanced_eq = decoded
        self.state.advanced_eq_enabled = True
        self.state.eq_preset = "Advanced"
        GLib.idle_add(self.emit, "state-changed")
        if not self._activated:
            return
        self._x55_send(_CMD_SET_ADV_EQ_STATUS, bytes([0x01, 0x00]), label="advanced EQ on")
        self._x55_send(_CMD_SET_ADV_EQ, encoded, label="advanced EQ curve")

    def set_eq_preset(self, preset: str):
        self.state.eq_preset = preset
        GLib.idle_add(self.emit, "state-changed")
        if not self._activated:
            return
        self._send_eq_preset(preset)
        from . import profiles

        profiles.save(self.address, self.state.anc_mode, preset)

    def set_in_ear_detection(self, enabled: bool):
        self.state.in_ear_detection = enabled
        GLib.idle_add(self.emit, "state-changed")
        if not self._activated:
            return
        self._x55_send(
            _CMD_SET_INEAR,
            bytes([0x01, 0x01, 0x01 if enabled else 0x00]),
            label=f"wear detection={'on' if enabled else 'off'}",
        )

    def set_spatial_mode(self, mode: str):
        mode = mode.lower()
        if mode in ("head tracking", "head-tracked", "headtracked", "tracking"):
            mode = SPATIAL_HEAD
        if mode not in SPATIAL_MODES:
            return
        self.state.spatial_mode = mode
        GLib.idle_add(self.emit, "state-changed")
        if not self._activated:
            return
        payload = {
            SPATIAL_OFF: bytes([0x00, 0x00]),
            SPATIAL_FIXED: bytes([0x01, 0x00]),
            SPATIAL_HEAD: bytes([0x01, 0x01]),
        }[mode]
        self._x55_send(_CMD_SET_SPATIAL, payload, label=f"spatial={mode}")

    def set_bass_boost(self, enabled: bool, level: int | None = None):
        if level is None:
            level = self.state.bass_level
        level = max(1, min(5, int(level)))
        self.state.bass_enabled = bool(enabled)
        self.state.bass_level = level
        GLib.idle_add(self.emit, "state-changed")
        if not self._activated:
            return
        wire = level * 2
        self._x55_send(
            _CMD_SET_BASS,
            bytes([0x01 if enabled else 0x00, wire]),
            label=f"bass={'on' if enabled else 'off'} level={level}",
        )

    def set_low_latency(self, enabled: bool):
        self.state.low_latency = bool(enabled)
        GLib.idle_add(self.emit, "state-changed")
        if not self._activated:
            return
        self._x55_send(_CMD_SET_LATENCY, bytes([0x01 if enabled else 0x02]), label=f"latency={enabled}")

    def set_multipoint(self, enabled: bool):
        self.state.multipoint = bool(enabled)
        GLib.idle_add(self.emit, "state-changed")
        if not self._activated:
            return
        self._x55_send(_CMD_SET_DUAL, bytes([0x01 if enabled else 0x00]), label=f"multipoint={enabled}")

    def set_codec(self, codec: int | str):
        if isinstance(codec, str):
            codec = CODEC_LDAC if codec.lower() == "ldac" else CODEC_AAC
        codec = CODEC_LDAC if int(codec) == CODEC_LDAC else CODEC_AAC
        self.state.codec = codec
        GLib.idle_add(self.emit, "state-changed")
        if not self._activated:
            return
        self._x55_send(_CMD_SET_CODEC, bytes([codec]), label=f"codec={CODEC_NAMES[codec]}")

    def set_control_action(self, slot: str, action: str | int):
        if isinstance(action, str):
            table = HP_ROLLER_ACTIONS if slot == "roller_hold" else HP_CONTROL_ACTIONS
            if action not in table:
                return
            action_id = table[action]
        else:
            action_id = int(action)
        mapping = {
            "button_press": HP_CTRL_BUTTON_PRESS,
            "button_hold": HP_CTRL_BUTTON_HOLD,
            "roller_hold": HP_CTRL_ROLLER_HOLD,
        }
        if slot not in mapping:
            return
        if slot == "button_press":
            self.state.button_press_action = action_id
        elif slot == "button_hold":
            self.state.button_hold_action = action_id
        else:
            self.state.roller_hold_action = action_id
        GLib.idle_add(self.emit, "state-changed")
        if not self._activated:
            return
        side, control, gesture = mapping[slot]
        self._x55_send(
            _CMD_SET_GESTURES,
            bytes([0x01, side, control, gesture, action_id]),
            label=f"control {slot}={action_id}",
        )

    # ── Channel discovery ─────────────────────────────────────────────────────

    def _discover_channels(self) -> list[int]:
        try:
            import bluetooth as pybluez  # type: ignore

            services = pybluez.find_service(address=self.address)
            channels = [s["port"] for s in services if isinstance(s.get("port"), int)]
            if channels:
                _log(f"[protocol] PyBluez SDP channels: {channels}")
                return _prioritise(channels)
        except ImportError:
            _log("[protocol] PyBluez not installed; falling back to channel probe")
        except Exception as exc:
            _log(f"[protocol] PyBluez SDP failed: {exc}")

        try:
            out = subprocess.run(
                ["sdptool", "browse", self.address],
                capture_output=True,
                text=True,
                timeout=10,
            ).stdout
            channels = []
            for line in out.splitlines():
                line = line.strip()
                if line.startswith("Channel:"):
                    try:
                        channels.append(int(line.split(":")[1].strip()))
                    except ValueError:
                        pass
            if channels:
                _log(f"[protocol] sdptool channels: {channels}")
                return _prioritise(channels)
            _log("[protocol] sdptool returned no channels")
        except FileNotFoundError:
            _log("[protocol] sdptool not found; install bluez-utils or python-pybluez")
        except Exception as exc:
            _log(f"[protocol] sdptool failed: {exc}")

        _log(f"[protocol] probing channels {_PROBE_CHANNELS}")
        return _PROBE_CHANNELS

    def _select_channel(self, channels: list[int]) -> tuple[socket.socket, bytes, int] | None:
        """Pick a channel, preferring one that actually speaks 0x55.

        A leading 0x03 is not proof the channel is ours: unrelated vendor
        services on these devices answer with the same byte as the legacy
        device header. Accepting one leaves the session "connected" but mute --
        activation never completes, so every later SET is silently dropped.
        Hold the first legacy responder as a fallback and use it only when no
        channel answers with 0x55.
        """
        fallback: tuple[socket.socket, bytes, int] | None = None
        for ch in channels:
            result = self._try_channel(ch)
            if result is None:
                continue
            sock, initial = result
            if initial[:1] == bytes([_SOF]):
                if fallback is not None:
                    fallback[0].close()
                return sock, initial, ch
            if fallback is None:
                _log(f"[protocol] ch{ch}: legacy header -- kept as fallback, still probing for 0x55")
                fallback = (sock, initial, ch)
            else:
                sock.close()
        return fallback

    def _try_channel(self, ch: int) -> tuple[socket.socket, bytes] | None:
        for attempt in range(2):
            try:
                sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
                sock.settimeout(5)
                sock.connect((self.address, ch))
                break
            except OSError as exc:
                import errno as _errno

                if exc.errno == _errno.EBUSY and attempt == 0:
                    _log(f"[protocol] ch{ch}: busy — waiting 3s for stale connection to release")
                    sock.close()
                    time.sleep(3)
                    continue
                _log(f"[protocol] ch{ch}: connect failed: {exc}")
                return None
        else:
            return None

        # Probe with GET_PROTOCOL_VERSION — use CRC to match official app (sendDataNeedCrc=true)
        _probe_hdr = struct.pack("<BHHH", _SOF, _CTRL_HOST_CRC, _CMD_PROTO_VERSION, 0) + bytes([0x01])
        probe_x55 = _probe_hdr + struct.pack("<H", _crc16(_probe_hdr))
        probe_leg = bytes([_L_HOST_HDR, _L_BATTERY, 0x00, 0x00])
        try:
            sock.sendall(probe_x55 + probe_leg)
        except OSError:
            sock.close()
            return None

        sock.settimeout(2.0)
        data = b""
        deadline = time.monotonic() + 2.0
        try:
            while time.monotonic() < deadline:
                chunk = sock.recv(256)
                if not chunk:
                    break
                data += chunk
                if len(data) >= 4:
                    break
        except TimeoutError:
            pass

        # A channel that answers is not necessarily ours: the Handsfree channel
        # replies to anything with an AT string (e.g. "AT+BRSF=1019\r"), and
        # accepting it makes every later command time out. Only the two known
        # frame headers are valid.
        if not data or data[0] not in (_SOF, _L_DEV_HDR):
            _log(f"[protocol] ch{ch}: no usable response (skipping)")
            sock.close()
            return None

        proto = (
            "0x55" if data[0] == _SOF else ("0x03-legacy" if data[0] == _L_DEV_HDR else f"0x{data[0]:02x}")
        )
        _log(f"[protocol] ch{ch}: {proto} — {data.hex()}")
        sock.settimeout(6)
        return sock, data

    # ── Receive loop ──────────────────────────────────────────────────────────

    def _recv_loop(self, initial: bytes = b""):
        buf = initial
        if buf:
            buf = self._process_buf(buf)
        while self._rfcomm_connected and self._sock:
            try:
                chunk = self._sock.recv(256)
                if not chunk:
                    break
                if _DEBUG:
                    _log(f"[RX RAW] {chunk.hex()}")
                buf += chunk
                buf = self._process_buf(buf)
            except TimeoutError:
                continue
            except OSError:
                break
        self._handle_disconnect()

    def _process_buf(self, buf: bytes) -> bytes:
        while buf:
            if buf[0] == _SOF:
                buf = self._process_x55(buf)
                if not buf or buf[0] == _SOF:
                    continue
            if buf and buf[0] == _L_DEV_HDR:
                buf = self._process_legacy(buf)
                if not buf or buf[0] == _L_DEV_HDR:
                    continue
            if buf:
                buf = buf[1:]  # skip unknown byte
        return buf

    # ── 0x55 frame handling ───────────────────────────────────────────────────

    def _x55_send(self, cmd_id: int, payload: bytes = b"", *, label: str = ""):
        if not self._rfcomm_connected or not self._sock:
            return
        self._fsn = (self._fsn + 1) & 0xFF
        header = struct.pack("<BHHH", _SOF, _CTRL_HOST_CRC, cmd_id, len(payload)) + bytes([self._fsn])
        frame = header + payload + struct.pack("<H", _crc16(header + payload))
        desc = f" ({label})" if label else f" {payload.hex()}" if payload else ""
        _log(f"[TX] cmd=0x{cmd_id:04X}{desc}")
        if _DEBUG:
            _log(f"[TX RAW] {frame.hex()}")
        try:
            self._sock.sendall(frame)
        except OSError as exc:
            _log(f"[TX ERR] {exc}")
            self._handle_disconnect()

    def _process_x55(self, buf: bytes) -> bytes:
        while buf and buf[0] == _SOF:
            if len(buf) < 8:
                break
            _, ctrl, cmd_raw, length = struct.unpack_from("<BHHH", buf)
            # ctrl bit 5 = CRC flag: device appends 2 CRC bytes after payload
            crc_size = 2 if (ctrl & 0x20) else 0
            total = 8 + length + crc_size
            if len(buf) < total:
                break
            if crc_size:
                rx_crc = struct.unpack_from("<H", buf, 8 + length)[0]
                ok_crc = _crc16(buf[: 8 + length])
                if rx_crc != ok_crc:
                    _log(f"[RX CRC ERR] got 0x{rx_crc:04X} expected 0x{ok_crc:04X}")
            payload = buf[8 : 8 + length]
            cmd_id = cmd_raw | 0x8000  # normalize response→request ID
            self._dispatch_x55(cmd_id, payload)
            buf = buf[total:]
        return buf

    def _dispatch_x55(self, cmd_id: int, payload: bytes):
        changed = False
        if cmd_id == _CMD_PROTO_VERSION:
            ver = payload.decode(errors="replace").strip()
            _log(f"[RX INFO] proto version={ver!r}")
            self._x55_send(_CMD_SET_ACTIVATED)
            GLib.timeout_add(3000, self._activation_fallback)
        elif cmd_id == _CMD_SET_ACTIVATED:
            _log(f"[RX INFO] activation ACK payload={payload.hex()}")
            if not self._activated:
                self._start_wear_poll()
            self._activated = True
            from . import profiles

            profiles.set_last_device(self.address)
            # Always resend on real ACK — fallback may have sent queries before
            # the device finished activating and silently dropped them.
            self._x55_send(_CMD_BATTERY)
            self._x55_send(_CMD_NOISE_RED, bytes([0x03]))
            self._x55_send(_CMD_EARPHONE)
            self._x55_send(_CMD_HOST_VERSION)
            self._x55_send(_CMD_REMOTE_CONF)
            self._x55_send(_CMD_MODEL_ID)
            self._x55_send(_CMD_EQ_MODE)
            self._x55_send(_CMD_INEAR)
            if self.is_headphone:
                self._query_headphone_features()
            self._restore_profile()
        elif cmd_id in (_CMD_BATTERY, _EVT_BATTERY):
            changed = self._parse_battery(payload)
        elif cmd_id in (_CMD_NOISE_RED, _EVT_NOISE_RED):
            changed = self._parse_anc(payload)
        elif cmd_id == _CMD_EARPHONE:
            changed = self._parse_earphone_status(payload)
        elif cmd_id == _EVT_STATUS:
            # The pushed event only carries accurate data for the bud that
            # changed; the other entries are stale placeholders. Use it purely
            # as a trigger and re-query for a fresh full snapshot.
            if _DEBUG:
                _log(f"[protocol] EVT_STATUS {payload.hex()} → re-query GET_EARPHONE")
            self._x55_send(_CMD_EARPHONE)
        elif cmd_id == _CMD_HOST_VERSION:
            ver = payload.decode(errors="replace").strip("\x00").strip()
            if ver and ver != self.state.firmware_version:
                self.state.firmware_version = ver
                _log(f"[protocol] firmware={ver!r}")
                changed = True
        elif cmd_id == _CMD_REMOTE_CONF:
            # Payload is newline-separated "device_id,field_id,value" entries.
            # field 4 = serial number (e.g. SH10212543006451)
            raw = payload.decode(errors="replace").strip("\x00")
            sn = None
            for line in raw.splitlines():
                parts = line.split(",", 2)
                if len(parts) == 3 and parts[1] == "4" and parts[2].strip():
                    sn = parts[2].strip()
                    break
            if sn and sn != self.state.serial_number:
                self.state.serial_number = sn
                _log(f"[protocol] serial={sn!r}")
                changed = True
                base = _resolve_model_base(sn)
                if base:
                    self._apply_model_base(base)
                    changed = True
                if self._apply_serial_colorway():
                    changed = True
        elif cmd_id == _CMD_COLOR_ID:
            self.state.color_id_queried = True
            color = parse_color_id(payload)
            if color:
                if color != self.state.detected_colorway:
                    self.state.detected_colorway = color
                    _log(f"[protocol] colorway={color} (C00C)")
                    changed = True
            elif self._apply_serial_colorway():
                changed = True
        elif cmd_id == _CMD_MODEL_ID:
            base = parse_model_id(payload)
            if base:
                self._apply_model_base(base)
                changed = True
        elif cmd_id == _CMD_EQ_MODE:
            if payload:
                name = EQ_PRESET_NAMES.get(payload[0])
                if self.state.advanced_eq_enabled:
                    name = "Advanced"
                if name and name != self.state.eq_preset:
                    self.state.eq_preset = name
                    _log(f"[protocol] EQ -> {name} (wire val {payload[0]})")
                    changed = True
        elif cmd_id == _CMD_INEAR:
            parsed = self._parse_inear(payload)
            changed = parsed or changed
        elif cmd_id == _CMD_GESTURES:
            changed = self._parse_gestures(payload) or changed
        elif cmd_id == _CMD_BASS:
            if len(payload) >= 2:
                enabled = bool(payload[0])
                wire = payload[1]
                level = max(1, min(5, (wire // 2) if wire >= 2 else 1))
                if enabled != self.state.bass_enabled or level != self.state.bass_level:
                    self.state.bass_enabled = enabled
                    self.state.bass_level = level
                    changed = True
        elif cmd_id == _CMD_SPATIAL:
            if len(payload) >= 2:
                if payload[0] == 0:
                    mode = SPATIAL_OFF
                elif payload[1]:
                    mode = SPATIAL_HEAD
                else:
                    mode = SPATIAL_FIXED
                if mode != self.state.spatial_mode:
                    self.state.spatial_mode = mode
                    changed = True
        elif cmd_id == _CMD_LATENCY:
            if payload:
                enabled = payload[0] == 1
                if enabled != self.state.low_latency:
                    self.state.low_latency = enabled
                    changed = True
        elif cmd_id == _CMD_DUAL:
            if payload:
                enabled = bool(payload[0])
                if enabled != self.state.multipoint:
                    self.state.multipoint = enabled
                    changed = True
        elif cmd_id == _CMD_CODEC:
            if payload:
                codec = CODEC_LDAC if payload[0] == CODEC_LDAC else CODEC_AAC
                if codec != self.state.codec:
                    self.state.codec = codec
                    changed = True
        elif cmd_id == _CMD_ADV_EQ_STATUS:
            if payload:
                enabled = bool(payload[0])
                if enabled != self.state.advanced_eq_enabled:
                    self.state.advanced_eq_enabled = enabled
                    if enabled:
                        self.state.eq_preset = "Advanced"
                    changed = True
        elif cmd_id == _CMD_ADV_EQ:
            decoded = decode_advanced_eq(payload)
            if decoded and decoded != self.state.advanced_eq:
                self.state.advanced_eq = decoded
                changed = True
        elif cmd_id == _CMD_SET_NOISE_RED:
            _log(f"[RX INFO] ANC set ACK: {payload.hex()}")
        elif cmd_id == _CMD_SET_EQ:
            _log(f"[RX INFO] EQ set ACK: {payload.hex()}")
        elif cmd_id == _CMD_LISTENING_MODE:
            if payload:
                name = LISTENING_MODE_NAMES.get(payload[0])
                if name and name != self.state.eq_preset:
                    self.state.eq_preset = name
                    _log(f"[protocol] listening mode -> {name} (wire val {payload[0]})")
                    changed = True
        elif cmd_id == _CMD_SET_LISTENING_MODE:
            _log(f"[RX INFO] listening mode set ACK: {payload.hex()}")
        elif cmd_id == _CMD_CUSTOM_EQ:
            if len(payload) >= 36:
                mid, treble, bass = (_eq_float_decode(payload[o : o + 4]) for o in _CUSTOM_EQ_GAIN_OFFSETS)
                vals = (round(bass), round(mid), round(treble))
                if vals != self.state.custom_eq:
                    self.state.custom_eq = vals
                    _log(f"[protocol] custom EQ: bass={vals[0]:+d} mid={vals[1]:+d} treble={vals[2]:+d}")
                    changed = True
        elif cmd_id == _CMD_SET_CUSTOM_EQ:
            _log(f"[RX INFO] custom EQ set ACK: {payload.hex()}")
        else:
            _log(f"[RX    ] cmd=0x{cmd_id:04X} payload={payload.hex()}")
        if changed:
            GLib.idle_add(self.emit, "state-changed")

    def _parse_battery(self, payload: bytes) -> bool:
        # payload: [count:1][type:1][val:1]... (DataExtKt.toPairs with leading count byte)
        # val byte: bit7=charging, bits[6:0]=percent
        if len(payload) < 3:
            return False
        count = payload[0]
        changed = False
        for i in range(1, 1 + count * 2, 2):
            if i + 1 >= len(payload):
                break
            btype = payload[i]
            bval = payload[i + 1]
            pct = bval & 0x7F
            charging = bool(bval & 0x80)
            if btype == _BAT_STEREO:
                # Single-unit device (headphones). Mirror onto both sides so
                # wear/MPRIS helpers that still look at left/right keep working.
                if (
                    pct != self.state.headphone_battery
                    or charging != self.state.headphone_charging
                    or pct != self.state.left_battery
                ):
                    self.state.headphone_battery = pct
                    self.state.headphone_charging = charging
                    self.state.left_battery = pct
                    self.state.right_battery = pct
                    self.state.left_charging = charging
                    self.state.right_charging = charging
                    self._check_low_battery("stereo", pct, "Headphone")
                    changed = True
                continue
            left_changed = pct != self.state.left_battery or charging != self.state.left_charging
            right_changed = pct != self.state.right_battery or charging != self.state.right_charging
            case_changed = pct != self.state.case_battery or charging != self.state.case_charging
            if btype == _BAT_LEFT and left_changed:
                self.state.left_battery = pct
                self.state.left_charging = charging
                self._check_low_battery("left", pct, "Left earbud")
                changed = True
            elif btype == _BAT_RIGHT and right_changed:
                self.state.right_battery = pct
                self.state.right_charging = charging
                self._check_low_battery("right", pct, "Right earbud")
                changed = True
            elif btype == _BAT_CASE and case_changed:
                self.state.case_battery = pct
                self.state.case_charging = charging
                self._check_low_battery("case", pct, "Case")
                changed = True
        if changed:
            _log(
                f"[protocol] battery L={self.state.left_battery}% "
                f"R={self.state.right_battery}% C={self.state.case_battery}%"
            )
        return changed

    def _parse_anc(self, payload: bytes) -> bool:
        # Payload: [type:1][value:1][pad:1] triplets
        #   type=1: NOISE_REDUCTION_MODE  type=2: NOISE_REDUCTION_LEVEL (last active level)
        #   level val 1–4 = ANC strength → ANC is supported
        #   level val 0 or 0xFE = no ANC strength → only Off + Transparency
        if len(payload) < 3:
            return False
        changed = False
        level_val: int | None = None
        for i in range(0, len(payload) - 2, 3):
            t, val = payload[i], payload[i + 1]
            if t == 1:  # NOISE_REDUCTION_MODE
                if val == _ANC_TRANSPARENCY:
                    mode = ANCMode.TRANSPARENCY
                elif val == _ANC_OFF or val == 0:
                    mode = ANCMode.OFF
                elif self.is_headphone:
                    mode = {
                        _ANC_STRONG: ANCMode.HIGH,
                        _ANC_MEDIUM: ANCMode.MID,
                        _ANC_WEAK: ANCMode.LOW,
                        _ANC_ADAPTIVE: ANCMode.ADAPTIVE,
                    }.get(val, ANCMode.HIGH)
                else:
                    mode = ANCMode.NOISE_CANCELLATION
                if mode != self.state.anc_mode:
                    self.state.anc_mode = mode
                    _log(f"[protocol] ANC mode → {ANCMode.LABELS.get(mode, mode)} (wire val {val})")
                    changed = True
            elif t == 2:  # NOISE_REDUCTION_LEVEL
                level_val = val
                if 1 <= val <= 4:
                    self._last_anc_level = val

        # First time we see a level entry, lock in supported modes.
        # val 1–4 = ANC strength present → all three modes are available.
        # val 0 or 0xFE = no ANC strength → device only supports Off + Transparency.
        if self.is_headphone:
            modes = frozenset(
                [
                    ANCMode.OFF,
                    ANCMode.TRANSPARENCY,
                    ANCMode.LOW,
                    ANCMode.MID,
                    ANCMode.HIGH,
                    ANCMode.ADAPTIVE,
                ]
            )
            if self.state.supported_anc_modes != modes:
                self.state.supported_anc_modes = modes
                changed = True
        elif level_val is not None and self.state.supported_anc_modes is None:
            if 1 <= level_val <= 4:
                modes = frozenset([ANCMode.OFF, ANCMode.NOISE_CANCELLATION, ANCMode.TRANSPARENCY])
            else:
                modes = frozenset([ANCMode.OFF, ANCMode.TRANSPARENCY])
            self.state.supported_anc_modes = modes
            labels = [ANCMode.LABELS.get(m, m) for m in sorted(modes)]
            _log(f"[protocol] supported ANC modes detected: {labels}")
            changed = True

        return changed

    def _parse_earphone_status(self, payload: bytes) -> bool:
        # payload: [count:1][type:1][val:1]...  (only GET responses reach here;
        # they are a fresh full snapshot, unlike the EVT push frames)
        # EarphoneStatus.java: bit0=inCase, bit2=inEar, bit7=isConnect
        # type: 2=left, 3=right, 4=case, 5=tws, 6=stereo
        if len(payload) < 3:
            return False
        count = payload[0]
        changed = False
        if _DEBUG:
            _log(f"[protocol] earphone raw={payload.hex()}")
        for i in range(1, 1 + count * 2, 2):
            if i + 1 >= len(payload):
                break
            etype = payload[i]
            val = payload[i + 1]
            if etype == _BAT_STEREO:
                # Single-unit device: one wear state for the whole headphone.
                # Mirror it onto both sides so wear-based pause/resume, which
                # tests left and right, behaves correctly.
                worn = bool(val & 0x04)
                if (
                    worn != self.state.headphone_wearing
                    or worn != self.state.left_wearing
                    or worn != self.state.right_wearing
                ):
                    self.state.headphone_wearing = worn
                    self.state.left_wearing = worn
                    self.state.right_wearing = worn
                    changed = True
                continue
            if etype not in (2, 3):
                continue
            in_ear = bool(val & 0x04)
            if etype == 2 and in_ear != self.state.left_wearing:
                self.state.left_wearing = in_ear
                changed = True
            elif etype == 3 and in_ear != self.state.right_wearing:
                self.state.right_wearing = in_ear
                changed = True
        if changed:
            _log(f"[protocol] wearing L={self.state.left_wearing} R={self.state.right_wearing}")
            self._check_wear_mpris()
        return changed

    def _parse_inear(self, payload: bytes) -> bool:
        # C00E: [count][(feature_id, flag)...]; feature 1 = wear detection
        if not payload:
            return False
        enabled = None
        if len(payload) >= 3 and payload[0] <= 16:
            count = payload[0]
            for i in range(count):
                off = 1 + i * 2
                if off + 1 >= len(payload):
                    break
                if payload[off] == 1:
                    enabled = bool(payload[off + 1])
                    break
        elif len(payload) >= 1:
            enabled = bool(payload[0])
        if enabled is None or enabled == self.state.in_ear_detection:
            return False
        self.state.in_ear_detection = enabled
        return True

    def _parse_gestures(self, payload: bytes) -> bool:
        # C018: [count][(side, control, gesture, action)...]
        if len(payload) < 5:
            return False
        count = payload[0]
        changed = False
        for i in range(count):
            off = 1 + i * 4
            if off + 3 >= len(payload):
                break
            side, control, gesture, action = payload[off : off + 4]
            if (side, control, gesture) == HP_CTRL_BUTTON_PRESS and action != self.state.button_press_action:
                self.state.button_press_action = action
                changed = True
            elif (side, control, gesture) == HP_CTRL_BUTTON_HOLD and action != self.state.button_hold_action:
                self.state.button_hold_action = action
                changed = True
            elif (side, control, gesture) == HP_CTRL_ROLLER_HOLD and action != self.state.roller_hold_action:
                self.state.roller_hold_action = action
                changed = True
        return changed

    # ── Legacy 0x03 frame handling (status-only fallback) ────────────────────

    def _process_legacy(self, buf: bytes) -> bytes:
        while buf and buf[0] == _L_DEV_HDR:
            if len(buf) < 4:
                break
            msg_type = buf[1]
            length = struct.unpack(">H", buf[2:4])[0]
            if len(buf) < 4 + length:
                break
            self._dispatch_legacy(msg_type, buf[4 : 4 + length])
            buf = buf[4 + length :]
        return buf

    def _dispatch_legacy(self, msg_type: int, payload: bytes):
        if msg_type == _L_BATTERY and len(payload) >= 2:
            self.state.left_battery = payload[0] if payload[0] <= 100 else -1
            self.state.right_battery = payload[1] if payload[1] <= 100 else -1
            self.state.case_battery = payload[2] if len(payload) >= 3 and payload[2] <= 100 else -1
            _log(
                f"[protocol] legacy battery L={self.state.left_battery}% "
                f"R={self.state.right_battery}% C={self.state.case_battery}%"
            )
            self._check_low_battery("left", self.state.left_battery, "Left earbud")
            self._check_low_battery("right", self.state.right_battery, "Right earbud")
            self._check_low_battery("case", self.state.case_battery, "Case")
            GLib.idle_add(self.emit, "state-changed")
        elif msg_type == _L_INIT and payload:
            _log(f"[protocol] legacy init: {payload.hex()} — echoing back")
            # Echo init to complete handshake
            frame = bytes([_L_HOST_HDR, _L_INIT]) + struct.pack(">H", len(payload)) + payload
            try:
                if self._sock:
                    self._sock.sendall(frame)
            except OSError:
                pass
        elif msg_type == _L_STATE and payload:
            _log(f"[protocol] legacy state: {payload.hex()}")
        else:
            _log(f"[protocol] legacy type=0x{msg_type:02x} payload={payload.hex()}")

    # ── Utilities ─────────────────────────────────────────────────────────────

    def _restore_profile(self):
        from . import profiles

        p = profiles.load(self.address)
        if not p:
            return
        if "anc" in p:
            anc = p["anc"]
            if self.is_headphone and anc == ANCMode.NOISE_CANCELLATION:
                anc = ANCMode.HIGH
            wire = anc_wire_value(anc)
            self._x55_send(
                _CMD_SET_NOISE_RED, bytes([0x01, wire, 0x00]), label=f"restore ANC={ANCMode.LABELS.get(anc)}"
            )
        if "eq" in p:
            if self.state.model_base is None:
                self._pending_eq_restore = p["eq"]
            else:
                self._send_eq_preset(p["eq"], prefix="restore ")

    def _check_low_battery(self, slot: str, pct: int, label: str):
        if pct < 0:
            return
        if pct > 25:
            self._low_bat_notified.pop(slot, None)
            self._low_bat_seen.add(slot)
            return
        first_reading = slot not in self._low_bat_seen
        self._low_bat_seen.add(slot)
        notified = self._low_bat_notified.setdefault(slot, set())
        for threshold in self._LOW_BAT_THRESHOLDS:
            if pct <= threshold and threshold not in notified:
                notified.add(threshold)
                if not first_reading:
                    from . import profiles

                    if profiles.get_notify_prefs(self.address).get("battery_low", True):
                        threading.Thread(
                            target=subprocess.run,
                            args=(
                                [
                                    "notify-send",
                                    "-u",
                                    "critical",
                                    "-i",
                                    "battery-caution",
                                    "Something X",
                                    f"{label}: {pct}% battery remaining",
                                ],
                            ),
                            kwargs={"capture_output": True},
                            daemon=True,
                        ).start()
                break

    def _check_wear_mpris(self):
        from . import profiles

        if not profiles.get_notify_prefs(self.address).get("wear_mpris", False):
            self._wear_both_removed = False
            self._wear_paused = False
            return

        both_removed = not self.state.left_wearing and not self.state.right_wearing

        if both_removed and not self._wear_both_removed:
            self._wear_both_removed = True
            self._wear_paused = True
            threading.Thread(
                target=subprocess.run,
                args=(["playerctl", "pause"],),
                kwargs={"capture_output": True},
                daemon=True,
            ).start()
        elif not both_removed and self._wear_both_removed:
            self._wear_both_removed = False
            if self._wear_paused:
                self._wear_paused = False
                threading.Thread(
                    target=subprocess.run,
                    args=(["playerctl", "play"],),
                    kwargs={"capture_output": True},
                    daemon=True,
                ).start()

    def resume_wear_poll(self):
        self._start_wear_poll()

    def _start_wear_poll(self):
        if self._wear_poll_id is not None or not self._rfcomm_connected or not _UI_VISIBLE:
            return
        self._wear_poll_id = GLib.timeout_add(_WEAR_POLL_MS, self._poll_earphone_status)

    def stop_wear_poll(self):
        if self._wear_poll_id is not None:
            GLib.source_remove(self._wear_poll_id)
            self._wear_poll_id = None

    def _poll_earphone_status(self):
        # Firmware snapshots are event-driven via EVT_STATUS; this slower poll
        # only runs while the window is visible. Hidden/tray mode relies on
        # device events instead of a 2 s wakeup.
        self._wear_poll_id = None
        if not self._rfcomm_connected or not _UI_VISIBLE:
            return False
        self._x55_send(_CMD_EARPHONE)
        self._wear_poll_id = GLib.timeout_add(_WEAR_POLL_MS, self._poll_earphone_status)
        return False

    def _activation_fallback(self):
        if not self._activated and self._rfcomm_connected:
            _log("[protocol] activation ACK not received within 3s — sending GET queries")
            self._activated = True
            self._start_wear_poll()
            self._x55_send(_CMD_BATTERY)
            self._x55_send(_CMD_NOISE_RED, bytes([0x03]))
            self._x55_send(_CMD_EARPHONE)
            self._x55_send(_CMD_HOST_VERSION)
            self._x55_send(_CMD_REMOTE_CONF)
            self._x55_send(_CMD_MODEL_ID)
            self._x55_send(_CMD_EQ_MODE)
            if self.is_headphone:
                self._query_headphone_features()
        return False

    def _handle_disconnect(self):
        self.stop_wear_poll()
        self._rfcomm_connected = False
        self._sock = None
        self._activated = False
        GLib.idle_add(self.emit, "disconnected")


def _prioritise(channels: list[int]) -> list[int]:
    priority = [c for c in [15, 17, 16] if c in channels]
    rest = [c for c in channels if c not in priority]
    return priority + rest
