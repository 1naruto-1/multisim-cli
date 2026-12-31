"""MS14 文档的只读视图与少量定点修改。

Schematic 是构造时刻拍下的索引快照：键控索引（items）和分组扫描（by_class）各扫一遍——
前者丢无键、空的和重复键的对象，后者全部保留，二者不能互相推导。往里加新对象不进索引，
builder 生成期自己维护增量，不长期持有本视图。符号分普通与动画两层：普通优先，
动画只在没有普通符号时充当替身。TSTOP 只认 DEFAULT_INST_SETTINGS 之后的第一个。
"""
import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from typing import NamedTuple

from . import instruments, xmlio


class MainDiagram(NamedTuple):
    diagram: ET.Element
    composite: ET.Element
    elements: ET.Element
    circuit_item: ET.Element


class InteractiveTiming(NamedTuple):
    sim_time: float | None
    sweep: float | None


def object_key(item):
    """对象键：严格 CiID or ID；空串不算键（falsy）。"""
    return item.get("CiID") or item.get("ID")


def iter_object_items(root, cls=None):
    """文档顺序的对象 Item：空 Item 是引用不是对象，不收。"""
    for item in root.iter("Item"):
        if len(item) and (cls is None or item.get("Class") == cls):
            yield item


def _strings(comp):
    return [[xmlio.unasc(i.get("Value")) for i in c.findall("strings/Item")] for c in comp.iter("CiaCollString")]


def identity(comp):
    """(名称, 族, 类别)。数据库元件取元件名；虚拟仪器取仪器类型。"""
    colls = _strings(comp)
    c0 = (colls[0] if colls else []) + [""] * 4
    c1 = (colls[1] if len(colls) > 1 else []) + [""] * 6
    if c1[0] == "91":                      # 页内连接器/网络标签
        return None
    if c1[0] == "40":
        return c1[3] or c1[1].upper(), "INSTRUMENT", "instrument"
    if not c0[1]:
        return None
    kind = "ground" if c0[1] == "GROUND" else "component"
    return c0[1], c0[0], kind


def first_diagram(root):
    """第一个 CIITDiagram，不做任何主图判断。"""
    return next(root.iter("CIITDiagram"), None)


def main_diagram(root):
    """主电路图：direct Elements、Components/CODComposite，且 Elements 直接子 Item 里有 CiCircuit。"""
    for diagram in root.iter("CIITDiagram"):
        elements = diagram.find("./Elements")
        composite = diagram.find("./Components/CODComposite")
        if elements is None or composite is None:
            continue
        circuit = next((c for c in elements if c.get("Class") == "CiCircuit"), None)
        if circuit is not None:
            return MainDiagram(diagram, composite, elements, circuit)
    raise ValueError("文件里没有主电路图")


_TSTOP = re.compile(r"TSTOP:double\{([^}]*)\}")


def read_tstop(sim_state):
    """DEFAULT_INST_SETTINGS 之后的第一个 TSTOP（交互式仿真结束时间）；缺失返回 None。"""
    _, _, tail = (sim_state or "").partition("DEFAULT_INST_SETTINGS")
    m = _TSTOP.search(tail)
    return float(m.group(1)) if m else None


def replace_tstop(sim_state, seconds):
    """改写 marker 后第一个 TSTOP。缺 marker 或 marker 后没有 TSTOP 都是硬错误：
    写没写上调用方必须确定，静默 no-op 会把仿真实效时间留成 1e+030 还不报。"""
    head, sep, tail = (sim_state or "").partition("DEFAULT_INST_SETTINGS")
    if not sep:
        raise ValueError("文件里没有交互式仿真设置（生成时没写 sim_time）")
    tail, count = _TSTOP.subn(f"TSTOP:double{{{seconds:g}}}", tail, count=1)
    if not count:
        raise ValueError("交互式仿真设置里没有 TSTOP 字段，无法写入结束时间")
    return head + sep + tail


def interactive_timing(root):
    """交互式仿真结束时间和第一台带 timebase 的仪器的一屏时长；各自缺失时为 None。"""
    diagram = first_diagram(root)
    if diagram is None:
        raise ValueError("文件里没有电路图")
    sweep = None
    timed = [spec for spec in instruments.REGISTRY.values() if spec.timebase_setting is not None]
    for node in root.iter("CSourceSymbolCollectNode"):
        title = (node.get("CompLongName") or "").upper()
        spec = next((s for s in timed if title.startswith(xmlio.asc(s.ref_prefix).upper())), None)
        if spec is None:
            continue
        key = "&ASC" + spec.panel_numeric[spec.timebase_setting]
        raw = None
        for el in node.iter("Element"):
            if el.get("Key") == key:
                raw = el.find("CDataElement").get("Data")
        if raw is not None:
            sweep = instruments.screen_time(spec, {spec.timebase_setting: raw})
        break
    return InteractiveTiming(read_tstop(diagram.get("SimState")), sweep)


def set_sim_time(path, seconds):
    """只改交互式仿真结束时间（capture 对齐示波器扫描时用）。"""
    root = xmlio.load(path)
    diagram = first_diagram(root)
    if diagram is None:
        raise ValueError("文件里没有电路图")
    diagram.set("SimState", replace_tstop(diagram.get("SimState"), seconds))
    xmlio.save(root, path)


class Schematic:
    """.ms14 文档构造时刻的索引快照：元件、端口、网络、符号、导线、仪器状态和 RefDes 记录。"""

    def __init__(self, root):
        self.root = root
        self.items = {}
        for item in root.iter("Item"):
            key = object_key(item)
            if key and len(item):
                self.items[key] = item
        self.by_class = {}
        for item in root.iter("Item"):
            if len(item):
                self.by_class.setdefault(item.get("Class"), []).append(item)
        self.comps = self._of_class("CiComponent")
        self.ports = self._of_class("CiPort")
        self.nodes = self._of_class("CiNode")
        self.node_names, self.subcircuit_nodes = self._index_nodes()
        self.symbols = self._of_class("CIITSymbolComp")
        self.wires = self._of_class("CIITLinkComp")
        self.animation_symbols = self._of_class("CIITAnimationSymbolComp")
        self.symbol_of = {}
        for item in iter_object_items(root):
            cls = item.get("Class")
            if cls not in ("CIITSymbolComp", "CIITAnimationSymbolComp"):
                continue
            owner = item[0].get("CiComponent")
            if not owner:
                continue
            old = self.symbol_of.get(owner)
            # 普通符号优先：动画不能覆盖普通；同类重复后者胜
            if old is not None and old.get("Class") == "CIITSymbolComp" and cls == "CIITAnimationSymbolComp":
                continue
            self.symbol_of[owner] = item
        self.instrument_nodes = list(root.iter("CSourceSymbolCollectNode"))
        self.refdes_infos = list(root.iter("CIRToInfoMapItem"))

    def _index_nodes(self):
        # 导线的 Node 只引用 CiID。子电路可以复用主图的局部网名，不能并成同一张网。
        circuits = self.by_class.get("CiCircuit", ())
        main = circuits[0].get("CiID") if circuits else None
        names, nested = {}, set()
        explicit = None
        labels = self._connector_names()
        for item in self.by_class.get("CiNode", ()):
            key, scope = item.get("CiID"), item[0].get("Circuit")
            if not key:
                continue
            name = xmlio.unasc(item[0].get("LocalName")).lower()
            if key in labels and name != "0":
                name = labels[key]
            if name == "empty_name":
                # 旧版示例把多个未命名节点都保存为 EMPTY_NAME，真实网名在导线上。
                if explicit is None:
                    explicit = self._wire_names()
                name = explicit.get(key, f"node_{key}")
            if main and scope and scope != main:
                nested.add(key)
                name = f"{scope}:{name}"
            names[key] = name
        return names, nested

    def bus_entries(self):
        for item in self.by_class.get("CIITBusEntry", ()):
            pin = item[0].find("./Objects/Item[@Class='CIITPinConnectorComp']")
            line = item[0].find("./ElectricalObject/ModifierInfo/Element/Item")
            if pin is not None and line is not None and line.get("Value"):
                yield pin, xmlio.unasc(line.get("Value")).lower()

    def _bus_names(self):
        # 一根总线可以载有多条信号。只采用唯一的线号→网名映射，不把整条总线短接。
        mapping = defaultdict(set)
        for bus in self.by_class.get("CIITBusCompV8", ()):
            for elem in bus[0].findall("./MapBusLine2NetName/Element"):
                name = elem.find("Item")
                if elem.get("Key") and name is not None and name.get("Value"):
                    mapping[xmlio.unasc(elem.get("Key")).lower()].add(xmlio.unasc(name.get("Value")).lower())
        return {link.get("ID"): next(iter(mapping[line]))
                for pin, line in self.bus_entries() if len(mapping[line]) == 1
                for link in pin.findall("./CIITPinConnectorComp/ConnectList/Item") if link.get("ID")}

    def _connector_names(self):
        # 导入的设计可能沿用旧 CiNode.LocalName。连接器的显式标签更可靠；
        # 同一组导线共享 NodeText，同组内虚拟网名优先于层次端口的别名。
        labels = {}
        for cls, modifier in (("CVirtualConnector", "VIRTUAL"), ("CIITHierConnector", "HIERARCHY")):
            for connector in self.by_class.get(cls, ()):
                for pin in connector[0].iter("CIITPinSymbolComp"):
                    path = f"./ElectricalObject/ModifierInfo/Element[@NetModifier='&ASCNI_EWB_NET_{modifier}']/Item"
                    item = pin.find(path)
                    if item is not None and item.get("Value") and pin.get("PortID"):
                        labels[pin.get("PortID")] = (modifier, xmlio.unasc(item.get("Value")).lower())
        bus_names = self._bus_names()
        if not labels and not bus_names:
            return {}
        by_node = defaultdict(set)
        for node in self.by_class.get("CiNode", ()):
            for port in node[0].findall("Ports/Item"):
                if port.get("CiID") in labels:
                    by_node[node.get("CiID")].add(labels[port.get("CiID")])
        by_text = defaultdict(set)
        for wire in self.by_class.get("CIITLinkComp", ()):
            text, node = wire[0].get("NodeText"), wire[0].get("Node")
            if text and text != "0" and node:
                by_text[text].add(node)
            for end in ("Connect1", "Connect2"):
                if node and wire[0].get(end) in bus_names:
                    by_node[node].add(("BUS", bus_names[wire[0].get(end)]))
        for nodes in by_text.values():
            names = {v for node in nodes for v in by_node.get(node, ())}
            if names:
                for node in nodes:
                    by_node[node].update(names)
        result = {}
        for node, names in by_node.items():
            preferred = {v for kind, v in names if kind == "VIRTUAL"} or {v for _, v in names}
            if len(preferred) == 1:
                result[node] = preferred.pop()
        return result

    def _wire_names(self):
        names = {}
        for item in self.by_class.get("CIITLinkComp", ()):
            wire = item[0]
            label = wire.find("./ElectricalObject/ModifierInfo/Element[@NetModifier='&ASCNI_EWB_NET_NAME']/Item")
            if label is not None and label.get("Value"):
                names[wire.get("Node")] = xmlio.unasc(label.get("Value")).lower()
        return names

    def _of_class(self, cls):
        return {key: item for key, item in self.items.items() if item.get("Class") == cls}

    def component_items(self):
        """文档顺序的元件 Item（不要求有键）。"""
        return self.by_class.get("CiComponent", [])

    def symbol_item_for(self, comp_item):
        """元件的符号 Item：先按 SymCompID（普通或动画都行），落空或类型不对再按 CiID 反查。返回原树引用。"""
        sym_item = self.items.get(comp_item[0].get("SymCompID") or "")
        if sym_item is None or sym_item.get("Class") not in ("CIITSymbolComp", "CIITAnimationSymbolComp"):
            sym_item = self.symbol_of.get(comp_item.get("CiID"))
        return sym_item

    def pin_connector_ports(self):
        """{引脚连接器 ID: 端口 ID}：只普通符号、只规范直接路径；连接器 ID 可空，仪器也算。"""
        return self._connector_ports(self.symbols.values())

    @staticmethod
    def _visible_pins(symbols):
        for sym in symbols:
            yield from sym[0].findall("./Objects/Item[@Class='CIITPinSymbolComp']/CIITPinSymbolComp")

    @classmethod
    def _connector_ports(cls, symbols):
        connector_port = {}
        for pin in cls._visible_pins(symbols):
            conn = pin.find("./Objects/Item[@Class='CIITPinConnectorComp']")
            if conn is not None:
                connector_port[conn.get("ID")] = pin.get("PortID")
        return connector_port

    def wire_paths(self):
        """主图探针可用的 {小写网络名: [折线点列, ...]}，不混入未识别网络和子电路坐标。"""
        out = {}
        for it in self.by_class.get("CIITLinkComp", ()):
            w = it[0]
            net = self.node_names.get(w.get("Node"))
            if net is None or w.get("Node") in self.subcircuit_nodes:
                continue
            pts = [(float(p.get("X")), float(p.get("Y"))) for p in w.find("Points")]
            out.setdefault(net, []).append(pts)
        return out

    def wired_pin_points(self, *, include_instruments):
        """接着导线的元件引脚坐标集合。仪器端子算不算必须显式选择：探针放上去会被 Multisim 丢掉，
        但排查连线时仪器引脚同样是导线端点。结点（CODPinComp 互连）自然排除在外。"""
        instruments = {it.get("CiID") for it in self.by_class.get("CiComponent", ())
                       if (identity(it[0]) or ("", "", ""))[2] == "instrument"}
        component_conns = set()
        for it in self.by_class.get("CIITSymbolComp", ()):
            if not include_instruments and it[0].get("CiComponent") in instruments:
                continue
            for c in it.iter("Item"):
                if c.get("Class") == "CIITPinConnectorComp" and len(c) and c.get("ID"):
                    component_conns.add(c.get("ID"))
        pins = set()
        for it in self.by_class.get("CODPinComp", ()):
            link = it[0].find("ConnectList/Item")
            if link is not None and link.get("Class") == "CIITPinConnectorComp" and link.get("ID") in component_conns:
                pins.add((float(it[0].get("CenterX")), float(it[0].get("CenterY"))))
        return pins
