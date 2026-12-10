"""仪器注册表和面板状态写入的离线测试。"""
import dataclasses
import xml.etree.ElementTree as ET

import pytest

from multisim_cli import instruments


def _state_node(keys):
    node = ET.Element("CSourceSymbolCollectNode")
    for key in dict.fromkeys(keys):
        element = ET.SubElement(node, "Element", {"Key": "&ASC" + key})
        ET.SubElement(element, "CDataElement", {"Data": "original"})
    return node


def _state_keys(spec):
    return ["NI_EWB_SHOW_WINDOW_STATUS",
            *spec.panel_numeric.values(),
            *(field.key for field in spec.panel_enums.values()),
            *(field.key for field in spec.netlist_enums.values()),
            *(field.key for field in spec.netlist_numeric.values())]


def _node_for(ref):
    return _state_node(_state_keys(instruments.for_refdes(ref)))


def _data(node):
    return {element.get("Key")[4:]: element.find("CDataElement").get("Data")
            for element in node.iter("Element")}


def test_registry_complete_and_immutable():
    assert set(instruments.REGISTRY) == {"XSC", "XFG", "XBP", "XMM"}
    expected = {
        "XSC": ("SCOPE", {"OSCILLOSCOPE", "SCOPE", "OSC"}, ("1", "2", "4", "3", "5", "6"), True,
                ("XSC", "示波器", "Oscilloscope")),
        "XFG": ("FGEN", {"FGEN", "FUNCTION_GENERATOR", "XFG"}, ("1", "2", "3"), False,
                ("XFG", "函数", "Function")),
        "XBP": ("BODE", {"BODE", "BODE_PLOTTER", "XBP"}, ("1", "2", "3", "4"), True,
                ("XBP", "波特", "Bode")),
        "XMM": ("MULMETER", {"MULTIMETER", "MULMETER", "DMM"}, ("1", "2"), True,
                ("XMM", "万用表", "Multimeter")),
    }
    for prefix, (part, keywords, pins, default_show, hints) in expected.items():
        spec = instruments.REGISTRY[prefix]
        assert spec.part == part and spec.keywords == frozenset(keywords)
        assert spec.pins == pins and spec.default_show is default_show
        assert spec.window_hints == hints
        assert instruments.for_refdes(prefix + "1") is spec
        assert instruments.for_part(part.lower()) is spec

    scope = instruments.REGISTRY["XSC"]
    assert scope.pin_names == {"1": "A+", "4": "A-", "2": "B+", "5": "B-", "3": "外触发+", "6": "外触发-"}
    assert scope.panel_numeric["timebase"] == "NI_EWB_TIMEBASE_SCALE_VALUE"
    assert scope.panel_enums["trigger"].choices["auto"] == "3"
    assert scope.default_wire_colors[1] == "blue"
    assert scope.timebase_setting == "timebase" and scope.default_timebase == 1e-3
    assert scope.screen_divisions == 10

    fgen = instruments.REGISTRY["XFG"]
    assert fgen.netlist_enums["WAVE"].choices == {"SINE": "0", "TRIANGLE": "1", "SQUARE": "2"}
    assert fgen.netlist_enums["WAVE"].default == "SINE"
    assert fgen.netlist_numeric["FREQ"].default == "1k"
    assert fgen.netlist_numeric["DUTY"].key == "NI_EWB_DEPUTY_CYCLE_VALUE"
    assert instruments.REGISTRY["XBP"].panel_integer == frozenset({"points"})

    with pytest.raises(dataclasses.FrozenInstanceError):
        scope.part = "CHANGED"
    with pytest.raises(TypeError):
        scope.pin_names["1"] = "CHANGED"
    with pytest.raises(TypeError):
        instruments.REGISTRY["XSC"] = scope


def test_panel_hints_and_title_lookup():
    assert set(instruments.panel_hints()) == {
        "XSC", "示波器", "Oscilloscope", "XFG", "函数", "Function",
        "XBP", "波特", "Bode", "XMM", "万用表", "Multimeter",
    }
    for title, prefix in (
        ("XSC1", "XSC"), ("1 号示波器", "XSC"), ("Oscilloscope XSC1", "XSC"),
        ("XBP1 波特图", "XBP"), ("Bode Plotter", "XBP"),
        ("XFG1 函数信号发生器", "XFG"), ("Function Generator", "XFG"),
        ("XMM1 万用表", "XMM"), ("Multimeter", "XMM"),
    ):
        assert instruments.spec_for_title(title) is instruments.REGISTRY[prefix]
    assert instruments.spec_for_title("电路 - Multisim") is None
    assert instruments.for_refdes("xsc1") is instruments.REGISTRY["XSC"]
    assert instruments.for_refdes("U1") is None
    assert instruments.for_part("RESISTOR_VIRTUAL") is None


def test_scope_screen_time_uses_registry_defaults():
    scope = instruments.REGISTRY["XSC"]
    assert instruments.screen_time(scope, {}) == pytest.approx(0.01)
    assert instruments.screen_time(scope, {"timebase": "500us"}) == pytest.approx(0.005)
    assert instruments.screen_time(instruments.REGISTRY["XFG"], {}) is None


def test_apply_scope_numeric_and_enum_settings():
    node = _node_for("XSC1")
    instruments.apply_instrument(node, "XSC1", {
        "timebase": "500us", "a_scale": "1V", "b_scale": 2,
        "a_coupling": "DC", "trigger": "none",
    }, {})
    data = _data(node)
    assert data["NI_EWB_SHOW_WINDOW_STATUS"] == "1"
    assert data["NI_EWB_TIMEBASE_SCALE_VALUE"] == "0.0005"
    assert data["NI_EWB_A_CHANNEL_SCALE_VALUE"] == "1"
    assert data["NI_EWB_B_CHANNEL_SCALE_VALUE"] == "2"
    assert data["NI_EWB_A_CHANNEL_MODE"] == "2"
    assert data["NI_EWB_TRIGGERBASE_TRIGGER_MODE"] == "0"


def test_apply_scope_writes_default_timebase():
    """未显式设置 timebase 时也写成注册表默认值：builder 计算 20 屏必须和文件里的真实时基一致。"""
    node = _node_for("XSC1")
    instruments.apply_instrument(node, "XSC1", {}, {})
    assert _data(node)["NI_EWB_TIMEBASE_SCALE_VALUE"] == "0.001"


def test_apply_updates_duplicate_keys_consistently():
    """损坏模板里同一状态键出现两次时，写入不能只改前一个而读取后一个。"""
    node = _node_for("XSC1")
    key = "&ASCNI_EWB_TIMEBASE_SCALE_VALUE"
    first = next(el for el in node.iter("Element") if el.get("Key") == key)
    duplicate = ET.fromstring(ET.tostring(first))
    node.append(duplicate)
    instruments.apply_instrument(node, "XSC1", {"timebase": "500us"}, {})
    values = [el.find("CDataElement").get("Data") for el in node.iter("Element") if el.get("Key") == key]
    assert values == ["0.0005", "0.0005"]


def test_apply_rejects_unknown_panel_field():
    with pytest.raises(ValueError, match="不支持的仪器参数"):
        instruments.apply_instrument(_node_for("XSC1"), "XSC1", {"not_a_field": 1}, {})


def test_apply_rejects_bad_panel_enum():
    with pytest.raises(ValueError, match="trigger 只能是"):
        instruments.apply_instrument(_node_for("XSC1"), "XSC1", {"trigger": "sometimes"}, {})


def test_apply_rejects_unknown_netlist_param():
    with pytest.raises(ValueError, match="不支持的网表仪器参数"):
        instruments.apply_instrument(_node_for("XFG1"), "XFG1", {}, {"WAVEE": "SQUARE"})
    with pytest.raises(ValueError, match="不支持的网表仪器参数"):
        instruments.apply_instrument(_node_for("XSC1"), "XSC1", {}, {"TIMEBASE": "1m"})


def test_apply_fgen_defaults_and_custom_wave():
    node = _node_for("XFG1")
    instruments.apply_instrument(node, "XFG1", {}, {})
    data = _data(node)
    assert data["NI_EWB_SHOW_WINDOW_STATUS"] == "0"
    assert data["NI_EWB_WAVE_MODE"] == "0"
    assert data["NI_EWB_FREQUENCY_VALUE"] == "1000"
    assert data["NI_EWB_AMPLITUDE_VALUE"] == "1"
    assert data["NI_EWB_OFFSET_VALUE"] == "0"
    assert data["NI_EWB_DEPUTY_CYCLE_VALUE"] == "50"
    assert data["NI_EWB_RISETIMESETTING"] == "1e-08"

    node = _node_for("XFG1")
    instruments.apply_instrument(node, "XFG1", {"show": True}, {"WAVE": "square", "FREQ": "2k", "DUTY": "25"})
    data = _data(node)
    assert data["NI_EWB_SHOW_WINDOW_STATUS"] == "1"
    assert data["NI_EWB_WAVE_MODE"] == "2"
    assert data["NI_EWB_FREQUENCY_VALUE"] == "2000"
    assert data["NI_EWB_DEPUTY_CYCLE_VALUE"] == "25"


def test_apply_fgen_rejects_bad_wave():
    with pytest.raises(ValueError, match="WAVE 只能是 SINE/TRIANGLE/SQUARE"):
        instruments.apply_instrument(_node_for("XFG1"), "XFG1", {}, {"WAVE": "RAMP"})


def test_apply_bode_points_stays_integer():
    node = _node_for("XBP1")
    instruments.apply_instrument(node, "XBP1", {"points": 100, "mode": "phase", "f_start": "10"}, {})
    data = _data(node)
    assert data["NI_EWB_RESOLUTION_POINTS"] == "100"
    assert data["NI_EWB_BODE_CONTROL_MODE"] == "1"
    assert data["NI_EWB_HORZ_INITIAL_VALUE"] == "10"
