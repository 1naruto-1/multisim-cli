"""仿真取数：直接对 .ms14 做 Multisim 自己的分析，或者运行任意 SPICE 文本。

对 .ms14：复制一份、在要测的网络上放电压探针（探针 = Multisim 的输出变量），
再通过 COM 做直流工作点 / 交流扫描 / 瞬态分析。网表由 Multisim 自己生成，任何元件都能算。
探针做法移植自 multisim-mcp schematic_builder._add_probes（MIT）。
"""
import cmath
import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from . import com, plot as plotting, waves, xmlio
from .analysis import _interp_log as _interp_log, _unwrap as _unwrap
from .analysis import ac_samples, ac_summary, requests, tran_summary, validate_results
from .geometry import validate_probe
from .parts import Library
from .raw import read_raw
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
    reserved = {el.get(k) for el in root.iter() for k in xmlio.ID_ATTRS if k in el.attrib}
    ids = xmlio.IdAllocator(950_000_000, reserved=reserved)
    used = [int(x.get("UniqueID") or 0) for x in root.iter("CIITProbeExtComponent")]
    used.extend(int(x.get("ProbeID") or 0) for x in triggers.iter("InstProbeTriggers"))
    next_id = max(int(triggers.get("NextProbeID") or 1), max(used, default=0) + 1)
    if (any(xmlio.unasc(x.get("Prefix")).lower() == "outprobe" for x in prefix_map)
            or any(xmlio.unasc(x.get("IRPrefix")).lower() == "outprobe" for x in container.iter("RefDesInfo"))):
        raise ValueError("工程中已有 OutProbe 前缀，无法保证测量结果对应本次探针，请使用未插入探针的原文件")
    occupied = {xmlio.unasc(p.get("LocalName")).upper() for p in root.iter("CiProbeExtComp")}
    occupied.update(xmlio.unasc(p.get("CIRKey")).upper() for p in cir_map)
    number = 0
    outputs = {}
    for index, net in enumerate(nets, start=1):
        net = net.lower()
        if net not in wires:
            raise ValueError(f"网络 {net!r} 上没有导线，无法放探针；现有网络 {sorted(wires)}")
        others = [p for n, ps in wires.items() if n != net for p in ps]
        point = _probe_point(wires[net], others, pins)
        if point is None:
            raise ValueError(f"网络 {net!r} 上找不到放探针的位置")
        validate_probe(point, wires[net], others)
        number += 1
        while f"PR{number}" in occupied:
            number += 1
        refdes = f"PR{number}"
        element = lib.struct("probe_element.xml")
        symbol = lib.struct("probe_symbol.xml")
        state = lib.struct("probe_instrument.xml")
        xmlio.remap([element, symbol], ids)
        el, sy = element[0], symbol[0]
        el.set("LocalName", xmlio.asc(refdes))
        el.set("SymCompID", symbol.get("ID"))
        el.set("Circuit", circuit_item.get("CiID"))
        sy.set("CiProbeExtComp", element.get("CiID"))
        sy.set("Transformer-M20", str(point[0]))
        sy.set("Transformer-M21", str(point[1]))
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
            "Prefix": "&ASCPR", "Number": str(number)})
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
        lib: Library | None = None, timeout: float | None = None, *, frequency=None, plot=None, max_points=None) -> dict:
    """一次工作副本承载所请求的分析；收齐并核对结果后才导出。"""
    jobs = requests(op, ac, tran, frequency)
    if plot and (len(jobs) != 1 or not (ac or tran) or Path(plot).suffix.lower() != ".svg"):
        raise ValueError("--plot 需要单独的 --ac 扫频或 --tran 分析和 .svg 路径")
    waves.indices(1, max_points)
    destinations = {job["type"]: Path(csv_dir) / (job["type"] + ".csv") for job in jobs} if csv_dir else {}
    waves.check_targets(ms14, plot, *destinations.values())
    if not re.fullmatch(r"[A-Za-z0-9_\-]+", Path(ms14).stem):
        raise ValueError("电路文件名只能含英文、数字、下划线、短横线（探针靠文件名匹配）")
    root = xmlio.load(ms14)
    requested = list(nets) + [n for n in (ac_out, ac_in) if n]
    nets, warnings = probe_nets(root, requested)
    if not nets:
        raise ValueError("指定的网络都不可探测" if requested else "图上没有连着导线的网络")
    if plot:
        plotting.validate_channels(1 if ac_out else len(nets))
    with Workspace("probe") as work:
        probe_file = work.path / Path(ms14).name
        outputs = add_probes(root, nets, lib or Library(), str(probe_file))
        xmlio.save(root, probe_file)
        for job in jobs:
            job["outputs"] = list(outputs.values())
        response = com.call({"op": "analyze", "ms14": str(probe_file), "analyses": jobs}, timeout=timeout or 300)
    checked = validate_results(jobs, response.get("results"), outputs)
    result = {"outputs": outputs}
    tables = {}
    if op:
        result["op"] = {net: rows[-1][0] for net, rows in checked["op"].items()}
        tables["op"] = ("index", [0], {k: [v] for k, v in result["op"].items()})
    if tran:
        traces = checked["tran"]
        result["tran"] = {net: tran_summary(*rows) for net, rows in traces.items()}
        tables["tran"] = ("time", next(iter(traces.values()))[0], {n: r[1] for n, r in traces.items()})
    if "ac" in checked:
        freq, traces = ac_samples(checked["ac"])
        out, plotted = _ac_result(freq, traces, ac_out, ac_in, at, frequency, warnings)
        result["ac"] = out
        if csv_dir:
            fields = {}
            for name, values in traces.items():
                fields[name + "_mag"] = [abs(v) for v in values]
                fields[name + "_phase_deg"] = [math.degrees(cmath.phase(v)) for v in values]
            tables["ac"] = ("freq", freq, fields)
    if plot:
        if ac:
            marks = [("peak", out["peak"]["f"])] if "peak" in out else []
            marks.extend(("-3 dB", p["f"]) for p in out.get("cutoff", []))
            marks.extend(("at", p["f"]) for p in out.get("at", []))
            plotting.plot(plot, "freq", freq, plotted, markers=marks, limit=max_points)
        else:
            plotting.plot(plot, *tables["tran"], limit=max_points)
        result["plot"] = str(plot)
    for kind, path in destinations.items():
        waves.write_csv(path, *tables[kind], max_points)
    if destinations:
        result["csv"] = {kind: str(path) for kind, path in destinations.items()}
    if warnings:
        result["warnings"] = warnings
    return result


def _single_point(f, value):
    gain = abs(value)
    if not math.isfinite(gain):
        raise ValueError("单频交流增益超出数值范围")
    return {"f": f, "gain": gain, "dB": 20 * math.log10(gain) if gain else None,
            "phase_deg": math.degrees(cmath.phase(value)) if gain else None}


def _ac_result(freq, traces, ac_out, ac_in, at, frequency, warnings):
    out = {"points": len(freq)}
    if frequency is not None:
        out["channels"] = {n: _single_point(freq[0], vs[0]) for n, vs in traces.items()}
    if not ac_out and frequency is not None:
        out["kind"] = "voltage"
        return out, traces
    if not ac_out:
        warnings.append("交流分析要读数请指定输出网络（sim --ac 10,100k --out vout [--in vin] [--at 1k]）")
        return out, traces
    values = traces[ac_out.lower()]
    out["kind"] = "transfer" if ac_in else "voltage"
    if ac_in:
        inputs = traces[ac_in.lower()]
        if any(abs(v) <= 1e-12 for v in inputs):
            raise ValueError(f"输入网络 {ac_in!r} 在分析中有零电压或激励过低，无法计算传递函数；检查信号源 AC 幅值")
        values = [v / u for v, u in zip(values, inputs)]
    if frequency is not None:
        out["at"] = [_single_point(freq[0], values[0])]
    elif any(values):
        out.update(ac_summary(freq, values, at))
    else:
        warnings.append("交流输出全为 0，未计算幅频指标：检查信号源是否带交流幅值（例如 AC 1）")
    return out, {f"{ac_out}/{ac_in}" if ac_in else ac_out: values}


def spice(netlist_text: str, commands: list, timeout: float = 120) -> dict:
    """任意 SPICE 文本交给 Multisim 的命令行仿真引擎（DoCommandLine）。timeout 是引擎等待秒数。"""
    with Workspace("spice") as work:
        res = com.call({"op": "spice", "netlist": netlist_text, "commands": commands, "work": str(work.path),
                        "timeout": timeout}, timeout=timeout + 60)
        res["log"] = xmlio.decode_uc(res["log"])[-4000:]
        if not res.get("raw"):
            raise ValueError(f"SPICE 未生成 RAW 数据：{res.get('last_error') or res['log']}")
        res["vectors"] = read_raw(res["raw"])
        work.keep = True
        return res
