"""B170 Headphone (1) protocol frames, mappings, CLI formatting, and Waybar JSON."""

import json

from nothing_app.cli import (
    format_battery,
    format_status,
    format_waybar,
    resolve_anc,
    resolve_eq,
)
from nothing_app.protocol import (
    ANCMode,
    CODEC_LDAC,
    EQ_PRESETS,
    HEADPHONE_EQ_PRESETS,
    HP_CTRL_BUTTON_PRESS,
    NothingDevice,
    SPATIAL_HEAD,
    _CMD_ADV_EQ,
    _CMD_ADV_EQ_STATUS,
    _CMD_BASS,
    _CMD_BATTERY,
    _CMD_CODEC,
    _CMD_COLOR_ID,
    _CMD_DUAL,
    _CMD_EARPHONE,
    _CMD_EQ_MODE,
    _CMD_GESTURES,
    _CMD_INEAR,
    _CMD_LATENCY,
    _CMD_MODEL_ID,
    _CMD_SET_ADV_EQ_STATUS,
    _CMD_SET_BASS,
    _CMD_SET_CODEC,
    _CMD_SET_DUAL,
    _CMD_SET_EQ,
    _CMD_SET_GESTURES,
    _CMD_SET_INEAR,
    _CMD_SET_LATENCY,
    _CMD_SET_NOISE_RED,
    _CMD_SET_SPATIAL,
    _CMD_SPATIAL,
    anc_wire_value,
    decode_advanced_eq,
    encode_advanced_eq,
    is_headphone_name,
    parse_color_id,
    parse_model_id,
    colorway_from_serial,
    resolve_colorway,
)
from tests.conftest import build_device_frame


def make_headphone() -> NothingDevice:
    dev = NothingDevice("AA:BB:CC:DD:EE:FF", name="Nothing Headphone (1)")
    dev._activated = True
    return dev


def _capture_sends(dev) -> list[tuple[int, bytes]]:
    sent: list[tuple[int, bytes]] = []
    dev._x55_send = lambda cmd, payload=b"", **kw: sent.append((cmd, bytes(payload)))
    dev._activated = True
    return sent


# ── detection ─────────────────────────────────────────────────────────────────


def test_parse_model_id_b170_le_bytes():
    assert parse_model_id(bytes([0x70, 0xB1])) == "B170"


def test_parse_model_id_ascii():
    assert parse_model_id(b"B170") == "B170"


def test_parse_model_id_unknown():
    assert parse_model_id(bytes([0x84, 0xB1])) is None
    assert parse_model_id(b"") is None


def test_headphone_name_detection():
    assert is_headphone_name("Nothing Headphone (1)")
    assert not is_headphone_name("Nothing Headphone (1) Pro")
    assert not is_headphone_name("Nothing Ear (2)")


def test_name_sets_b170_and_six_anc_modes():
    dev = make_headphone()
    assert dev.state.model_base == "B170"
    assert dev.is_headphone
    assert ANCMode.ADAPTIVE in dev.state.supported_anc_modes
    assert list(dev.eq_preset_map()) == list(HEADPHONE_EQ_PRESETS)


def test_c01c_frame_sets_model(mock_profiles):
    dev = NothingDevice("AA:BB:CC:DD:EE:FF")
    frame = build_device_frame(_CMD_MODEL_ID, bytes([0x70, 0xB1]))
    dev._process_x55(frame)
    assert dev.state.model_base == "B170"


# ── battery / wear ────────────────────────────────────────────────────────────


def test_stereo_battery_charging_and_single_unit():
    dev = make_headphone()
    payload = bytes([0x01, 0x06, 0x80 | 76])
    assert dev._parse_battery(payload) is True
    assert dev.state.headphone_battery == 76
    assert dev.state.headphone_charging is True
    assert dev.state.left_battery == 76
    assert format_battery(dev.state, "Nothing Headphone (1)").startswith("Headphone: 76%")
    assert "charging" in format_battery(dev.state)


def test_stereo_wear_status():
    dev = make_headphone()
    payload = bytes([0x01, 0x06, 0x04])
    assert dev._parse_earphone_status(payload) is True
    assert dev.state.headphone_wearing is True
    assert "worn" in format_battery(
        type(dev.state)(
            headphone_battery=50,
            headphone_wearing=True,
            model_base="B170",
            device_name="Nothing Headphone (1)",
        )
    )


def test_cli_earbuds_still_print_left_right():
    from nothing_app.protocol import DeviceState

    state = DeviceState(left_battery=80, right_battery=70, case_battery=90)
    text = format_battery(state)
    assert "Left: 80%" in text
    assert "Right: 70%" in text
    assert "Headphone:" not in text


# ── ANC / EQ mappings ─────────────────────────────────────────────────────────


def test_eq_preset_wire_values_are_not_swapped():
    assert EQ_PRESETS["Balanced"] == 0
    assert EQ_PRESETS["Voice"] == 1
    assert EQ_PRESETS["More Treble"] == 2
    assert EQ_PRESETS["More Bass"] == 3
    assert HEADPHONE_EQ_PRESETS["Custom"] == 5


def test_anc_wire_values_for_headphone_levels():
    assert anc_wire_value(ANCMode.HIGH) == 1
    assert anc_wire_value(ANCMode.MID) == 2
    assert anc_wire_value(ANCMode.LOW) == 3
    assert anc_wire_value(ANCMode.ADAPTIVE) == 4
    assert anc_wire_value(ANCMode.OFF) == 5
    assert anc_wire_value(ANCMode.TRANSPARENCY) == 7


def test_parse_anc_headphone_adaptive(mock_profiles):
    dev = make_headphone()
    payload = bytes([0x01, 4, 0x00, 0x02, 4, 0x00])
    dev._parse_anc(payload)
    assert dev.state.anc_mode == ANCMode.ADAPTIVE
    assert ANCMode.LOW in dev.state.supported_anc_modes


def test_parse_anc_earbuds_still_collapse_to_anc():
    dev = NothingDevice("AA:BB:CC:DD:EE:FF")
    payload = bytes([0x01, 1, 0x00, 0x02, 2, 0x00])
    dev._parse_anc(payload)
    assert dev.state.anc_mode == ANCMode.NOISE_CANCELLATION


def test_set_anc_high_sends_wire_1(mock_profiles):
    dev = make_headphone()
    sent = _capture_sends(dev)
    dev._anc_pending_mode = ANCMode.HIGH
    dev._do_set_anc()
    assert sent == [(_CMD_SET_NOISE_RED, bytes([0x01, 0x01, 0x00]))]


def test_set_eq_voice_and_bass_on_headphone(mock_profiles):
    dev = make_headphone()
    sent = _capture_sends(dev)
    dev.set_eq_preset("Voice")
    assert (_CMD_SET_ADV_EQ_STATUS, bytes([0x00, 0x00])) in sent
    assert (_CMD_SET_EQ, bytes([1, 0x00])) in sent
    sent.clear()
    dev.set_eq_preset("More Bass")
    assert (_CMD_SET_EQ, bytes([3, 0x00])) in sent


def test_eq_mode_reply_maps_voice(mock_profiles):
    dev = make_headphone()
    dev._process_x55(build_device_frame(_CMD_EQ_MODE, bytes([1])))
    assert dev.state.eq_preset == "Voice"


def test_cli_anc_aliases():
    assert resolve_anc("high", headphone=True) == ANCMode.HIGH
    assert resolve_anc("on", headphone=True) == ANCMode.HIGH
    assert resolve_anc("on", headphone=False) == ANCMode.NOISE_CANCELLATION
    assert resolve_eq("bass") == "More Bass"
    assert resolve_eq("voice") == "Voice"


# ── extra features ────────────────────────────────────────────────────────────


def test_spatial_payloads(mock_profiles):
    dev = make_headphone()
    sent = _capture_sends(dev)
    dev.set_spatial_mode("off")
    dev.set_spatial_mode("fixed")
    dev.set_spatial_mode("head")
    assert sent == [
        (_CMD_SET_SPATIAL, bytes([0x00, 0x00])),
        (_CMD_SET_SPATIAL, bytes([0x01, 0x00])),
        (_CMD_SET_SPATIAL, bytes([0x01, 0x01])),
    ]


def test_parse_spatial_head_tracking():
    dev = make_headphone()
    dev._dispatch_x55(_CMD_SPATIAL, bytes([0x01, 0x01]))
    assert dev.state.spatial_mode == SPATIAL_HEAD


def test_bass_boost_wire_level(mock_profiles):
    dev = make_headphone()
    sent = _capture_sends(dev)
    dev.set_bass_boost(True, 5)
    assert sent == [(_CMD_SET_BASS, bytes([0x01, 10]))]
    sent.clear()
    dev.set_bass_boost(False, 5)
    assert sent == [(_CMD_SET_BASS, bytes([0x00, 10]))]


def test_parse_bass_reply():
    dev = make_headphone()
    dev._dispatch_x55(_CMD_BASS, bytes([0x01, 0x06]))
    assert dev.state.bass_enabled is True
    assert dev.state.bass_level == 3


def test_latency_multipoint_wear_codec(mock_profiles):
    dev = make_headphone()
    sent = _capture_sends(dev)
    dev.set_low_latency(True)
    dev.set_low_latency(False)
    dev.set_multipoint(True)
    dev.set_in_ear_detection(False)
    dev.set_codec("ldac")
    assert (_CMD_SET_LATENCY, bytes([0x01])) in sent
    assert (_CMD_SET_LATENCY, bytes([0x02])) in sent
    assert (_CMD_SET_DUAL, bytes([0x01])) in sent
    assert (_CMD_SET_INEAR, bytes([0x01, 0x01, 0x00])) in sent
    assert (_CMD_SET_CODEC, bytes([CODEC_LDAC])) in sent


def test_parse_latency_codec_dual_inear():
    dev = make_headphone()
    dev._dispatch_x55(_CMD_LATENCY, bytes([0x01]))
    dev._dispatch_x55(_CMD_CODEC, bytes([0x02]))
    dev._dispatch_x55(_CMD_DUAL, bytes([0x01]))
    dev._dispatch_x55(_CMD_INEAR, bytes([0x01, 0x01, 0x01]))
    assert dev.state.low_latency is True
    assert dev.state.codec == CODEC_LDAC
    assert dev.state.multipoint is True
    assert dev.state.in_ear_detection is True


def test_gesture_remap_and_parse(mock_profiles):
    dev = make_headphone()
    sent = _capture_sends(dev)
    dev.set_control_action("button_press", "Spatial audio")
    side, control, gesture = HP_CTRL_BUTTON_PRESS
    assert sent == [(_CMD_SET_GESTURES, bytes([0x01, side, control, gesture, 0x1B]))]
    payload = bytes([0x01, 0x06, 0x0A, 0x01, 0x22])
    dev._dispatch_x55(_CMD_GESTURES, payload)
    assert dev.state.button_press_action == 0x22


def test_advanced_eq_round_trip():
    gains = [1, -2, 3, 0, 4, -5, 6, -1]
    encoded = encode_advanced_eq(gains)
    assert encoded[0] == 0
    assert encoded[1] == 8
    assert decode_advanced_eq(encoded) == tuple(gains)


def test_advanced_eq_status_and_curve():
    dev = make_headphone()
    dev._dispatch_x55(_CMD_ADV_EQ_STATUS, bytes([0x01]))
    assert dev.state.advanced_eq_enabled is True
    assert dev.state.eq_preset == "Advanced"
    payload = encode_advanced_eq([2, 0, 0, 0, 0, 0, 0, -2])
    dev._dispatch_x55(_CMD_ADV_EQ, payload)
    assert dev.state.advanced_eq[0] == 2
    assert dev.state.advanced_eq[7] == -2


def test_battery_frame_for_headphone(mock_profiles):
    dev = make_headphone()
    frame = build_device_frame(_CMD_BATTERY, bytes([0x01, 0x06, 55]))
    dev._process_x55(frame)
    assert dev.state.headphone_battery == 55


def test_wear_frame_for_headphone(mock_profiles):
    dev = make_headphone()
    frame = build_device_frame(_CMD_EARPHONE, bytes([0x01, 0x06, 0x04]))
    dev._process_x55(frame)
    assert dev.state.headphone_wearing is True


# ── Waybar ────────────────────────────────────────────────────────────────────


def test_waybar_json_contains_battery_and_anc():
    dev = make_headphone()
    dev.state.headphone_battery = 81
    dev.state.anc_mode = ANCMode.HIGH
    payload = json.loads(format_waybar(dev.state, "Nothing Headphone (1)"))
    assert payload["text"].startswith("81%")
    assert "Headphone: 81%" in payload["tooltip"]
    assert "ANC: High" in payload["tooltip"]
    assert "anc-high" in payload["class"]
    assert payload["percentage"] == 81


def test_waybar_disconnected():
    from nothing_app.protocol import DeviceState

    payload = json.loads(format_waybar(DeviceState(), connected=False))
    assert payload["class"] == "disconnected"


def test_status_includes_headphone_extras():
    dev = make_headphone()
    dev.state.headphone_battery = 40
    text = format_status(dev.state, "Nothing Headphone (1)")
    assert "Headphone: 40%" in text
    assert "Spatial:" in text
    assert "Codec:" in text


def test_parse_color_id_black_and_white():
    assert parse_color_id(bytes([0x01])) == "black"
    assert parse_color_id(bytes([0x09])) == "white"
    assert parse_color_id(bytes([0x00, 0x01])) == "black"
    assert parse_color_id(bytes([0x02])) is None
    assert parse_color_id(b"") is None


def test_serial_sku_colorway_fallback():
    assert colorway_from_serial("M3460325380001C9") == "black"
    assert colorway_from_serial("M3460625380001C9") == "white"
    assert colorway_from_serial("SH10212543006451") is None
    assert colorway_from_serial("M3") is None


def test_resolve_colorway_prefers_override_then_c00c_then_serial():
    assert resolve_colorway("white", "black", "M3460325380001C9") == "white"
    assert resolve_colorway("auto", "black", "M3460625380001C9") == "black"
    assert resolve_colorway("auto", None, "M3460325380001C9") == "black"
    assert resolve_colorway("auto", None, "M3460625380001C9") == "white"
    assert resolve_colorway("auto", None, None) is None


def test_dispatch_c00c_sets_detected_colorway(mock_profiles):
    dev = make_headphone()
    dev._dispatch_x55(_CMD_COLOR_ID, bytes([0x01]))
    assert dev.state.detected_colorway == "black"
    dev._dispatch_x55(_CMD_COLOR_ID, bytes([0x09]))
    assert dev.state.detected_colorway == "white"


def test_unknown_c00c_falls_back_to_serial_sku(mock_profiles):
    from nothing_app.protocol import _CMD_REMOTE_CONF

    dev = make_headphone()
    dev._dispatch_x55(_CMD_REMOTE_CONF, b"1,4,M3460325380001C9\n")
    assert dev.state.serial_number == "M3460325380001C9"
    assert dev.state.detected_colorway == "black"
    dev.state.detected_colorway = None
    dev._dispatch_x55(_CMD_COLOR_ID, bytes([0x00]))
    assert dev.state.detected_colorway == "black"


def test_headphone_init_queries_color_id():
    dev = make_headphone()
    sent = _capture_sends(dev)
    dev._query_headphone_features()
    assert any(cmd == _CMD_COLOR_ID for cmd, _payload in sent)


def test_status_includes_colorway_when_known(mock_profiles):
    dev = make_headphone()
    dev.state.headphone_battery = 40
    dev.state.detected_colorway = "black"
    text = format_status(dev.state, "Nothing Headphone (1)", dev.address)
    assert "Colorway: Black" in text


def test_status_uses_manual_colorway_override(tmp_path, monkeypatch):
    from nothing_app import profiles

    monkeypatch.setattr(profiles, "_DIR", str(tmp_path))
    monkeypatch.setattr(profiles, "_PROFILES_FILE", str(tmp_path / "profiles.json"))
    dev = make_headphone()
    dev.state.headphone_battery = 40
    dev.state.detected_colorway = "black"
    profiles.set_colorway(dev.address, "white")
    text = format_status(dev.state, "Nothing Headphone (1)", dev.address)
    assert "Colorway: White" in text
