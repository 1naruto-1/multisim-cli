"""schematic 文档视图的语义测试：键控索引、分组扫描、符号优先级、主图、TSTOP、引脚与导线。

夹具按真实 .ms14 的结构拼：对象 Item 都有一个同 Class 名的子元素；引用 Item 是空的。
"""
import xml.etree.ElementTree as ET

import pytest

from multisim_cli import check, xmlio
from multisim_cli.schematic import (InteractiveTiming, MainDiagram, Schematic, first_diagram, identity,
                                    interactive_timing, iter_object_items, main_diagram, object_key,
                                    read_tstop, replace_tstop, set_sim_time)


def item(cls, child_tag=None, child_attrs=None, **attrs):
    """对象 Item：<Item Class=cls attrs><child_tag child_attrs/></Item>；child_tag=None 时是空（引用）Item。"""
    it = ET.Element("Item", {"Class": cls, **attrs})
    if child_tag is not None:
        ET.SubElement(it, child_tag, child_attrs or {})
    return it


def comp(ciid, name, sym_id=None, colls=()):
    it = item("CiComponent", "CiComponent", {"LocalName": name}, CiID=ciid)
    if sym_id:
        it[0].set("SymCompID", sym_id)
    for values in colls:
        coll = ET.SubElement(it[0], "CiaCollString")
        strings = ET.SubElement(coll, "strings")
        for v in values:
            ET.SubElement(strings, "Item", {"Value": v})
    return it


def symbol(id_, comp_ciid=None, cls="CIITSymbolComp", pins=()):
    """符号 Item；pins 是 (连接器ID, 端口ID) 列表，连接器 ID 为 None 时 Item 不带 ID 属性。"""
    child_attrs = {"CiComponent": comp_ciid} if comp_ciid else {}
    it = item(cls, cls, child_attrs, ID=id_)
    objects = ET.SubElement(it[0], "Objects")
    for conn_id, port_id in pins:
        pin = ET.SubElement(objects, "Item", {"Class": "CIITPinSymbolComp", "ID": f"pin{port_id}"})
        pin_child = ET.SubElement(pin, "CIITPinSymbolComp", {"PortID": port_id})
        pin_objects = ET.SubElement(pin_child, "Objects")
        conn_attrs = {"Class": "CIITPinConnectorComp"}
        if conn_id is not None:
            conn_attrs["ID"] = conn_id
        conn = ET.SubElement(pin_objects, "Item", conn_attrs)
        ET.SubElement(conn, "CIITPinConnectorComp")
    return it


def node(ciid, name, key="CiID"):
    return item("CiNode", "CiNode", {"LocalName": name}, **{key: ciid})


def wire(id_, node_ref, pts, c1="p1", c2="p2"):
    it = item("CIITLinkComp", "CIITLinkComp", {"Node": node_ref, "Connect1": c1, "Connect2": c2}, ID=id_)
    points = ET.SubElement(it[0], "Points")
    for x, y in pts:
        ET.SubElement(points, "Item", {"X": str(x), "Y": str(y)})
    return it


def pincomp(id_, x, y, links):
    """板上的 CODPinComp；links 是 ConnectList 里 (Class, ID) 序列。"""
    it = item("CODPinComp", "CODPinComp", {"CenterX": str(x), "CenterY": str(y), "Mobility": "1"}, ID=id_)
    connect = ET.SubElement(it[0], "ConnectList")
    for link_class, link_id in links:
        ET.SubElement(connect, "Item", {"Class": link_class, "ID": link_id})
    return it


def root_of(*children):
    root = ET.Element("Root")
    for child in children:
        root.append(child)
    return root


def diagram(with_circuit=True, with_elements=True, with_composite=True):
    d = ET.Element("CIITDiagram")
    if with_composite:
        composite = ET.SubElement(ET.SubElement(d, "Components"), "CODComposite")
        ET.SubElement(composite, "Objects")
    if with_elements:
        elements = ET.SubElement(d, "Elements")
        if with_circuit:
            circuit = ET.SubElement(elements, "Item", {"Class": "CiCircuit", "CiID": "cir1"})
            ET.SubElement(circuit, "CiCircuit")
    return d


# ---------- object_key / 键控索引 ----------

def test_object_key_ciid_preferred_over_id():
    it = item("CiNode", "CiNode", {}, CiID="c1", ID="i1")
    assert object_key(it) == "c1"


def test_object_key_empty_ciid_falls_back_to_id():
    """空串不算键：CiID 空串时轮到 ID。"""
    it = item("CiNode", "CiNode", {}, CiID="", ID="i1")
    assert object_key(it) == "i1"
    assert not object_key(item("CiNode", "CiNode", {}, CiID=""))
    assert not object_key(item("CiNode", "CiNode", {}))


def test_items_index_key_rules():
    keyed = item("CiNode", "CiNode", {}, ID="i1")
    keyless = item("CiNode", "CiNode", {})            # 无键不进
    empty = ET.Element("Item", {"Class": "CiNode", "ID": "i9"})   # 空 Item 不进
    first = item("CiPort", "CiPort", {}, ID="dup")
    second = item("CiPort", "CiPort", {}, ID="dup")   # 重复键后者覆盖
    sch = Schematic(root_of(keyed, keyless, empty, first, second))
    assert sch.items == {"i1": keyed, "dup": second}
    assert keyless not in sch.items.values() and empty not in sch.items.values()


def test_items_index_returns_original_tree_references():
    it = comp("c1", "&ASCR1")
    sch = Schematic(root_of(it))
    assert sch.items["c1"] is it


# ---------- by_class ----------

def test_by_class_keeps_keyless_duplicates_and_order():
    keyed = item("CiNode", "CiNode", {}, CiID="n1")
    keyless = item("CiNode", "CiNode", {})
    dup1 = item("CiNode", "CiNode", {}, CiID="n2")
    dup2 = item("CiNode", "CiNode", {}, CiID="n2")
    other = item("CiPort", "CiPort", {}, CiID="p1")
    sch = Schematic(root_of(keyed, keyless, dup1, other, dup2))
    assert sch.by_class["CiNode"] == [keyed, keyless, dup1, dup2]     # 文档顺序
    # 键控索引里重复键只有后者，两边不能互相推导
    assert list(sch.items) == ["n1", "n2", "p1"] and sch.items["n2"] is dup2


def test_by_class_skips_empty_reference_items():
    obj = item("CIITLinkComp", "CIITLinkComp", {}, ID="w1")
    ref = ET.Element("Item", {"Class": "CIITLinkComp", "ID": "w1"})   # ReferencedComponents 里的空引用
    sch = Schematic(root_of(obj, ref))
    assert sch.by_class["CIITLinkComp"] == [obj]


# ---------- iter_object_items ----------

def test_iter_object_items_document_order_and_filter():
    a = item("CiNode", "CiNode", {}, CiID="n1")
    b = item("CiPort", "CiPort", {}, CiID="p1")
    empty = ET.Element("Item", {"Class": "CiNode", "CiID": "n9"})
    nested = item("CiNode", "CiNode", {}, CiID="n2")
    a.append(nested)                      # 嵌套也按文档顺序（深度优先）收到
    root = root_of(a, b, empty)
    assert list(iter_object_items(root)) == [a, nested, b]
    assert list(iter_object_items(root, "CiNode")) == [a, nested]
    assert list(iter_object_items(root, "CiModel")) == []


# ---------- identity ----------

def _identity_comp(colls):
    return comp("c1", "&ASCX1", colls=colls)[0]


def test_identity_normal_component():
    c = _identity_comp([["&ASCRESISTOR", "&ASCRESISTOR_VIRTUAL", "&ASCx", "&ASCy"],
                        ["&ASC12", "&ASCProduct"]])
    assert identity(c) == ("RESISTOR_VIRTUAL", "RESISTOR", "component")


def test_identity_ground():
    c = _identity_comp([["&ASCPOWER_SOURCES", "&ASCGROUND"]])
    assert identity(c) == ("GROUND", "POWER_SOURCES", "ground")


def test_identity_instrument_uses_type_string():
    """40 类仪器：名字取 c1[3]，空了就 c1[1] 大写。"""
    c = _identity_comp([["", ""], ["&ASC40", "&ASCscope", "", "&ASCSCOPE", "&ASCXSC%d", ""]])
    assert identity(c) == ("SCOPE", "INSTRUMENT", "instrument")
    c = _identity_comp([["", ""], ["&ASC40", "&ASCscope"]])      # 短表补位后 c1[3] 是空串
    assert identity(c) == ("SCOPE", "INSTRUMENT", "instrument")


def test_identity_page_connector_excluded():
    c = _identity_comp([["&ASCPOWER_SOURCES", "&ASC+Ve"], ["&ASC91", "&ASCx"]])
    assert identity(c) is None


def test_identity_missing_strings():
    assert identity(_identity_comp(())) is None
    c = _identity_comp([["&ASConlyfamily"]])      # c0[1] 空 → None
    assert identity(c) is None


# ---------- 符号索引与 symbol_of ----------

def test_symbols_split_normal_and_animation():
    normal = symbol("s1", "c1")
    anim = symbol("s2", "c2", cls="CIITAnimationSymbolComp")
    sch = Schematic(root_of(normal, anim))
    assert sch.symbols == {"s1": normal}
    assert sch.animation_symbols == {"s2": anim}


def test_symbol_of_normal_beats_animation_regardless_of_order():
    comp_item = comp("c1", "&ASCU1")
    normal = symbol("s1", "c1")
    anim = symbol("s2", "c1", cls="CIITAnimationSymbolComp")
    for first, second in ((normal, anim), (anim, normal)):
        sch = Schematic(root_of(comp_item, first, second))
        assert sch.symbol_of["c1"] is normal


def test_symbol_of_animation_fills_when_no_normal():
    anim = symbol("s2", "c1", cls="CIITAnimationSymbolComp")
    sch = Schematic(root_of(anim))
    assert sch.symbol_of["c1"] is anim


def test_symbol_of_same_class_later_wins():
    a1 = symbol("s1", "c1")
    a2 = symbol("s2", "c1")
    sch = Schematic(root_of(a1, a2))
    assert sch.symbol_of["c1"] is a2
    x1 = symbol("x1", "c2", cls="CIITAnimationSymbolComp")
    x2 = symbol("x2", "c2", cls="CIITAnimationSymbolComp")
    sch = Schematic(root_of(x1, x2))
    assert sch.symbol_of["c2"] is x2


def test_symbol_of_ignores_symbols_without_component():
    orphan = symbol("s1", None)
    sch = Schematic(root_of(orphan))
    assert sch.symbol_of == {}


def test_symbol_item_for_hits_symcompid():
    comp_item = comp("c1", "&ASCR1", sym_id="s1")
    sym = symbol("s1", "c1")
    sch = Schematic(root_of(comp_item, sym))
    assert sch.symbol_item_for(comp_item) is sym


def test_symbol_item_for_symcompid_may_hit_animation():
    comp_item = comp("c1", "&ASCJ1", sym_id="s2")
    anim = symbol("s2", "c1", cls="CIITAnimationSymbolComp")
    sch = Schematic(root_of(comp_item, anim))
    assert sch.symbol_item_for(comp_item) is anim


def test_symbol_item_for_fallback_by_comp_ciid():
    """SymCompID 落空（或指到非符号对象）时按元件 CiID 反查；真实示例里 SymCompID 经常悬空。"""
    comp_item = comp("c1", "&ASCR1", sym_id="missing")
    sym = symbol("s1", "c1")
    sch = Schematic(root_of(comp_item, sym))
    assert sch.symbol_item_for(comp_item) is sym
    not_a_symbol = item("CiModel", "CiModel", {}, ID="m1")
    comp_item2 = comp("c2", "&ASCR2", sym_id="m1")
    sym2 = symbol("s2", "c2")
    sch = Schematic(root_of(not_a_symbol, comp_item2, sym2))
    assert sch.symbol_item_for(comp_item2) is sym2


def test_symbol_item_for_none_when_nothing_found():
    comp_item = comp("c1", "&ASCR1", sym_id="missing")
    sch = Schematic(root_of(comp_item))
    assert sch.symbol_item_for(comp_item) is None


def test_check_inspect_uses_symbol_fallback_for_dangling_symcompid(tmp_path):
    """真实采集模板里 SymCompID 可能悬空；inspect 仍要按 CiComponent 反查符号位置。"""
    comp_item = comp("c1", "&ASCR1", sym_id="missing", colls=[["&ASCfamily", "&ASCPART"]])
    sym = symbol("s1", "c1")
    ET.SubElement(sym[0], "CODLineComp", {"pt0X": "0", "pt0Y": "0", "pt1X": "30", "pt1Y": "60"})
    target = tmp_path / "x.ms14"
    xmlio.save(root_of(comp_item, sym), target)
    item_info = check.inspect(target)["components"][0]
    assert item_info["pos"] == [15.0, 30.0]


# ---------- component_items ----------

def test_component_items_document_order_includes_keyless():
    c1 = comp("c1", "&ASCR1")
    keyless = comp(None, "&ASCR2")
    c2 = comp("c2", "&ASCR3")
    sch = Schematic(root_of(c1, keyless, c2))
    assert sch.component_items() == [c1, keyless, c2]


# ---------- first_diagram / main_diagram ----------

def test_first_diagram_is_simply_the_first():
    d1, d2 = diagram(with_circuit=False), diagram()
    root = root_of(d1, d2)
    assert first_diagram(root) is d1
    assert first_diagram(root_of()) is None


def test_main_diagram_requires_full_structure():
    loose = diagram(with_circuit=False)           # 第一个图没有 CiCircuit，只是第一个图
    strict = diagram()
    root = root_of(loose, strict)
    found = main_diagram(root)
    assert isinstance(found, MainDiagram)
    assert found.diagram is strict
    assert found.circuit_item.get("Class") == "CiCircuit"
    assert found.composite.tag == "CODComposite" and found.elements.tag == "Elements"
    diagram_, composite, elements, circuit_item = found      # 可解包
    assert diagram_ is strict


def test_main_diagram_skips_incomplete_diagrams():
    assert main_diagram(root_of(diagram(with_composite=False), diagram())).diagram is not None
    assert main_diagram(root_of(diagram(with_elements=False), diagram())).diagram is not None


def test_main_diagram_raises_when_absent():
    with pytest.raises(ValueError):
        main_diagram(root_of())
    with pytest.raises(ValueError):
        main_diagram(root_of(diagram(with_circuit=False)))


def test_main_diagram_circuit_must_be_direct_child():
    """CiCircuit 藏在更深处的图不算主图（严格按 builder 定义）。"""
    d = diagram(with_circuit=False)
    wrapper = ET.SubElement(d.find("./Elements"), "Wrapper")
    circuit = ET.SubElement(wrapper, "Item", {"Class": "CiCircuit", "CiID": "cir1"})
    ET.SubElement(circuit, "CiCircuit")
    with pytest.raises(ValueError):
        main_diagram(root_of(d))


# ---------- pin_connector_ports ----------

def test_pin_connector_ports_canonical_paths_and_empty_connector():
    sym = symbol("s1", "c1", pins=[("conn1", "port1"), (None, "port2")])
    sch = Schematic(root_of(sym))
    ports = sch.pin_connector_ports()
    assert ports["conn1"] == "port1"
    assert None in ports and ports[None] == "port2"     # connector 可空也记录


def test_pin_connector_ports_excludes_animation_symbols():
    anim = symbol("s1", "c1", cls="CIITAnimationSymbolComp", pins=[("conn1", "port1")])
    sch = Schematic(root_of(anim))
    assert sch.pin_connector_ports() == {}


def test_pin_connector_ports_includes_instruments():
    sym = symbol("s1", "xsc1comp", pins=[("conn1", "port1")])
    sch = Schematic(root_of(sym))
    assert sch.pin_connector_ports() == {"conn1": "port1"}


def test_pin_connector_ports_only_canonical_direct_paths():
    """深挖才能找到的 connector 不算：必须是 Objects/Item 下 PinSymbol 里的规范路径。"""
    sym = symbol("s1", "c1")
    deep = ET.SubElement(sym[0], "CIITPinSymbolComp")
    objects = ET.SubElement(deep, "Objects")
    conn = ET.SubElement(objects, "Item", {"Class": "CIITPinConnectorComp", "ID": "connX"})
    ET.SubElement(conn, "CIITPinConnectorComp")
    sch = Schematic(root_of(sym))
    assert sch.pin_connector_ports() == {}


def test_graphic_groups_missing_wire_endpoints_do_not_merge_nets():
    """缺 Connect1/Connect2 的导线不能通过 None 把两条正常导线错误并成一组。"""
    comp_item = comp("c1", "&ASCR1")
    ports = []
    for port_id, local in (("port1", "&ASC1"), ("port2", "&ASC2")):
        p = item("CiPort", "CiPort", {"LocalName": local, "Component": "c1"}, CiID=port_id)
        ports.append(p)
    sym = symbol("s1", "c1", pins=[("conn1", "port1"), ("conn2", "port2")])
    valid1 = wire("w1", "n1", [(0, 0), (9, 0)], c1="conn1", c2="connA")
    valid2 = wire("w2", "n2", [(0, 9), (9, 9)], c1="conn2", c2="connB")
    bad1 = wire("w3", "n1", [(0, 0), (0, 9)], c1="connA", c2="connX")
    bad1[0].attrib.pop("Connect2")
    bad2 = wire("w4", "n2", [(9, 0), (9, 9)], c1="connY", c2="connB")
    bad2[0].attrib.pop("Connect1")
    circuit = check.Circuit(root_of(comp_item, *ports, sym, valid1, valid2, bad1, bad2))
    assert sorted(map(sorted, circuit.graphic_groups())) == [["R1.1"], ["R1.2"]]


# ---------- wire_paths ----------

def _network(*nodes):
    """(网络名, [(位号, 符号类或 None 表示隐藏), ...])；端口和图形 ID 各自唯一。"""
    root = root_of(diagram())
    index = 0
    for i, (name, refs) in enumerate(nodes):
        n = node(f"n{i}", xmlio.asc(name))
        ports = ET.SubElement(n[0], "Ports")
        root.append(n)
        for ref, cls in refs:
            pid, cid = f"p{index}", f"c{index}"
            root.append(comp(cid, xmlio.asc(ref)))
            root.append(item("CiPort", "CiPort", {"LocalName": "&ASC1", "Component": cid}, CiID=pid))
            ET.SubElement(ports, "Item", CiID=pid)
            if cls:
                root.append(symbol(f"s{index}", cid, cls=cls, pins=[(f"k{index}", pid)]))
            index += 1
    return root


def test_same_name_nodes_share_ports_and_do_not_mask_disconnections():
    cls = "CIITSymbolComp"
    root = _network(("Out", [("R1", cls), ("R2", cls)]), ("OUT", [("R3", cls), ("U1", None)]))
    root.append(wire("w1", "n0", [(0, 0), (9, 0)], "k0", "k1"))
    report = check.check_root(root)
    assert report["nets"]["out"] == ["R1.1", "R2.1", "R3.1", "U1.1"]
    assert not report["ok"] and any("R3.1" in p for p in report["problems"])
    root.append(wire("w2", "n1", [(9, 0), (18, 0)], "k1", "k2"))
    assert check.check_root(root)["ok"]


def test_a_missing_connector_is_not_a_hidden_pin():
    cls = "CIITSymbolComp"
    root = _network(("out", [("R1", cls), ("R2", cls)]))
    root.append(wire("w", "n0", [], "k0", "k1"))
    root.find("./Item[@ID='s1']//CIITPinSymbolComp/Objects").clear()
    report = check.check_root(root)
    assert not report["ok"] and any("R2.1" in p for p in report["problems"])


def test_no_wires_is_not_a_valid_connected_net_even_if_external_pins_remain():
    cls = "CIITSymbolComp"
    root = _network(("out", [("R1", cls), ("R2", cls)]))
    for i in range(2):
        root.append(pincomp(f"e{i}", 9 * i, 0, [("CIITPinConnectorComp", f"k{i}")]))
    report = check.check_root(root, {"out": {"R1.1", "R2.1"}})
    assert not report["ok"]
    root.remove(root[-1])
    root.remove(root[-1])
    assert not check.check_root(root)["ok"]


def test_same_label_bridges_islands_but_same_net_name_alone_does_not():
    cls = "CIITSymbolComp"
    for end, expected in [("CVirtualConnector", True), (cls, False)]:
        root = _network(("vcc", [("V1", cls), ("VCC", end)]), ("vcc", [("U1", cls), ("VCC", end)]))
        root.extend([wire("a", "n0", [], "k0", "k1"), wire("b", "n1", [], "k2", "k3")])
        assert check.check_root(root)["ok"] is expected


def test_supply_symbols_bridge_only_their_own_rail():
    cls = "CIITSymbolComp"
    root = _network(("VCC", [("R1", cls), ("VCC", cls), ("R2", cls), ("VCC", cls), ("VCC", cls)]))
    for pid in ("p1", "p3", "p4"):
        root.find(f"./Item[@CiID='{pid}']/CiPort").set("LocalName", "&ASCVCC")
    root.extend([wire("a", "n0", [], "k0", "k1"), wire("b", "n0", [], "k2", "k3")])
    assert check.check_root(root)["ok"]
    root.remove(root[-1])
    assert not check.check_root(root)["ok"]


def test_explicit_virtual_net_overrides_stale_local_names_across_physical_nodes():
    cls, label = "CIITSymbolComp", "CVirtualConnector"
    root = _network(("s2", [("s5", label), ("U1", cls)]), ("s2", [("s2", label)]),
                    ("s2", [("U2", cls)]), ("vt", [("s5", label), ("U3", cls)]))
    for index, net in [(0, "s5"), (2, "s2"), (4, "s5")]:
        pin = root.find(f"./Item[@ID='s{index}']//CIITPinSymbolComp")
        info = ET.SubElement(ET.SubElement(pin, "ElectricalObject"), "ModifierInfo")
        elem = ET.SubElement(info, "Element", NetModifier="&ASCNI_EWB_NET_VIRTUAL")
        ET.SubElement(elem, "Item", Value=xmlio.asc(net))
    for i, (a, b, text) in enumerate([("k0", "k1", "a"), ("k2", "j", "b"),
                                       ("j", "k3", "b"), ("k4", "k5", "c")]):
        w = wire(f"w{i}", f"n{i}", [(0, 0), (9, 0)], a, b)
        w[0].set("NodeText", text)
        root.append(w)
    report = check.check_root(root)
    assert report["ok"], report["problems"]
    assert report["nets"] == {"s2": ["U2.1", "s2.1"], "s5": ["U1.1", "U3.1", "s5.1"]}
    assert {net: len(paths) for net, paths in Schematic(root).wire_paths().items()} == {"s2": 2, "s5": 2}


def test_empty_name_uses_explicit_wire_name_for_checks_and_probes():
    cls = "CIITSymbolComp"
    root = _network(("EMPTY_NAME", [("U1", cls), ("U2", cls)]), ("EMPTY_NAME", [("U3", cls), ("U4", cls)]))
    for index, name in enumerate(("Q1", "Q2")):
        w = wire(f"w{index}", f"n{index}", [(0, 0), (2, 2)], f"k{index*2}", f"k{index*2+1}")
        info = ET.SubElement(ET.SubElement(w[0], "ElectricalObject"), "ModifierInfo")
        elem = ET.SubElement(info, "Element", NetModifier="&ASCNI_EWB_NET_NAME")
        ET.SubElement(elem, "Item", Value=xmlio.asc(name))
        root.append(w)
    report = check.check_root(root)
    assert report["ok"] and set(report["nets"]) == {"q1", "q2"}
    assert Schematic(root).wire_paths().keys() == report["nets"].keys()


def test_renamed_supply_has_the_same_rail_semantics():
    cls = "CIITSymbolComp"
    root = _network(("24V", [("24V", cls), ("R1", cls), ("24V", cls), ("R2", cls)]))
    for index in (0, 2):
        root.find(f"./Item[@CiID='p{index}']/CiPort").set("LocalName", "&ASCVCC")
        root.append(comp(f"c{index}", "&ASC24V", colls=[["&ASCPOWER_SOURCES", "&ASCVCC"]]))
    root.extend([wire("a", "n0", [], "k0", "k1"), wire("b", "n0", [], "k2", "k3")])
    assert check.check_root(root)["ok"]


def test_bus_entries_bridge_only_matching_lines():
    cls = "CIITSymbolComp"
    root = _network(("data", [("U1", cls), ("U2", cls)]))
    for index in range(2):
        entry = item("CIITBusEntry", "CIITBusEntry", ID=f"b{index}")
        ET.SubElement(ET.SubElement(entry[0], "Objects"), "Item", Class="CIITPinConnectorComp", ID=f"e{index}")
        info = ET.SubElement(ET.SubElement(entry[0], "ElectricalObject"), "ModifierInfo")
        line = ET.SubElement(ET.SubElement(info, "Element"), "Item", Value="&ASCData")
        root.extend([entry, wire(f"w{index}", "n0", [], f"k{index}", f"e{index}")])
    assert check.check_root(root)["ok"]
    line.set("Value", "&ASCClock")
    assert not check.check_root(root)["ok"]


def test_different_subcircuits_do_not_share_local_net_names():
    cls = "CIITSymbolComp"
    root = _network(("out", [("R1", cls), ("R2", cls)]), ("out", [("C1", cls), ("C2", cls)]))
    root.find("./Item[@CiID='n0']/CiNode").set("Circuit", "cir1")
    root.find("./Item[@CiID='n1']/CiNode").set("Circuit", "cir2")
    root.extend([wire("a", "n0", [], "k0", "k1"), wire("b", "n1", [], "k2", "k3")])
    report = check.check_root(root)
    assert report["ok"] and report["nets"]["out"] == ["R1.1", "R2.1"]
    assert ["C1.1", "C2.1"] in report["nets"].values()


def test_mapped_bus_line_disambiguates_an_autonamed_node():
    cls = "CIITSymbolComp"
    root = _network(("9", [("U1", cls), ("U2", cls)]), ("9", [("U3", cls)]), ("bus_d", [("U4", cls)]))
    root.append(wire("a", "n0", [], "k0", "k1"))
    bus = item("CIITBusCompV8", "CIITBusCompV8", ID="bus")
    mapping = ET.SubElement(bus[0], "MapBusLine2NetName")
    ET.SubElement(ET.SubElement(mapping, "Element", Key="&ASCD"), "Item", Value="&ASCBus_D")
    root.append(bus)
    for i in (1, 2):
        entry = item("CIITBusEntry", "CIITBusEntry", ID=f"bus{i}")
        pin = item("CIITPinConnectorComp", "CIITPinConnectorComp", ID=f"pin{i}")
        ET.SubElement(ET.SubElement(pin[0], "ConnectList"), "Item", ID=f"e{i}", Class="CODPinComp")
        ET.SubElement(entry[0], "Objects").append(pin)
        info = ET.SubElement(ET.SubElement(entry[0], "ElectricalObject"), "ModifierInfo")
        ET.SubElement(ET.SubElement(info, "Element"), "Item", Value="&ASCD")
        root.extend([entry, pincomp(f"e{i}", 0, 0, [("CIITPinConnectorComp", f"pin{i}")]),
                     wire(f"w{i}", f"n{i}", [], f"k{i+1}", f"e{i}")])
    report = check.check_root(root)
    assert report["ok"] and report["nets"] == {"9": ["U1.1", "U2.1"], "bus_d": ["U3.1", "U4.1"]}


def test_ground_islands_can_be_separate_but_must_not_short_signal():
    cls = "CIITSymbolComp"
    root = _network(("0", [("R1", cls), ("0", cls), ("R2", cls), ("0", cls)]),
                    ("out", [("R3", cls)]))
    root.extend([wire("a", "n0", [], "k0", "k1"), wire("b", "n0", [], "k2", "k3")])
    assert check.check_root(root)["ok"]
    root.append(wire("bad", "n1", [], "k1", "k4"))
    assert not check.check_root(root)["ok"]


def test_wire_paths_basic_and_lowercase():
    n = node("n1", "&ASCVout")
    w = wire("w1", "n1", [(0, 0), (9, 0), (9, 18)])
    sch = Schematic(root_of(n, w))
    assert sch.wire_paths() == {"vout": [[(0.0, 0.0), (9.0, 0.0), (9.0, 18.0)]]}


def test_wire_paths_preserves_full_polyline_and_order():
    n = node("n1", "&ASCa")
    w1 = wire("w1", "n1", [(0, 0), (9, 0)])
    w2 = wire("w2", "n1", [(9, 0), (9, 9), (18, 9)])
    sch = Schematic(root_of(n, w1, w2))
    assert sch.wire_paths()["a"] == [[(0.0, 0.0), (9.0, 0.0)], [(9.0, 0.0), (9.0, 9.0), (18.0, 9.0)]]


def test_wire_paths_unknown_node_skips_whole_wire():
    n = node("n1", "&ASCa")
    good = wire("w1", "n1", [(0, 0), (9, 0)])
    orphan = wire("w2", "no_such_node", [(0, 0), (0, 9)])
    sch = Schematic(root_of(n, good, orphan))
    assert sch.wire_paths() == {"a": [[(0.0, 0.0), (9.0, 0.0)]]}


def test_wire_paths_node_keyed_strictly_by_ciid():
    """CiNode 只按 CiID：只有 ID 的节点对不上，导线整条跳过。"""
    n = node("n1", "&ASCa", key="ID")
    w = wire("w1", "n1", [(0, 0), (9, 0)])
    sch = Schematic(root_of(n, w))
    assert sch.wire_paths() == {}


def test_wire_paths_keyless_wire_still_counted():
    n = node("n1", "&ASCa")
    it = item("CIITLinkComp", "CIITLinkComp", {"Node": "n1"})      # 无键导线
    points = ET.SubElement(it[0], "Points")
    ET.SubElement(points, "Item", {"X": "0", "Y": "0"})
    ET.SubElement(points, "Item", {"X": "9", "Y": "0"})
    sch = Schematic(root_of(n, it))
    assert sch.wire_paths() == {"a": [[(0.0, 0.0), (9.0, 0.0)]]}


def test_wire_paths_keyless_node_does_not_catch_missing_reference():
    """keyless CiNode 不能以 None 为键；缺少 Node 的导线仍应视为未知网络并跳过。"""
    keyless_node = item("CiNode", "CiNode", {"LocalName": "&ASCa"})
    orphan = item("CIITLinkComp", "CIITLinkComp", {})
    points = ET.SubElement(orphan[0], "Points")
    ET.SubElement(points, "Item", {"X": "0", "Y": "0"})
    sch = Schematic(root_of(keyless_node, orphan))
    assert sch.wire_paths() == {}


# ---------- wired_pin_points ----------

def _wired_fixture():
    """一个元件符号引脚 + 仪器符号引脚 + 结点引脚，都是板上的 CODPinComp。"""
    comp_item = comp("c1", "&ASCR1", colls=[["&ASCRESISTOR", "&ASCRESISTOR_VIRTUAL"]])
    xsc_item = comp("c2", "&ASCXSC1", colls=[["", ""], ["&ASC40", "&ASCscope", "", "&ASCSCOPE"]])
    normal = symbol("s1", "c1", pins=[("connR", "portR")])
    instr = symbol("s2", "c2", pins=[("connX", "portX")])
    pin_r = pincomp("pd1", 10, 20, [("CIITPinConnectorComp", "connR")])
    pin_x = pincomp("pd2", 30, 40, [("CIITPinConnectorComp", "connX")])
    junction = pincomp("pd3", 50, 60, [("CODPinComp", "pd4")])       # 结点：连的是 CODPinComp
    return root_of(comp_item, xsc_item, normal, instr, pin_r, pin_x, junction)


def test_wired_pin_points_excludes_instruments_and_junctions():
    sch = Schematic(_wired_fixture())
    assert sch.wired_pin_points(include_instruments=False) == {(10.0, 20.0)}


def test_wired_pin_points_include_instruments():
    sch = Schematic(_wired_fixture())
    assert sch.wired_pin_points(include_instruments=True) == {(10.0, 20.0), (30.0, 40.0)}


def test_wired_pin_points_requires_explicit_instrument_policy():
    sch = Schematic(_wired_fixture())
    with pytest.raises(TypeError):
        sch.wired_pin_points()


def test_wired_pin_points_only_first_connect_list_item():
    """外部引脚只看 ConnectList 第一个 Item：第二个才连到元件引脚的不算。"""
    comp_item = comp("c1", "&ASCR1", colls=[["&ASCf", "&ASCn"]])
    sym = symbol("s1", "c1", pins=[("connR", "portR")])
    pin = pincomp("pd1", 10, 20, [("CODPinComp", "other"), ("CIITPinConnectorComp", "connR")])
    sch = Schematic(root_of(comp_item, sym, pin))
    assert sch.wired_pin_points(include_instruments=False) == set()


def test_wired_pin_points_connector_item_must_be_nonempty():
    """符号里的 connector 引用（空 Item）不算，必须是带实体的 connector。"""
    comp_item = comp("c1", "&ASCR1", colls=[["&ASCf", "&ASCn"]])
    sym = symbol("s1", "c1", pins=[("connR", "portR")])
    # 把符号里的 connector 换成空壳
    for c in list(sym.iter("Item")):
        if c.get("Class") == "CIITPinConnectorComp":
            c.clear()
            c.set("Class", "CIITPinConnectorComp")
            c.set("ID", "connR")
    pin = pincomp("pd1", 10, 20, [("CIITPinConnectorComp", "connR")])
    sch = Schematic(root_of(comp_item, sym, pin))
    assert sch.wired_pin_points(include_instruments=False) == set()


def test_wired_pin_points_keyless_connector_is_not_a_connection():
    """空/缺失 connector ID 只是对象事实，不能被当成同一个真实连接点。"""
    comp_item = comp("c1", "&ASCR1", colls=[["&ASCf", "&ASCn"]])
    sym = symbol("s1", "c1", pins=[(None, "portR")])
    pin = pincomp("pd1", 10, 20, [("CIITPinConnectorComp", "connR")])
    pin[0].find("ConnectList/Item").attrib.pop("ID")
    sch = Schematic(root_of(comp_item, sym, pin))
    assert sch.wired_pin_points(include_instruments=False) == set()


# ---------- interactive_timing / TSTOP ----------

SIMSTATE = "before TSTOP:double{111} mid DEFAULT_INST_SETTINGS chunk TSTOP:double{5e-3} tail TSTOP:double{9}"


def test_read_tstop_first_after_marker():
    assert read_tstop(SIMSTATE) == 5e-3


def test_read_tstop_missing_returns_none():
    assert read_tstop("") is None
    assert read_tstop(None) is None
    assert read_tstop("no marker at all TSTOP:double{1}") is None          # marker 前的不算
    assert read_tstop("DEFAULT_INST_SETTINGS no tstop here") is None


def test_replace_tstop_only_first_after_marker():
    out = replace_tstop(SIMSTATE, 0.02)
    assert "TSTOP:double{111}" in out                        # marker 前的不动
    assert "TSTOP:double{0.02}" in out
    assert "TSTOP:double{9}" in out                          # 第二个也不动
    assert out.index("TSTOP:double{0.02}") > out.index("DEFAULT_INST_SETTINGS")


def test_replace_tstop_strict_errors():
    with pytest.raises(ValueError):
        replace_tstop("TSTOP:double{1} no marker", 0.02)
    with pytest.raises(ValueError):
        replace_tstop("DEFAULT_INST_SETTINGS but no tstop", 0.02)
    with pytest.raises(ValueError):
        replace_tstop("", 0.02)


def xsc_node(name, timebase_values=(), key="&ASCNI_EWB_TIMEBASE_SCALE_VALUE"):
    node_ = ET.Element("CSourceSymbolCollectNode", {"CompLongName": name})
    for v in timebase_values:
        el = ET.SubElement(node_, "Element", {"Key": key})
        ET.SubElement(el, "CDataElement", {"Data": str(v)})
    return node_


def test_interactive_timing_reads_sim_time_and_sweep():
    d = diagram()
    d.set("SimState", SIMSTATE)
    xsc = xsc_node("&ASCXSC1#1/demo:", ["0.0005"])
    timing = interactive_timing(root_of(d, xsc))
    assert isinstance(timing, InteractiveTiming)
    assert timing.sim_time == 5e-3
    assert timing.sweep == pytest.approx(10 * 0.0005)        # 一屏 = 10 格


def test_interactive_timing_missing_pieces_are_none():
    d = diagram()
    timing = interactive_timing(root_of(d))
    assert timing.sim_time is None and timing.sweep is None


def test_interactive_timing_requires_diagram():
    with pytest.raises(ValueError):
        interactive_timing(root_of())


def test_interactive_timing_first_xsc_only():
    """只查第一个 XSC 仪器；它没有 timebase 就是 None，不看后面的。"""
    d = diagram()
    d.set("SimState", SIMSTATE)
    first = xsc_node("&ASCXSC1#1/demo:", [])
    second = xsc_node("&ASCXSC2#1/demo:", ["0.001"])
    timing = interactive_timing(root_of(d, first, second))
    assert timing.sweep is None


def test_interactive_timing_duplicate_key_later_wins():
    d = diagram()
    xsc = xsc_node("&ASCXSC1#1/demo:", ["0.0005", "0.002"])
    timing = interactive_timing(root_of(d, xsc))
    assert timing.sweep == pytest.approx(10 * 0.002)


def test_set_sim_time_roundtrip(tmp_path):
    d = diagram()
    d.set("SimState", SIMSTATE)
    target = tmp_path / "demo.ms14"
    xmlio.save(root_of(d), target)
    set_sim_time(target, 0.02)
    timing = interactive_timing(xmlio.load(target))
    assert timing.sim_time == pytest.approx(0.02)
    state = first_diagram(xmlio.load(target)).get("SimState")
    assert "TSTOP:double{111}" in state and "TSTOP:double{9}" in state


def test_set_sim_time_without_marker_raises(tmp_path):
    d = diagram()
    target = tmp_path / "demo.ms14"
    xmlio.save(root_of(d), target)
    with pytest.raises(ValueError):
        set_sim_time(target, 0.02)


# ---------- 快照语义 ----------

def test_schematic_is_construction_time_snapshot():
    c1 = comp("c1", "&ASCR1")
    root = root_of(c1)
    sch = Schematic(root)
    added = comp("c2", "&ASCR2")
    root.append(added)
    assert "c2" not in sch.items and "c2" not in sch.comps
    assert added not in sch.by_class["CiComponent"]
    c1[0].set("SymCompID", "late")          # 索引是引用快照：元素本身的修改可见
    assert sch.items["c1"][0].get("SymCompID") == "late"


def test_schematic_instrument_nodes_and_refdes_infos():
    inst = ET.Element("CSourceSymbolCollectNode", {"CompLongName": "&ASCXSC1#1/demo:"})
    info = ET.Element("CIRToInfoMapItem", {"CIRKey": "&ASCR1"})
    sch = Schematic(root_of(inst, info))
    assert sch.instrument_nodes == [inst]
    assert sch.refdes_infos == [info]


# ---------- structural 对 main_diagram 的复用 ----------

def test_shell_from_blank_clears_main_diagram_containers(tmp_path):
    from multisim_cli import structural
    d = diagram()
    elements = d.find("./Elements")
    stray = item("CiNode", "CiNode", {"LocalName": "&ASCx"}, CiID="n1")
    elements.append(stray)                    # 主图里的网络，清壳时要摘掉
    objects = d.find("./Components/CODComposite/Objects")
    objects.append(item("CIITLinkComp", "CIITLinkComp", {}, ID="w1"))
    for tag in ("Nodes", "Components"):
        ET.SubElement(d.find("./Elements/Item/CiCircuit"), tag).append(ET.Element("Item", {"CiID": "n1"}))
    root = root_of(d)
    instruments = ET.SubElement(root, "InstrumentsData")
    ET.SubElement(instruments, "CSourceSymbolCollectNode")
    blank = tmp_path / "blank.xml"
    xmlio.save(root, blank)
    shell = structural.shell_from_blank(blank)
    main = main_diagram(shell)
    assert len(main.composite.find("Objects")) == 0
    assert [c.get("Class") for c in main.elements] == ["CiCircuit"]
    assert len(main.circuit_item.find("./CiCircuit/Nodes")) == 0
    assert len(next(shell.iter("InstrumentsData"))) == 0


def test_shell_from_blank_without_main_diagram_is_silent_noop(tmp_path):
    from multisim_cli import structural
    d = diagram(with_circuit=False)
    elements = d.find("./Elements")
    stray = item("CiNode", "CiNode", {"LocalName": "&ASCx"}, CiID="n1")
    elements.append(stray)
    blank = tmp_path / "blank.xml"
    xmlio.save(root_of(d), blank)
    shell = structural.shell_from_blank(blank)      # 不报错
    assert any(it.get("CiID") == "n1" for it in shell.iter("Item"))   # 主图清理没动过
