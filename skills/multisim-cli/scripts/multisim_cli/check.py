"""不依赖 Multisim 的自检：读 .ms14，还原导线连通关系并与电气网络对比，检查布局问题。

- 连通性：导线、结点、元件引脚按图形连接关系合并成组，每组应当恰好对应一个电气网络
  （替代 multisim-mcp 里会让 COM 崩溃的 ReportNetlist 校验）。
- 布局：元件互相重叠、导线穿过元件、不同网络的导线交叉、元件超出图纸。
"""
import re

from . import symbol, xmlio
from .schematic import identity
from .topology import Circuit


def _ref_key(text: str):
    """R2 < R10、U1.2 < U1.10 的自然排序键。"""
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", text)]


def check_file(path, expected: dict[str, set[str]] | None = None) -> dict:
    return check_root(xmlio.load(path), expected)


def check_root(root, expected: dict[str, set[str]] | None = None) -> dict:
    """检查已经解析的电路根元素；check_file 之外再解码一次只会浪费生成后自检的时间。"""
    c = Circuit(root)
    problems, warnings = c.connectivity_problems(), []
    nets = c.electrical_nets()
    for net, members in nets.items():
        if len(members) == 1:
            warnings.append(f"网络 {net} 只有一个连接点 {sorted(members)[0]}")
    if expected:
        for net, want in expected.items():
            have = nets.get(net.lower(), set())
            if want != have:
                problems.append(f"网络 {net} 应连接 {sorted(want)}，文件里是 {sorted(have)}")

    diagram = next(root.iter("CIITDiagram"), None)
    if diagram is None:
        raise ValueError("文件里没有电路图（CIITDiagram）")
    width = float(diagram.get("PageWidth", "11")) * 96
    height = float(diagram.get("PageHeight", "8.5")) * 96
    boxes = {}
    for sym in c.symbols.values():
        comp = c.comps.get(sym[0].get("CiComponent"))
        if comp is None:
            continue
        box = symbol.bbox(sym)
        if box is None:
            continue
        name = xmlio.unasc(comp[0].get("LocalName"))
        if name == "0":
            name = f"接地@{box[0]:.0f},{box[1]:.0f}"
        boxes[name] = box
        if box[0] < 0 or box[1] < 0 or box[2] > width or box[3] > height:
            warnings.append(f"{name} 超出图纸（{box[0]:.0f},{box[1]:.0f} – {box[2]:.0f},{box[3]:.0f}，图纸 {width:.0f}×{height:.0f}）")
    names = sorted(boxes)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            ax0, ay0, ax1, ay1 = boxes[a]
            bx0, by0, bx1, by1 = boxes[b]
            if min(ax1, bx1) - max(ax0, bx0) > 4 and min(ay1, by1) - max(ay0, by0) > 4:
                warnings.append(f"{a} 与 {b} 重叠")
    segs = []
    for w in c.wires.values():
        net = c.node_names.get(w[0].get("Node"), "?")
        pts = [(float(p.get("X")), float(p.get("Y"))) for p in w[0].find("Points")]
        segs.extend((net, a, b) for a, b in zip(pts, pts[1:]))
    crossings = 0
    for i, (na, a, b) in enumerate(segs):
        for nb, p, q in segs[i + 1:]:
            if na != nb and _cross(a, b, p, q):
                crossings += 1
    through = set()
    for net, a, b in segs:
        for name, (x0, y0, x1, y1) in boxes.items():
            if _seg_in_box(a, b, (x0 + 6, y0 + 6, x1 - 6, y1 - 6)):
                through.add((net, name))
    for net, name in sorted(through):
        warnings.append(f"网络 {net} 的导线穿过 {name}")
    if crossings:
        warnings.append(f"不同网络的导线交叉 {crossings} 处")
    return {"ok": not problems, "problems": problems, "warnings": warnings, "crossings": crossings,
            "nets": {k: sorted(v, key=_ref_key) for k, v in nets.items()}}


def _cross(a, b, p, q):
    """一横一竖两线段在内部相交（端点相碰不算）。"""
    if (a[1] == b[1]) == (p[1] == q[1]):
        return False
    (h1, h2), (v1, v2) = ((a, b), (p, q)) if a[1] == b[1] else ((p, q), (a, b))
    x, y = v1[0], h1[1]
    return (min(h1[0], h2[0]) < x < max(h1[0], h2[0])) and (min(v1[1], v2[1]) < y < max(v1[1], v2[1]))


def _seg_in_box(a, b, box):
    x0, y0, x1, y1 = box
    if x1 <= x0 or y1 <= y0:
        return False
    if a[1] == b[1]:
        return y0 < a[1] < y1 and max(min(a[0], b[0]), x0) < min(max(a[0], b[0]), x1)
    if a[0] == b[0]:
        return x0 < a[0] < x1 and max(min(a[1], b[1]), y0) < min(max(a[1], b[1]), y1)
    return False


def inspect(path) -> dict:
    """读出电路内容：元件（位号、型号、数值）、网络、仪器面板设置。"""
    root = xmlio.load(path)
    c = Circuit(root)
    comps, grounds = [], []
    for it in c.comps.values():
        comp = it[0]
        ident = identity(comp)
        name = xmlio.unasc(comp.get("LocalName"))
        if ident is None:
            continue
        sym = c.symbol_item_for(it)
        box = symbol.bbox(sym) if sym is not None else None
        pos = [round((box[0] + box[2]) / 2, 1), round((box[1] + box[3]) / 2, 1)] if box else None
        if name == "0":                              # 接地符号的位号就是 0；layout["GND"] 要的是引脚落点
            pins = symbol.pin_info(sym) if sym is not None else {}
            if pins:
                p = next(iter(pins.values()))
                grounds.append([round(float(sym[0].get("Transformer-M20") or 0) + p["x"], 1),
                                round(float(sym[0].get("Transformer-M21") or 0) + p["y"], 1)])
            elif pos:
                grounds.append(pos)
            continue
        plist = comp.find(".//CiaParamList")
        value = None
        if plist is not None and ident[0] in ("RESISTOR_VIRTUAL", "CAPACITOR_VIRTUAL", "INDUCTOR_VIRTUAL", "DC_POWER"):
            params = plist.findall("./parameters/Item")
            value = xmlio.unasc(params[1].get("Value")) if len(params) > 1 else None
        item = {"refdes": name, "part": ident[0], "family": ident[1], "value": value}
        if pos:                                      # 近似引脚中心，可直接写进 spec 的 layout
            item["pos"] = pos
        comps.append(item)
    instruments = {}
    for node in root.iter("CSourceSymbolCollectNode"):
        long_name = xmlio.unasc(node.get("CompLongName") or "")
        if "#" not in long_name:
            continue
        settings = {}
        for el in node.iter("Element"):
            data = el.find("CDataElement")
            if data is not None and data.get("Data") not in (None, ""):
                settings[xmlio.unasc(el.get("Key"))] = data.get("Data")
        instruments[long_name.split("#")[0]] = settings
    return {"components": sorted(comps, key=lambda d: _ref_key(d["refdes"])),
            "grounds": sorted(grounds),
            "nets": {k: sorted(v, key=_ref_key) for k, v in c.electrical_nets().items()},
            "instruments": instruments}
