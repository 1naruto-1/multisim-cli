"""虚拟仪器注册表：网表关键字、引脚、面板字段和窗口标题。"""
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from . import units


def _imap(data) -> Mapping:
    return MappingProxyType(dict(data))


@dataclass(frozen=True)
class EnumField:
    key: str
    choices: Mapping[str, str]


@dataclass(frozen=True)
class NetlistNumber:
    key: str
    default: object


@dataclass(frozen=True)
class NetlistEnum:
    key: str
    choices: Mapping[str, str]
    default: str


@dataclass(frozen=True)
class InstrumentSpec:
    ref_prefix: str
    part: str
    keywords: frozenset[str]
    pins: tuple[str, ...]
    pin_names: Mapping[str, str]
    default_show: bool
    panel_numeric: Mapping[str, str]
    panel_enums: Mapping[str, EnumField]
    panel_integer: frozenset[str]
    netlist_numeric: Mapping[str, NetlistNumber]
    netlist_enums: Mapping[str, NetlistEnum]
    window_hints: tuple[str, ...]
    default_wire_colors: Mapping[int, str]
    timebase_setting: str | None = None
    default_timebase: float = 0.0
    screen_divisions: float = 0.0


def _enum_fields(data) -> Mapping[str, EnumField]:
    return MappingProxyType({name: EnumField(key, _imap(choices)) for name, (key, choices) in data.items()})


def _netlist_numeric(data) -> Mapping[str, NetlistNumber]:
    return MappingProxyType({name: NetlistNumber(key, default) for name, (key, default) in data.items()})


def _netlist_enums(data) -> Mapping[str, NetlistEnum]:
    return MappingProxyType({name: NetlistEnum(key, _imap(choices), default)
                             for name, (key, choices, default) in data.items()})


_EMPTY_MAP = MappingProxyType({})
_EMPTY_SET = frozenset()

_SPECS = (
    InstrumentSpec(
        ref_prefix="XSC",
        part="SCOPE",
        keywords=frozenset({"OSCILLOSCOPE", "SCOPE", "OSC"}),
        # 端口 1/4 是 A 通道 +/-，2/5 是 B 通道，3/6 是外触发；网表写法 A+ B+ A- T+ B- T-
        pins=("1", "2", "4", "3", "5", "6"),
        pin_names=_imap({"1": "A+", "4": "A-", "2": "B+", "5": "B-", "3": "外触发+", "6": "外触发-"}),
        default_show=True,
        panel_numeric=_imap({
            "timebase": "NI_EWB_TIMEBASE_SCALE_VALUE",          # s/div
            "x_offset": "NI_EWB_TIMEBASE_POSITION_VALUE",       # div
            "a_scale": "NI_EWB_A_CHANNEL_SCALE_VALUE",          # V/div
            "b_scale": "NI_EWB_B_CHANNEL_SCALE_VALUE",
            "a_offset": "NI_EWB_A_CHANNEL_POSITION_VALUE",      # div
            "b_offset": "NI_EWB_B_CHANNEL_POSITION_VALUE",
            "trigger_level": "NI_EWB_TRIGGERBASE_TRIGGERLEVEL", # V
        }),
        panel_enums=_enum_fields({
            "a_coupling": ("NI_EWB_A_CHANNEL_MODE", {"ac": "0", "gnd": "1", "dc": "2"}),
            "b_coupling": ("NI_EWB_B_CHANNEL_MODE", {"ac": "0", "gnd": "1", "dc": "2"}),
            "trigger": ("NI_EWB_TRIGGERBASE_TRIGGER_MODE", {"none": "0", "normal": "1", "single": "2", "auto": "3"}),
            "trigger_edge": ("NI_EWB_TRIGGERBASE_TRIGGER_EDGE", {"rising": "0", "falling": "1"}),
            "trigger_source": ("NI_EWB_TRIGGERBASE_SOURCE_MODE", {"a": "0", "b": "1", "ext": "2"}),
        }),
        panel_integer=_EMPTY_SET,
        netlist_numeric=_EMPTY_MAP,
        netlist_enums=_EMPTY_MAP,
        window_hints=("XSC", "示波器", "Oscilloscope"),
        default_wire_colors=_imap({1: "blue"}),
        timebase_setting="timebase",
        default_timebase=1e-3,
        screen_divisions=10.0,
    ),
    InstrumentSpec(
        ref_prefix="XFG",
        part="FGEN",
        keywords=frozenset({"FGEN", "FUNCTION_GENERATOR", "XFG"}),
        pins=("1", "2", "3"),
        pin_names=_imap({"1": "+", "2": "COM", "3": "-"}),
        default_show=False,
        panel_numeric=_EMPTY_MAP,
        panel_enums=_EMPTY_MAP,
        panel_integer=_EMPTY_SET,
        netlist_numeric=_netlist_numeric({
            "FREQ": ("NI_EWB_FREQUENCY_VALUE", "1k"),
            "AMPLITUDE": ("NI_EWB_AMPLITUDE_VALUE", "1"),
            "OFFSET": ("NI_EWB_OFFSET_VALUE", "0"),
            # Multisim 原始键名里就是 DEPUTY
            "DUTY": ("NI_EWB_DEPUTY_CYCLE_VALUE", "50"),
            "RISE": ("NI_EWB_RISETIMESETTING", "10n"),
        }),
        netlist_enums=_netlist_enums({
            # 面板按钮顺序
            "WAVE": ("NI_EWB_WAVE_MODE", {"SINE": "0", "TRIANGLE": "1", "SQUARE": "2"}, "SINE"),
        }),
        window_hints=("XFG", "函数", "Function"),
        default_wire_colors=_EMPTY_MAP,
    ),
    InstrumentSpec(
        ref_prefix="XBP",
        part="BODE",
        keywords=frozenset({"BODE", "BODE_PLOTTER", "XBP"}),
        pins=("1", "2", "3", "4"),
        pin_names=_imap({"1": "IN+", "2": "IN-", "3": "OUT+", "4": "OUT-"}),
        default_show=True,
        panel_numeric=_imap({
            "f_start": "NI_EWB_HORZ_INITIAL_VALUE", "f_stop": "NI_EWB_HORZ_FINAL_VALUE",
            "db_min": "NI_EWB_VERT_INITIAL_LOG_VALUE", "db_max": "NI_EWB_VERT_FINAL_LOG_VALUE",
            "lin_min": "NI_EWB_VERT_INITIAL_LIN_VALUE", "lin_max": "NI_EWB_VERT_FINAL_LIN_VALUE",
            "phase_min": "NI_EWB_VERT_INITIAL_PHASE_VALUE", "phase_max": "NI_EWB_VERT_FINAL_PHASE_VALUE",
            "points": "NI_EWB_RESOLUTION_POINTS",
        }),
        panel_enums=_enum_fields({
            "mode": ("NI_EWB_BODE_CONTROL_MODE", {"magnitude": "0", "phase": "1"}),
            "vertical": ("NI_EWB_VERTICAL_MODE", {"log": "0", "lin": "1"}),
            "horizontal": ("NI_EWB_HORIZONTAL_MODE", {"log": "0", "lin": "1"}),
        }),
        panel_integer=frozenset({"points"}),
        netlist_numeric=_EMPTY_MAP,
        netlist_enums=_EMPTY_MAP,
        window_hints=("XBP", "波特", "Bode"),
        default_wire_colors=_EMPTY_MAP,
    ),
    InstrumentSpec(
        ref_prefix="XMM",
        part="MULMETER",
        keywords=frozenset({"MULTIMETER", "MULMETER", "DMM"}),
        pins=("1", "2"),
        pin_names=_imap({"1": "+", "2": "-"}),
        default_show=True,
        panel_numeric=_EMPTY_MAP,
        panel_enums=_EMPTY_MAP,
        panel_integer=_EMPTY_SET,
        netlist_numeric=_EMPTY_MAP,
        netlist_enums=_EMPTY_MAP,
        window_hints=("XMM", "万用表", "Multimeter"),
        default_wire_colors=_EMPTY_MAP,
    ),
)

REGISTRY = MappingProxyType({spec.ref_prefix: spec for spec in _SPECS})
_BY_PART = MappingProxyType({spec.part: spec for spec in _SPECS})


def for_refdes(refdes: str) -> InstrumentSpec | None:
    key = str(refdes).upper()
    return next((spec for prefix, spec in REGISTRY.items() if key.startswith(prefix)), None)


def for_part(part: str) -> InstrumentSpec | None:
    return _BY_PART.get(str(part).upper())


def panel_hints() -> tuple[str, ...]:
    return tuple(hint for spec in REGISTRY.values() for hint in spec.window_hints)


def spec_for_title(title: str) -> InstrumentSpec | None:
    text = str(title).lower()
    return next((spec for spec in REGISTRY.values()
                 if any(hint.lower() in text for hint in spec.window_hints)), None)


def screen_time(spec: InstrumentSpec, settings: Mapping) -> float | None:
    if spec.timebase_setting is None:
        return None
    return spec.screen_divisions * units.parse_value((settings or {}).get(spec.timebase_setting, spec.default_timebase))


def _set_key(node, key, value):
    found = False
    for el in node.iter("Element"):
        if el.get("Key") == "&ASC" + key:
            el.find("CDataElement").set("Data", value)
            found = True
    if not found:
        raise KeyError(f"仪器状态里没有 {key}")


def apply_instrument(node, ref: str, settings: dict, params: dict):
    spec = for_refdes(ref)
    if spec is None:
        raise ValueError(f"{ref}: 不是已知的虚拟仪器")
    _set_key(node, "NI_EWB_SHOW_WINDOW_STATUS", "1" if settings.get("show", spec.default_show) else "0")
    for name, value in settings.items():
        if name == "show":
            continue
        if name in spec.panel_numeric:
            text = str(int(value)) if name in spec.panel_integer else f"{units.parse_value(value):g}"
            _set_key(node, spec.panel_numeric[name], text)
        elif name in spec.panel_enums:
            field = spec.panel_enums[name]
            choice = str(value).lower()
            if choice not in field.choices:
                raise ValueError(f"{ref}: {name} 只能是 {'/'.join(field.choices)}")
            _set_key(node, field.key, field.choices[choice])
        else:
            raise ValueError(f"{ref}: 不支持的仪器参数 {name}")
    if spec.timebase_setting is not None and spec.timebase_setting not in settings:
        _set_key(node, spec.panel_numeric[spec.timebase_setting], f"{spec.default_timebase:g}")
    allowed_params = set(spec.netlist_enums) | set(spec.netlist_numeric)
    unknown_params = sorted(set(params) - allowed_params)
    if unknown_params:
        raise ValueError(f"{ref}: 不支持的网表仪器参数 {unknown_params}；可用 {sorted(allowed_params) or '无'}")
    for name, field in spec.netlist_enums.items():
        value = str(params.get(name, field.default)).upper()
        if value not in field.choices:
            raise ValueError(f"{ref}: {name} 只能是 {'/'.join(field.choices)}")
        _set_key(node, field.key, field.choices[value])
    for name, field in spec.netlist_numeric.items():
        _set_key(node, field.key, f"{units.parse_value(params.get(name, field.default)):g}")
