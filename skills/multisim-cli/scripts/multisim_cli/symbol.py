"""符号几何：引脚坐标/方向、旋转与标签摆正、图形外接矩形、网格对齐。

这里算的坐标都是"符号内部"坐标（已含符号自身的旋转矩阵、不含元件平移），
平移由 builder 放置时叠加；builder 和 check 共用这一份，避免两处各算一遍。
"""
import math

from . import xmlio

GRID = 9
MATRICES = {0: (1, 0, 0, 1), 90: (0, 1, -1, 0), 180: (-1, 0, 0, -1), 270: (0, -1, 1, 0)}


def pin_info(sym_item) -> dict:
    """{端口ID: 引脚中心（已含符号旋转、不含平移）、引出方向、连接器ID}（移植自 multisim-mcp）。"""
    sym = sym_item[0]
    info = {}
    for pin_item in sym_item.findall("./CIITSymbolComp/Objects/Item[@Class='CIITPinSymbolComp']"):
        pin = pin_item[0]
        conn_item = pin_item.find("./CIITPinSymbolComp/Objects/Item[@Class='CIITPinConnectorComp']")
        conn = conn_item[0]
        px, py = xmlio.transform(conn, float(conn.get("ptCenterX")), float(conn.get("ptCenterY")))
        px, py = xmlio.transform(pin, px, py)
        px, py = xmlio.transform(sym, px, py, translation=False)
        px = round(px / GRID) * GRID if abs(px - round(px / GRID) * GRID) < .001 else px
        py = round(py / GRID) * GRID if abs(py - round(py / GRID) * GRID) < .001 else py
        direction = None
        for lead in pin.findall("./Objects/Item/CODLineComp"):
            ends = []
            for n in (0, 1):
                lx, ly = xmlio.transform(lead, float(lead.get(f"pt{n}X")), float(lead.get(f"pt{n}Y")))
                lx, ly = xmlio.transform(pin, lx, ly)
                ends.append(xmlio.transform(sym, lx, ly, translation=False))
            for anchor, inside in (ends, ends[::-1]):
                if abs(anchor[0] - px) < .01 and abs(anchor[1] - py) < .01:
                    vx, vy = px - inside[0], py - inside[1]
                    if abs(vx) > .01 and abs(vy) < .01:
                        direction = (1 if vx > 0 else -1, 0)
                    elif abs(vy) > .01 and abs(vx) < .01:
                        direction = (0, 1 if vy > 0 else -1)
        info[pin.get("PortID")] = {"x": px, "y": py, "direction": direction, "connector": conn_item.get("ID")}
    return info


def rotate(sym_item, angle: int, relabel=False):
    """设置符号旋转矩阵，并把标签摆正（文字保持水平）。

    旋转过的符号总是重摆标签；relabel=True 时 0° 也重摆（两端元件统一成上名下值，
    不用样例里五花八门的原始位置）。
    """
    if angle not in MATRICES:
        raise ValueError(f"旋转角度只能是 0/90/180/270，收到 {angle}")
    sym = sym_item[0]
    a, b, c, d = MATRICES[angle]
    for key, v in zip(("M00", "M01", "M10", "M11"), (a, b, c, d)):
        sym.set("Transformer-" + key, str(v))
    if angle == 0 and not relabel:
        return
    pins = pin_info(sym_item)
    if not pins:
        return
    xs, ys = [p["x"] for p in pins.values()], [p["y"] for p in pins.values()]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    if max(ys) - min(ys) > max(xs) - min(xs):   # 竖放：标签放右侧、左对齐
        offsets, align = {"CIITSymTextCompName": (18, -9), "CIITSymTextCompValue": (18, 9)}, "0"
    else:                                         # 横放：名字在上、数值在下，居中
        offsets, align = {"CIITSymTextCompName": (0, -24), "CIITSymTextCompValue": (0, 15)}, "1"
    for tag, (ox, oy) in offsets.items():
        label = sym.find("./Objects/Item/" + tag)
        if label is None:
            continue
        px, py = cx + ox, cy + oy
        for key, v in {"M00": a, "M01": c, "M10": b, "M11": d, "M20": a * px + b * py, "M21": c * px + d * py}.items():
            label.set("Transformer-" + key, f"{v:g}")
        label.set("HorizontalAlign", align)


def label_boxes(sym_item, refdes):
    """元件名和数值标签在图纸上占的矩形（按字号估算），布线时当作障碍。"""
    sym = sym_item[0]
    out = []
    for tag in ("CIITSymTextCompName", "CIITSymTextCompValue"):
        label = sym.find("./Objects/Item/" + tag)
        lines = xmlio.text(label.get("Output") or "").strip().splitlines() if label is not None else []
        if not any(line.strip() for line in lines) or label.get("Hidden") == "1":
            continue
        x, y = xmlio.transform(sym, *xmlio.transform(label, 0, 0))
        size = abs(float(label.get("Font-Height") or 13))
        size = size if size > 9 else 16                      # 正值字号按点数给出，约 16 像素
        w, h = max(len(line.rstrip()) for line in lines) * size * 0.6, len(lines) * size * 1.15
        if label.get("HorizontalAlign") == "1":
            x -= w / 2
        # 向外取整到网格，绕开标签的导线也落在网格上
        gx0, gy0 = math.floor((x - 2) / GRID) * GRID, math.floor((y - 2) / GRID) * GRID
        gx1, gy1 = math.ceil((x + w + 2) / GRID) * GRID, math.ceil((y + h + 2) / GRID) * GRID
        out.append({"refdes": f"{refdes}:{tag}", "owner": refdes, "x": gx0, "y": gy0, "width": gx1 - gx0, "height": gy1 - gy0})
    return out


def horizontal(sym_item) -> bool:
    """两端元件的原始符号是否横放（电阻电容电感二极管）；电源类原本就是竖放的。"""
    pins = list(pin_info(sym_item).values())
    return len(pins) == 2 and abs(pins[0]["y"] - pins[1]["y"]) < 1


def base_angle(sym_item, ports, pin_order) -> int:
    """两端元件统一成 0° 时第一个节点在左（电容等原生符号的 1 号端在右边，要先转 180°）。"""
    if len(pin_order) != 2:
        return 0
    pins = pin_info(sym_item)
    name_of = {p.get("CiID"): xmlio.unasc(p[0].get("LocalName")) for p in ports}
    at = {name_of.get(pid): p for pid, p in pins.items()}
    a, b = at.get(pin_order[0]), at.get(pin_order[1])
    if a and b and abs(a["y"] - b["y"]) < 1 and a["x"] > b["x"]:
        return 180
    return 0


def snap(value: float) -> float:
    return round(value / GRID) * GRID


def snap_pin(t: float, pin: float) -> float:
    """微调平移量 t，使 t + pin 落在网格上。"""
    rem = (t + pin) % GRID
    return t - rem + (GRID if rem > GRID / 2 else 0)


def bbox(sym_item):
    """符号图形（线、框、圆弧、图片，不含文字）在图纸上的外接矩形 (x0, y0, x1, y1)。"""
    xs, ys = [], []

    def walk(el, chain):
        if el.tag == "HiddenPins" or el.get("Hidden") == "1":      # 隐藏的电源脚不画出来
            return
        if el.get("Transformer-M00") is not None:
            chain = [el] + chain
        tag = el.tag
        pts = []
        if not tag.startswith("CIITSymText") and not tag.startswith("CIITPinSymText"):
            if el.get("pt0X") is not None and el.get("pt1X") is not None:
                pts = [(float(el.get("pt0X")), float(el.get("pt0Y"))), (float(el.get("pt1X")), float(el.get("pt1Y")))]
            elif el.get("ptCenterX") is not None:
                pts = [(float(el.get("ptCenterX")), float(el.get("ptCenterY")))]
        for x, y in pts:
            for t in chain:
                x, y = xmlio.transform(t, x, y)
            xs.append(x)
            ys.append(y)
        for child in el:
            walk(child, chain)

    walk(sym_item[0], [])
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)
