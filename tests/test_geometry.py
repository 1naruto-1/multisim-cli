"""主图导线坐标归一化、几何自检与探针位置校验。"""
import math
import xml.etree.ElementTree as ET

import pytest

from multisim_cli import check, geometry
from multisim_cli.schematic import Schematic


def _item(cls, tag=None, attrs=None, **outer):
    it = ET.Element("Item", {"Class": cls, **outer})
    if tag:
        ET.SubElement(it, tag, attrs or {})
    return it


def _symbol(sym_id, comp_id, conn_id, port_id, x, y):
    it = _item("CIITSymbolComp", "CIITSymbolComp", {
        "CiComponent": comp_id, "Transformer-M00": "1", "Transformer-M01": "0",
        "Transformer-M10": "0", "Transformer-M11": "1",
        "Transformer-M20": str(x), "Transformer-M21": str(y),
    }, ID=sym_id)
    objects = ET.SubElement(it[0], "Objects")
    pin_it = _item("CIITPinSymbolComp", "CIITPinSymbolComp", {"PortID": port_id}, ID=f"{sym_id}_pin")
    pin_objects = ET.SubElement(pin_it[0], "Objects")
    pin_objects.append(_item("CIITPinConnectorComp", "CIITPinConnectorComp",
                             {"ptCenterX": "0", "ptCenterY": "0"}, ID=conn_id))
    objects.append(pin_it)
    return it


def _pincomp(pid, x, y, conn_id):
    it = _item("CODPinComp", "CODPinComp", {"CenterX": str(x), "CenterY": str(y)}, ID=pid)
    ET.SubElement(ET.SubElement(it[0], "ConnectList"), "Item",
                  {"Class": "CIITPinConnectorComp", "ID": conn_id})
    return it


def _wire(wid, node_id, pts, c1, c2, parent, transform=None):
    attrs = {"Node": node_id, "Connect1": c1, "Connect2": c2}
    attrs.update(transform or {})
    it = _item("CIITLinkComp", "CIITLinkComp", attrs, ID=wid)
    points = ET.SubElement(it[0], "Points")
    for x, y in pts:
        ET.SubElement(points, "Item", {"X": str(x), "Y": str(y)})
    parent.append(it)
    return it


def _circuit_fixture():
    root = ET.Element("Root")
    d = ET.SubElement(root, "CIITDiagram", {"PageWidth": "11", "PageHeight": "8.5"})
    ET.SubElement(ET.SubElement(d, "Components"), "CODComposite")
    objects = ET.SubElement(d.find("Components/CODComposite"), "Objects")
    elements = ET.SubElement(d, "Elements")
    ET.SubElement(ET.SubElement(elements, "Item", {"Class": "CiCircuit", "CiID": "c1"}), "CiCircuit")

    for cid, name, port in (("comp1", "&ASCR1", "port1"), ("comp2", "&ASCR2", "port2")):
        root.append(_item("CiComponent", "CiComponent", {"LocalName": name, "Circuit": "c1"}, CiID=cid))
        root.append(_item("CiPort", "CiPort", {"LocalName": "&ASC1", "Component": cid}, CiID=port))
    node = _item("CiNode", "CiNode", {"LocalName": "&ASCout", "Circuit": "c1"}, CiID="n1")
    ports = ET.SubElement(node[0], "Ports")
    ET.SubElement(ports, "Item", {"CiID": "port1"})
    ET.SubElement(ports, "Item", {"CiID": "port2"})
    root.append(node)
    objects.extend([
        _symbol("s1", "comp1", "k1", "port1", 126, 90),
        _symbol("s2", "comp2", "k2", "port2", 174, 90),
    ])
    root.append(_pincomp("pd1", 126, 90, "k1"))
    root.append(_pincomp("pd2", 174, 90, "k2"))
    return root, d, objects


def test_wire_paths_transforms_main_diagram_and_excludes_subcircuit():
    root, d, holder = _circuit_fixture()
    _wire("w1", "n1", [(0, 0), (48, 0)], "pd1", "pd2", holder,
          {"Transformer-M00": "0", "Transformer-M01": "1",
           "Transformer-M10": "-1", "Transformer-M11": "0",
           "Transformer-M20": "126", "Transformer-M21": "90"})

    # 子电路图复用主图局部网名，内部导线不能与主图几何混合。
    sub = ET.SubElement(root, "CIITDiagram")
    ET.SubElement(ET.SubElement(sub, "Components"), "CODComposite")
    sub_objects = ET.SubElement(sub.find("Components/CODComposite"), "Objects")
    sub_el = ET.SubElement(sub, "Elements")
    ET.SubElement(ET.SubElement(sub_el, "Item", {"Class": "CiCircuit", "CiID": "subc"}), "CiCircuit")
    sub_node = _item("CiNode", "CiNode", {"LocalName": "&ASCout", "Circuit": "subc"}, CiID="nsub")
    root.append(sub_node)
    _wire("wsub", "nsub", [(126, 90), (174, 90)], "pd1", "pd2", sub_objects)
    # 即使子电路导线错误引用主图 Node，也不应混进主图 wire_paths。
    _wire("wsub2", "n1", [(0, 0), (9, 9)], "pd1", "pd2", sub_objects)

    sch = Schematic(root)
    assert sch.wire_paths() == {"out": [[(126.0, 90.0), (126.0, 138.0)]]}


def test_wired_pin_points_derive_from_matching_wire_endpoints_with_transform_and_symbol():
    root, d, holder = _circuit_fixture()
    # pd1 的 CODPin CenterX/Y 是陈旧坐标；符号引脚与导线端点都在 (126,90)。
    root.find("./Item[@ID='pd1']/CODPinComp").set("CenterX", "11")
    root.find("./Item[@ID='pd1']/CODPinComp").set("CenterY", "22")
    _wire("w1", "n1", [(0, 0), (48, 0)], "pd1", "pd2", holder,
          {"Transformer-M00": "1", "Transformer-M01": "0",
           "Transformer-M10": "0", "Transformer-M11": "1",
           "Transformer-M20": "126", "Transformer-M21": "90"})
    # pd2 除了正常端点外又关联到远离引脚的孤立端点：只保留可印证的锚点。
    _wire("w_extra", "n1", [(400, 400), (410, 410)], "pd2", "pd2", holder)

    pins = Schematic(root).wired_pin_points(include_instruments=False)
    assert (126.0, 90.0) in pins
    assert (11.0, 22.0) not in pins
    assert (400.0, 400.0) not in pins and (174.0, 90.0) in pins


def test_check_flags_shifted_endpoint_visibly_as_warning():
    root, d, holder = _circuit_fixture()
    _wire("w1", "n1", [(126, 90), (174, 90)], "pd1", "pd2", holder)
    before = check.check_root(root)
    assert before["ok"] and not any("端点" in w for w in before["warnings"])

    first = root.find(".//Item[@ID='w1']//Points/Item")
    first.set("X", str(float(first.get("X")) + 37))
    first.set("Y", str(float(first.get("Y")) + 23))
    after = check.check_root(root)
    assert after["ok"]
    assert any("端点" in w and "163" in w and "113" in w for w in after["warnings"]), after["warnings"]
    assert Schematic(root).wire_paths()["out"][0][0] == (163.0, 113.0)


def test_check_handles_junctions_singletons_repeats_and_flags_diagonal_or_malformed():
    root, d, holder = _circuit_fixture()
    _wire("w1", "n1", [(126, 90), (150, 90)], "pd1", "j1", holder)
    _wire("w2", "n1", [(150, 90), (174, 90)], "j1", "pd2", holder)
    _wire("w3", "n1", [(150, 90), (150, 110)], "j1", "j2", holder)
    _wire("w_single", "n1", [(150, 110)], "j2", "j2", holder)
    _wire("w_rep", "n1", [(150, 110), (150, 110)], "j2", "j2", holder)
    clean = check.check_root(root)
    assert clean["ok"] and not clean["problems"]
    assert not any("端点" in w for w in clean["warnings"])
    assert [(150.0, 110.0)] in Schematic(root).wire_paths()["out"]

    diag = _wire("w_diag", "n1", [(10, 10), (40, 40)], "pd1", "pd2", holder)
    report = check.check_root(root)
    assert report["ok"] and any("对角" in w or "正交" in w for w in report["warnings"])
    holder.remove(diag)

    bad = _wire("w_nan", "n1", [(10, 10), (40, 10)], "pd1", "pd2", holder)
    bad.find(".//Points/Item").set("X", "nan")
    report = check.check_root(root)
    assert report["ok"] and any("非有限" in w for w in report["warnings"])


def test_check_does_not_mix_subcircuit_wire_crossings():
    root, d, holder = _circuit_fixture()
    _wire("w1", "n1", [(0, 0), (100, 0)], "pd1", "pd2", holder)
    node2 = _item("CiNode", "CiNode", {"LocalName": "&ASCother", "Circuit": "c1"}, CiID="n2")
    root.append(node2)
    _wire("w2", "n2", [(50, -10), (50, 10)], "pd1", "pd2", holder)
    assert check.check_root(root)["crossings"] == 1

    sub = ET.SubElement(root, "CIITDiagram")
    ET.SubElement(ET.SubElement(sub, "Components"), "CODComposite")
    sub_el = ET.SubElement(sub, "Elements")
    ET.SubElement(ET.SubElement(sub_el, "Item", {"Class": "CiCircuit", "CiID": "subc"}), "CiCircuit")
    sub_node = _item("CiNode", "CiNode", {"LocalName": "&ASCsub", "Circuit": "subc"}, CiID="nsub")
    root.append(sub_node)
    _wire("wsub", "nsub", [(50, -10), (50, 10)], "pd1", "pd2", sub)
    assert check.check_root(root)["crossings"] == 1


def test_rotated_pin_is_not_rotated_twice():
    root, _, holder = _circuit_fixture()
    sym = holder.find("./Item[@ID='s1']/CIITSymbolComp")
    sym.attrib.update({"Transformer-M00": "0", "Transformer-M01": "1",
                       "Transformer-M10": "-1", "Transformer-M11": "0"})
    sym.find(".//CIITPinConnectorComp").set("ptCenterX", "18")
    _wire("w1", "n1", [(126, 108), (174, 108), (174, 90)], "pd1", "pd2", holder)
    assert (126, 108) in Schematic(root).wired_pin_points(include_instruments=False)


def test_missing_connector_coordinates_is_diagnostic():
    root, _, holder = _circuit_fixture()
    del root.find("./Item[@ID='pd1']/CODPinComp").attrib["CenterX"]
    holder.find("./Item[@ID='s1']//CIITPinConnectorComp").attrib.pop("ptCenterY")
    _wire("w1", "n1", [(126, 90), (174, 90)], "pd1", "pd2", holder)
    assert any("坐标" in w for w in check.check_root(root)["warnings"])


def test_validate_probe_accepts_midpoint_and_singleton_and_rejects_bad_points():
    paths = [[(0.0, 0.0), (100.0, 0.0)], [(50.0, 50.0)]]
    others = [[(0.0, 20.0), (100.0, 20.0)], [(10.0, -5.0), (10.0, 5.0)]]
    assert geometry.validate_probe((50.0, 0.0), paths, others) is None
    assert geometry.validate_probe((50, 50), paths, others) is None

    for bad in ((math.nan, 0), (math.inf, 0), (0, -math.inf), ("nan", 0)):
        with pytest.raises(ValueError):
            geometry.validate_probe(bad, paths, others)
    with pytest.raises(ValueError):
        geometry.validate_probe((10.0, 10.0), paths, others)
    with pytest.raises(ValueError):
        geometry.validate_probe((50.0, 20.0), paths, others)
    with pytest.raises(ValueError):
        geometry.validate_probe((10.0, 0.0), [[(0.0, 0.0), (100.0, 0.0)]],
                                [[(10.0, 0.0), (10.0, 30.0)]])


def test_validate_probe_rejects_malformed_point_shape():
    with pytest.raises(ValueError):
        geometry.validate_probe((1.0, 2.0, 3.0), [[(0, 0), (10, 10)]], [])
