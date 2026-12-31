"""结构模板：空白电路壳、导线、外部引脚、结点、网络、网络名、电压探针。

做法移植自 multisim-mcp tools/extract_native_component_templates.py（MIT）：
从官方示例里各取一个现成对象当模板；空白电路壳用本机 Multisim 通过 COM 新建并保存，
保证文件格式与本机版本一致。
"""
from pathlib import Path

from . import xmlio
from .schematic import iter_object_items, main_diagram

RLC_SAMPLE = "LabVIEW Multisim API Toolkit/RLC Values/RLC Values.ms14"
PROBE_SAMPLE = "Analog/SpeechFilter.ms14"
SIMSTATE_SAMPLE = "Non-InvertingOpAmp.ms14"     # 取它的仿真设置（含交互式仿真结束时间 TSTOP）


def _first(root, cls, pred):
    for item in iter_object_items(root, cls):
        if pred(item[0]):
            return xmlio.deepcopy(item)
    raise ValueError(f"示例里找不到 {cls} 结构模板")


def _wire(modifier):
    def pred(w):
        m = w.find("./ElectricalObject/ModifierInfo/Element")
        return m is not None and m.get("NetModifier") == modifier
    return pred


def _pin(mobility, connect_class, minimum=1):
    def pred(p):
        conns = p.findall("./ConnectList/Item")
        return (p.get("Mobility") == mobility and len(conns) >= minimum
                and all(c.get("Class") == connect_class for c in conns))
    return pred


def shell_from_blank(blank: Path) -> "xmlio.ET.Element":
    """清空空白电路里的容器，得到电路壳。无主图的输入静默跳过（本机新建的空白电路一定有主图）。"""
    root = xmlio.load(blank)
    try:
        main = main_diagram(root)
    except ValueError:
        pass
    else:
        for name in ("Objects", "ReferencedComponents"):
            if main.composite.find(name) is not None:
                xmlio.clear(main.composite.find(name))
        for child in list(main.elements):
            if child is not main.circuit_item:
                main.elements.remove(child)
        for name in ("Nodes", "Components", "ProbeExts"):
            node = main.circuit_item.find(f"./CiCircuit/{name}")
            if node is not None:
                xmlio.clear(node)
    for tag in ("InstrumentsData", "CIRToInfoMap", "RefDesPrefixUsageMap", "TriggerSet"):
        for node in root.iter(tag):
            xmlio.clear(node)
    return root


def extract(samples: Path, out: Path, blank: Path | None = None) -> list[str]:
    out.mkdir(parents=True, exist_ok=True)
    rlc = xmlio.load(samples / RLC_SAMPLE)
    templates = {
        "node_v0.xml": _first(rlc, "CiNode", lambda n: n.get("LocalName") == "&ASC0"),
        "node_named.xml": _first(rlc, "CiNode", lambda n: n.get("LocalName") not in (None, "", "&ASC0")),
        "nodetext.xml": _first(rlc, "CODNodeTextComp", lambda n: True),
        "wire.xml": _first(rlc, "CIITLinkComp", _wire("&ASCNI_EWB_NET_AUTONAMED")),
        "wire_named.xml": _first(rlc, "CIITLinkComp", _wire("&ASCNI_EWB_NET_NAME")),
        "extpin.xml": _first(rlc, "CODPinComp", _pin("1", "CIITPinConnectorComp")),
        "junction_member.xml": _first(rlc, "CODPinComp", _pin("1", "CODPinComp")),
        "junction_owner.xml": _first(rlc, "CODPinComp", _pin("0", "CODPinComp", 2)),
    }
    probe_root = xmlio.load(samples / PROBE_SAMPLE)
    element = next(i for i in probe_root.iter("Item") if i.find("CiProbeExtComp") is not None)
    symbol = next(i for i in probe_root.iter("Item") if i.find("CIITProbeExtComponent") is not None
                  and i.find("CIITProbeExtComponent").get("CiProbeExtComp") == element.get("CiID"))
    package = symbol.find("CIITProbeExtComponent").get("FileDataPackageID")
    state = next(n for n in probe_root.iter("CSourceSymbolCollectNode") if n.get("CompLongName") == package)
    templates.update({"probe_element.xml": xmlio.deepcopy(element), "probe_symbol.xml": xmlio.deepcopy(symbol),
                      "probe_instrument.xml": xmlio.deepcopy(state)})
    if blank is not None:
        templates["shell.xml"] = shell_from_blank(blank)
    for name, element in templates.items():
        xmlio.write(out / name, xmlio.to_text(element))
    state = next(xmlio.load(samples / SIMSTATE_SAMPLE).iter("CIITDiagram")).get("SimState")
    xmlio.write(out / "simstate.txt", state)
    return sorted(templates) + ["simstate.txt"]
