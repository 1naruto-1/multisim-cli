"""不依赖 Multisim 的自检：读 .ms14，还原导线连通关系并与电气网络对比，检查布局问题。

- 连通性：导线、结点、元件引脚按图形连接关系合并成组，每组应当恰好对应一个电气网络
  （替代 multisim-mcp 里会让 COM 崩溃的 ReportNetlist 校验）。
- 布局：元件互相重叠、导线穿过元件、不同网络的导线交叉、元件超出图纸。
"""
import re
from collections import Counter, defaultdict

from . import geometry, symbol, xmlio
from .schematic import identity, main_diagram, transformed_points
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
    try:
        main = main_diagram(root)
    except ValueError:
        main = None
    page = main.diagram if main is not None else diagram
    width = float(page.get("PageWidth", "11")) * 96
    height = float(page.get("PageHeight", "8.5")) * 96
    boxes = {}
    for sym in c.symbols.values():
        if not c.in_main_diagram(sym):
            continue
        comp = c.comps.get(sym[0].get("CiComponent"))
        if comp is None or not c.in_main_diagram(comp):
            continue
        try:
            box = symbol.bbox(sym)
        except (TypeError, ValueError):
            warnings.append(f"符号 {sym.get('ID')} 的坐标无效，未纳入布局检查")
            continue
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
    segs, warnings_geom = _wire_geometry(c)
    warnings.extend(warnings_geom)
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


def _wire_geometry(c):
    """主图导线的自检线段与非致命几何告警；真实样例存在陈旧 CODPin 坐标，故不改 check.ok。"""
    warnings, segs = [], []
    net_segs, end_counts, records = defaultdict(list), defaultdict(Counter), []
    for item in c.main_wire_items():
        el = item[0]
        label = item.get("CiID") or item.get("ID") or "(无键)"
        net = c.node_names.get(el.get("Node"))
        group = net if net is not None else f"__unknown_node_{id(item)}"
        net_label = net if net is not None else "?"
        pts = transformed_points(el)
        if pts is None:
            warnings.append(f"网络 {net_label} 的导线 {label} Points 缺失、为空或坐标非有限数值（未纳入交叉检查）")
            continue
        segments = [(a, b) for a, b in zip(pts, pts[1:])
                    if not geometry.point_near(a, b, geometry.TOLERANCE)]
        if any(abs(a[0] - b[0]) > geometry.TOLERANCE and abs(a[1] - b[1]) > geometry.TOLERANCE
               for a, b in segments):
            warnings.append(f"网络 {net_label} 的导线 {label} 含非正交（对角）线段")
        net_segs[group].extend(segments)
        end_counts[group].update({(round(x, 6), round(y, 6)) for x, y in (pts[0], pts[-1])})
        records.append((label, net_label, group, pts, el.get("Connect1"), el.get("Connect2")))
        segs.extend((net_label, a, b) for a, b in segments)

    symbol_pins = c.symbol_pin_positions()
    for label, net_label, group, pts, c1, c2 in records:
        end_items = [("起点", c1, pts[0]), ("终点", c2, pts[-1])]
        seen = set()
        for end_name, cid, q in end_items:
            key = (round(q[0], 6), round(q[1], 6))
            if key in seen:
                continue
            seen.add(key)
            target = c.items.get(cid) if cid else None
            if target is None or target.get("Class") != "CODPinComp":
                continue
            raw = geometry.finite_point((target[0].get("CenterX"), target[0].get("CenterY")))
            link = target[0].find("ConnectList/Item")
            sym_pos = symbol_pins.get(link.get("ID")) if link is not None else None
            near_pin = ((raw is not None and geometry.point_near(q, raw, geometry.TOLERANCE))
                        or (sym_pos is not None and geometry.point_near(q, sym_pos, 2.0)))
            if near_pin or _at_junction(q, group, net_segs, end_counts, geometry.TOLERANCE):
                continue
            ref = sym_pos if sym_pos is not None else raw
            if ref is None:
                warnings.append(f"网络 {net_label} 的导线 {label} {end_name}连接点缺少有效坐标")
                continue
            warnings.append(f"网络 {net_label} 的导线 {label} {end_name}端点 ({q[0]:g}, {q[1]:g}) "
                            f"偏离所接连接点 ({ref[0]:g}, {ref[1]:g}) 且不在结点处")
    return segs, warnings


def _at_junction(q, group, net_segs, end_counts, tolerance):
    key = (round(q[0], 6), round(q[1], 6))
    if end_counts[group][key] > 1:
        return True
    return any(not (geometry.point_near(q, a, tolerance) or geometry.point_near(q, b, tolerance))
               and geometry.point_on_segment(q, a, b, tolerance)
               for a, b in net_segs[group])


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
        if plist is not None and ident[0] == "POTENTIOMETER_VIRTUAL":
            params = plist.findall("./parameters/Item")
            if len(params) > 5:
                item["value"] = xmlio.unasc(params[5].get("Value"))
            if sym is not None:
                caption = sym.find(".//CIITVariableSymText")
                if caption is not None:
                    item["wiper"] = xmlio.unasc(caption.get("Output"))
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
