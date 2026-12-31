"""独立工程串行实验。保留只增不改的执行记录；不从未确认的派发自动续跑。"""
import hashlib
import itertools
import json
import math
import os
import re
from pathlib import Path

from . import builder, netlist, sim, verify, xmlio
from .exports import text_output
from .options import load_request, numbers, options
from .schematic import Schematic, identity, main_diagram
from .waves import write_csv

_PASSIVE = {"RESISTOR_VIRTUAL": "R", "CAPACITOR_VIRTUAL": "C", "INDUCTOR_VIRTUAL": "L"}


def _source(path):
    path = Path(path).resolve(strict=True)
    if (not path.is_file() or path.suffix.lower() != ".ms14"
            or not re.fullmatch(r"[a-zA-Z0-9_-]+", path.stem) or not 0 < path.stat().st_size <= 64 * 1024**2):
        raise ValueError(f"需要非空、文件名合法且 ≤64 MiB 的 .ms14：{path}")
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


def _components(root, refs):
    doc = Schematic(root)
    items = [item for item in main_diagram(root).elements if item.get("Class") == "CiComponent"]
    for ref in refs:
        matches = [item for item in items if xmlio.unasc(item[0].get("LocalName")).upper() == ref]
        if len(matches) != 1:
            raise ValueError(f"主图中没有唯一的元件 {ref}")
        item = matches[0]
        comp = item[0]
        kind = _PASSIVE.get((identity(comp) or ("",))[0])
        doubles = comp.findall(".//CiaParamList/doubles/Item")
        if not kind or len(doubles) < 2:
            raise ValueError(f"{ref} 只支持扫描原生虚拟电阻、电容和电感")
        value = float(doubles[1].get("Value", "nan"))
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{ref} 原始值不是有限正数")
        yield ref, value, kind, comp, doc.symbol_item_for(item)


def _values(root, refs):
    return {ref: value for ref, value, *_ in _components(root, refs)}


def _patch(path, settings):
    root = xmlio.load(path)
    for ref, _, kind, comp, sym in _components(root, settings):
        value = settings[ref]
        inst = netlist.Instance(ref, "", value=str(value))
        label = builder.apply_value(inst, comp, kind)
        if sym is not None:
            node = sym[0].find("./Objects/Item/CIITSymTextCompValue")
            if node is not None:
                node.set("Output", label)
    xmlio.save(root, path)
    if _values(xmlio.load(path), settings) != settings:
        raise ValueError("参数副本回读不一致，取消仿真")


def _write(path, data):
    with text_output(path) as f:
        json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)


def _metrics(result):
    data = result.get("measurements", result)
    fields = {f"op.{name}": v for name, v in data.get("op", {}).items()}
    for name, values in data.get("tran", {}).items():
        fields.update({f"tran.{name}.{key}": v for key, v in values.items()})
    ac = data.get("ac", {})
    for name, channel in ac.get("channels", {}).items():
        for key in ("gain", "phase_deg"):
            fields[f"ac.{name}.{key}"] = channel.get(key)
    if "peak" in ac:
        fields.update({f"peak.{key}": v for key, v in ac["peak"].items()})
    for i, point in enumerate(ac.get("cutoff", [])):
        fields[f"cutoff.{i}.Hz"] = point["f"]
    for point in ac.get("at", []):
        for key in ("gain", "phase_deg"):
            fields[f"{key}@{point['f']}Hz"] = point.get(key)
    return fields


def _summarize(root, entries):
    fields = sorted({k for item in entries for k in item["metrics"]})
    columns = {"ok": [int(e["ok"]) for e in entries]}
    for param in entries[0]["parameters"]:
        columns[f"param.{param}"] = [e["parameters"][param] for e in entries]
    ranges = {}
    for key in fields:
        values = [e["metrics"].get(key) for e in entries]
        columns["result." + key] = values
        valid = [v for v in values if v is not None]
        if valid:
            ranges[key] = {"min": min(valid), "max": max(valid), "count": len(valid)}
    write_csv(root / "summary.csv", "run", [e["run"] for e in entries], columns)
    return ranges


def _execute(jobs, destination, timeout, requirements=None):
    if requirements is not None:
        verify.plan(requirements)
    root = Path(destination).resolve()
    root.mkdir(parents=True, exist_ok=False)
    entries = []
    with (root / "journal.jsonl").open("x", encoding="utf-8") as journal:
        def record(event, **fields):
            print(json.dumps({"event": event, **fields}, ensure_ascii=False, allow_nan=False), file=journal, flush=True)
            os.fsync(journal.fileno())

        for index, (source, digest, params, settings) in enumerate(jobs, 1):
            folder = root / f"run-{index:04d}"
            folder.mkdir()
            project = folder / source.name
            snapshot = source.read_bytes()
            if hashlib.sha256(snapshot).hexdigest() != digest:
                raise ValueError(f"工程在提交后发生变化：{source}")
            project.write_bytes(snapshot)
            if params:
                _patch(project, params)
            record("intent", run=index, source=str(source), sha256=digest, parameters=params,
                   request=requirements if requirements is not None else settings)
            try:
                if requirements is not None:
                    result = verify.run(project, requirements, csv_dir=folder, timeout=timeout)
                else:
                    result = sim.run(project, **settings, csv_dir=folder, timeout=timeout)
                _write(folder / "result.json", result)
            except (Exception, KeyboardInterrupt) as exc:
                record("unconfirmed", run=index, error=type(exc).__name__)
                raise
            passed = result.get("ok", True)
            entry = {"run": index, "ok": passed, "parameters": params, "source": str(source),
                     "result": str(folder / "result.json")}
            if params:
                entry["metrics"] = _metrics(result)
            if "checks" in result:
                entry["checks"] = result["checks"]
            entries.append(entry)
            record("measured", run=index, ok=passed)
        summary = {"ok": all(item["ok"] for item in entries), "completed": len(entries),
                   "output": str(root), "runs": entries}
        if entries[0]["parameters"]:
            summary["ranges"] = _summarize(root, entries)
        _write(root / "summary.json", summary)
        record("finished", completed=len(entries), ok=summary["ok"])
    return summary


def batch(manifest, destination, *, timeout=None):
    manifest = Path(manifest)
    items = load_request(manifest)
    if not isinstance(items, list) or not 1 <= len(items) <= 1024:
        raise ValueError("批处理清单需要 1..1024 项")
    jobs, seen, size = [], set(), 0
    for item in items:
        if isinstance(item, str):
            item = {"path": item}
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            raise ValueError("清单项需为路径或含 path 的对象")
        source, digest = _source(manifest.parent / item.pop("path"))
        stat = source.stat()
        key = (stat.st_dev, stat.st_ino) if stat.st_ino else source
        if key in seen:
            raise ValueError(f"清单重复工程 {source}")
        seen.add(key)
        size += stat.st_size
        if size > 1024**3:
            raise ValueError("批处理输入超过 1 GiB")
        jobs.append((source, digest, {}, options(item, default_op=True)))
    return _execute(jobs, destination, timeout)


def _variants(nominal, values, tolerance):
    if (values is None) == (tolerance is None):
        raise ValueError("请二选一：--values 或 --tolerance-pct")
    if values is not None:
        choices = numbers(values)
        if (len(nominal) != 1 or len(choices) > 256 or len(set(choices)) != len(choices)
                or min(choices) <= 0):
            raise ValueError("--values 只支持一个元件，最多 256 个不重复的正数")
        return [{next(iter(nominal)): v} for v in choices]
    percentages = numbers(tolerance, (1, len(nominal)))
    if len(percentages) == 1:
        percentages *= len(nominal)
    if len(nominal) > 8 or not all(0 < p < 100 for p in percentages):
        raise ValueError("容差分析最多 8 个元件，百分比必须在 0 和 100 之间")
    pairs = [(v*(1-p/100), v*(1+p/100)) for v, p in zip(nominal.values(), percentages)]
    if any(not math.isfinite(high) or low <= 0 for low, high in pairs):
        raise ValueError("容差端点超出数值范围")
    return [nominal, *(dict(zip(nominal, corner)) for corner in itertools.product(*pairs))]


def sweep(source, destination, param, *, values=None, tolerance=None, settings=None, requirements=None, timeout=None):
    source, digest = _source(source)
    refs = [s.strip().upper() for s in param.split(",")]
    if len(set(refs)) != len(refs) or not all(refs):
        raise ValueError("扫描位号重复或为空")
    nominal = _values(xmlio.load(source), refs)
    variants = _variants(nominal, values, tolerance)
    if requirements is not None and settings:
        raise ValueError("--requirements 与单独的仿真选项不能混用")
    if len(variants) * source.stat().st_size > 1024**3:
        raise ValueError("扫描副本总大小超过 1 GiB")
    request = options(settings or {}, default_op=True)
    jobs = [(source, digest, params, request) for params in variants]
    return _execute(jobs, destination, timeout, requirements)
