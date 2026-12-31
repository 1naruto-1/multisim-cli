"""仿真取数：直接对 .ms14 做 Multisim 自己的分析，或者运行任意 SPICE 文本。

对 .ms14：复制一份、在要测的网络上放电压探针（探针 = Multisim 的输出变量），
再通过 COM 做直流工作点 / 交流扫描 / 瞬态分析。网表由 Multisim 自己生成，任何元件都能算。
探针做法移植自 multisim-mcp schematic_builder._add_probes（MIT）。
"""
import cmath
import csv
import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from . import com, xmlio
from .analysis import _interp_log, _unwrap, ac_samples, ac_summary, tran_summary
from .parts import Library
from .schematic import Schematic, main_diagram
from .workspace import Workspace


def _blocked(point, paths):
    """True 若该点在外网络导线上，或贴近到会被 Multisim 吸附的平行导线段。

    Multisim 重开文件时能把空隙 ≤8 的平行外网络导线吸到内部探针上（上游 ecf79141 同修复）。
    """
    px, py = point
    for path in paths:
        for (sx, sy), (ex, ey) in zip(path, path[1:]):
            if abs((px - sx) * (ey - sy) - (py - sy) * (ex - sx)) <= 1e-6:
                if min(sx, ex) - 1e-6 <= px <= max(sx, ex) + 1e-6 and min(sy, ey) - 1e-6 <= py <= max(sy, ey) + 1e-6:
                    return True
            if sx == ex and min(sy, ey) - 1e-6 <= py <= max(sy, ey) + 1e-6 and abs(px - sx) <= 8.0:
                return True
            if sy == ey and min(sx, ex) - 1e-6 <= px <= max(sx, ex) + 1e-6 and abs(py - sy) <= 8.0:
                return True
    return False


def _probe_point(paths, others, pins):
    """探针放在元件引脚处的导线端点上。

    Multisim 14 会丢掉放在结点、仪器端子上的探针，也会丢掉放在接电容/电感导线中段的探针。
    没有端点可用时只取最长的内部段——较短的替代段仍可能被吸过空隙（上游 6ef6cddf 同修复）。
    """
    ends = [q for p in paths for q in (p[0], p[-1]) if q in pins and not _blocked(q, others)]
    if ends:
        return max(ends, key=lambda q: (q[0], -q[1]))
    cands = []
    for path in paths:
        for a, b in zip(path, path[1:]):
            length = abs(a[0] - b[0]) + abs(a[1] - b[1])
            if length >= 24:
                cands.append((length, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2))
    if cands:
        longest = max(cands)
        if not _blocked(longest[1:], others):
            return longest[1:]
    return None


def add_probes(root, nets, lib: Library, ms14_path: str) -> dict:
    """在指定网络上放电压探针，返回 {网络: 输出变量名}。"""
    sch = Schematic(root)
    wires = sch.wire_paths()
    pins = sch.wired_pin_points(include_instruments=False)
    main = main_diagram(root)
    circuit_item = main.circuit_item
    objects = main.composite.find("Objects")
    elements = main.elements
    probe_exts = circuit_item[0].find("ProbeExts")
    data = xmlio.find_tag(root, "InstrumentsData")
    container = xmlio.find_tag(root, "RefDesInfoContainer")
    cir_map = container.find("CIRToInfoMap")
    prefix_map = xmlio.find_tag(root, "RefDesPrefixUsageMap")
    triggers = xmlio.find_tag(root, "TotalProbeTriggers")
    trigger_set = triggers.find("TriggerSet")
    if trigger_set is None:
        trigger_set = ET.SubElement(triggers, "TriggerSet")
    circuit_name = Path(ms14_path).stem
    tree_instance = container.get("CIR") or f"&ASC#1/{circuit_name}:"
    ids = xmlio.IdAllocator(950_000_000)
    next_id = int(triggers.get("NextProbeID") or 1)
    outputs = {}
    for index, net in enumerate(nets, start=1):
        net = net.lower()
        if net not in wires:
            raise ValueError(f"网络 {net!r} 上没有导线，无法放探针；现有网络 {sorted(wires)}")
        point = _probe_point(wires[net], [p for n, ps in wires.items() if n != net for p in ps], pins)
        if point is None:
            raise ValueError(f"网络 {net!r} 上找不到放探针的位置")
        refdes = f"PR{index}"
        element = lib.struct("probe_element.xml")
        symbol = lib.struct("probe_symbol.xml")
        state = lib.struct("probe_instrument.xml")
        xmlio.remap([element, symbol], ids)
        el, sy = element[0], symbol[0]
        el.set("LocalName", xmlio.asc(refdes))
        el.set("SymCompID", symbol.get("ID"))
        el.set("Circuit", circuit_item.get("CiID"))
        sy.set("CiProbeExtComp", element.get("CiID"))
        sy.set("Transformer-M20", f"{point[0]:g}")
        sy.set("Transformer-M21", f"{point[1]:g}")
        sy.set("UniqueID", str(next_id))
        sy.set("ShowInfo", "0")
        sy.set("Hidden", "0")
        package = f"&ASCX_MSCLI_{symbol.get('ID')}"
        sy.set("FileDataPackageID", package)
        state.set("CompLongName", package)
        for node in list(symbol.iter()) + list(state.iter()):
            if node.get("Key") == "&ASCNI_EWB_COMPHANDLE_EXT" and node.find("CDataElement") is not None:
                node.find("CDataElement").set("Data", symbol.get("ID"))
        objects.append(symbol)
        elements.append(element)
        probe_exts.append(ET.Element("Item", {"CiID": element.get("CiID")}))
        data.append(state)
        text = f"&ASC!0!0!0{refdes}!0{ms14_path}!01!0{circuit_name}!0"
        item = ET.SubElement(cir_map, "CIRToInfoMapItem", {"CIRKey": xmlio.asc(refdes)})
        info = ET.SubElement(item, "RefDesInfo", {"Class": "CIITHierRefDesInfo", "IRPrefix": "&ASCOutProbe",
                                                  "IRNumber": str(-1 if index == 1 else index - 1), "Locked": "0",
                                                  "IRSection": "", "IRSectionID": "0", "SpiceTemplate": ""})
        rd = ET.SubElement(info, "RefDesInfoData", {
            "Class": "CIITHierRefDes", "RefDesBufSize": "260", "RefDesStrSize": str(len(text)), "RefDesCount": "2",
            "RefDes": text, "SectionBufSize": "0", "SectionStrSize": "0", "Section": "&ASC(null)",
            "Prefix": "&ASCPR", "Number": str(index)})
        ET.SubElement(rd, "RefDesData")
        for tag in ("PinOrderCIR", "PinOrderIR", "PinNumbersCIR", "PinNumbersIR", "SharedPins"):
            ET.SubElement(info, tag)
        trig = ET.SubElement(trigger_set, "InstProbeTriggers", {"TreeInstance": tree_instance, "ProbeID": str(next_id)})
        pt = ET.SubElement(ET.SubElement(trig, "Triggers"), "ProbeTriggers", {"Class": "&ASCCProbeTriggers", "NumTriggers": "0"})
        ET.SubElement(pt, "Triggers")
        next_id += 1
        outputs[net] = f"V(OutProbe{'' if index == 1 else index - 1})"
    triggers.set("NextProbeID", str(next_id))
    usage = ET.SubElement(prefix_map, "RefDesPrefixUsage", {"RefDes": "&ASCOUTPROBE", "Class": "CIITRefDesPrefixUsage",
                                                            "Prefix": "&ASCOutProbe", "NextNumber": str(len(nets))})
    inner = ET.SubElement(usage, "RefDesPrefixUsage")
    for k in range(len(nets)):
        ET.SubElement(inner, "NumbersUsedVTwo", {"NumberUsed": str(k)})
    ET.SubElement(usage, "MultisectionUsage")
    return outputs


def probe_nets(root, nets):
    """要放探针的网络（小写、去重、不含地）：为空时取图上有导线的全部网络；返回 (网络, 警告)。"""
    if nets:
        warn = ["网络 0 是地，探针跳过（恒为 0 V）"] if "0" in nets else []
        return [n for n in dict.fromkeys(n.lower() for n in nets) if n != "0"], warn
    wires = Schematic(root).wire_paths()
    return [n for n in sorted(wires) if n != "0"], []


def run(ms14: str, nets: list, op=False, ac=None, tran=None, ac_out=None, ac_in=None, at=(), csv_dir=None,
        lib: Library | None = None, timeout: float | None = None) -> dict:
    """ac = (起始频率, 终止频率, 每十倍频点数)；tran = (时长, 采样率或 None)；nets 为空时测全部网络。"""
    lib = lib or Library()
    if not re.fullmatch(r"[A-Za-z0-9_\-]+", Path(ms14).stem):
        raise ValueError("电路文件名只能含英文、数字、下划线、短横线（探针靠文件名匹配）")
    root = xmlio.load(ms14)
    requested = list(nets) + [n for n in (ac_out, ac_in) if n]
    nets, warnings = probe_nets(root, requested)
    if not nets:
        raise ValueError("指定的网络都不可探测" if requested else "图上没有连着导线的网络")
    with Workspace("probe") as work:
        probe_file = work.path / Path(ms14).name
        outputs = add_probes(root, nets, lib, str(probe_file))
        xmlio.save(root, probe_file)
        analyses = []
        if op:
            analyses.append({"type": "op"})
        if ac:
            analyses.append({"type": "ac", "start": ac[0], "stop": ac[1], "points": ac[2]})
        if tran:
            analyses.append({"type": "tran", "time": tran[0], "rate": tran[1]})
        for analysis in analyses:
            analysis["outputs"] = list(outputs.values())
        job = {"op": "analyze", "ms14": str(probe_file), "analyses": analyses}
        raw = com.call(job, timeout=timeout or 300)
    by_output = {v: k for k, v in outputs.items()}
    result = {"outputs": outputs}
    for a in raw["results"]:
        if a["missing"]:
            warnings.append(f"{a['type']} 分析没拿到 {a['missing']}：{a['last_error']}")
        data = {by_output[k]: rows for k, rows in a["data"].items() if k not in a["missing"]}
        need = {"op": 1, "ac": 3}.get(a["type"], 2)
        empty = [n for n, rows in data.items() if len(rows) < need or not rows[-1]]
        if empty:
            warnings.append(f"{a['type']} 分析没返回 {empty} 的数据")
        data = {n: r for n, r in data.items() if len(r) >= need and r[-1]}
        if a["type"] == "op":
            result["op"] = {net: rows[-1][0] for net, rows in data.items()}
        elif a["type"] == "ac":
            result["ac"] = _ac_result(data, ac_out, ac_in, at, csv_dir, warnings)
        elif a["type"] == "tran":
            result["tran"] = {net: tran_summary(rows[0], rows[1]) for net, rows in data.items()}
            if csv_dir and data:
                t = next(iter(data.values()))[0]
                if any(rows[0] != t for rows in data.values()):
                    raise ValueError("瞬态分析各网络的时间轴不一致，无法合并导出")
                _write_csv(Path(csv_dir) / "tran.csv", ["time"] + list(data),
                           [[t[k]] + [data[n][1][k] for n in data] for k in range(len(t))])
    if warnings:
        result["warnings"] = warnings
    return result


def _ac_result(data, ac_out, ac_in, at, csv_dir, warnings):
    for role, name in (("输出", ac_out), ("输入", ac_in)):
        if name and name.lower() not in data:
            raise ValueError(f"交流分析缺少{role}网络 {name!r} 的探针数据，无法计算读数")
    if not data:
        raise ValueError("交流分析没有返回任何有效探针数据")
    freq, traces = ac_samples(data)
    out = {"points": len(freq)}
    if not ac_out:
        warnings.append("交流分析要读数请指定输出网络（sim --ac 10,100k --out vout [--in vin] [--at 1k]）")
    else:
        values = traces[ac_out.lower()]
        out["kind"] = "transfer" if ac_in else "voltage"
        if ac_in:
            inputs = traces[ac_in.lower()]
            if any(v == 0 for v in inputs):
                raise ValueError(f"输入网络 {ac_in!r} 在扫频中有零电压，无法计算传递函数；检查信号源 AC 幅值")
            values = [v / u for v, u in zip(values, inputs)]
        if any(values):
            out.update(ac_summary(freq, values, at))
        else:
            warnings.append("交流输出全为 0，未计算幅频指标：检查信号源是否带交流幅值（例如 AC 1）")
    if csv_dir:
        _write_csv(Path(csv_dir) / "ac.csv", ["freq"] + [f"{n}_{p}" for n in traces for p in ("mag", "phase_deg")],
                   [[f] + [x for v in values for x in (abs(v), math.degrees(cmath.phase(v)))]
                    for f, *values in zip(freq, *traces.values())])
    return out


def _write_csv(path: Path, header, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def spice(netlist_text: str, commands: list, timeout: float = 120) -> dict:
    """任意 SPICE 文本交给 Multisim 的命令行仿真引擎（DoCommandLine）。timeout 是引擎等待秒数。"""
    with Workspace("spice") as work:
        res = com.call({"op": "spice", "netlist": netlist_text, "commands": commands, "work": str(work.path),
                        "timeout": timeout}, timeout=timeout + 60)
        res["log"] = xmlio.decode_uc(res["log"])[-4000:]
        if res.get("raw"):
            res["vectors"] = read_raw(res["raw"])
            work.keep = True
        return res


def read_raw(path) -> dict:
    """读 ASCII SPICE raw 文件：{变量名: [值...]}，复数值返回 complex。"""
    lines = Path(path).read_text(encoding="utf-8", errors="ignore").splitlines()
    try:
        i = next(k for k, line in enumerate(lines) if line.startswith("Variables:")) + 1
    except StopIteration:
        raise ValueError(f"{path} 里没有 Variables 段（不是 ASCII 格式的 SPICE raw 文件）")
    names = []
    while not lines[i].startswith("Values:"):
        fields = lines[i].split()               # 变量行：序号 名称 类型 [显示标签]，取名称
        names.append(fields[1] if len(fields) > 1 else fields[0])
        i += 1
    values = []
    for line in lines[i + 1:]:
        tok = line.split()
        if not tok:
            continue
        v = tok[-1]
        if "," in v:
            re_, im = v.split(",")
            values.append(complex(float(re_), float(im)))
        else:
            values.append(float(v))
    n = len(names)
    return {name.lower(): values[k::n] for k, name in enumerate(names)}
