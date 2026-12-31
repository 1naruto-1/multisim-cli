"""元件模板库：从 .ms14 采集元件，按名称查询。

一个元件模板 = 原文件里属于它的全部对象：CiComponent、各 CiPort、引用的 CiModel、
原理图符号，以及（虚拟仪器的）面板状态和（多单元器件的）RefDes 记录。
生成电路时整组复制、换新 ID，所以任何在某个 .ms14 里出现过的元件都能用。
"""
import contextlib
import copy
import hashlib
import json
import os
import re
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from . import instruments, xmlio
from .config import CONFIG, library_dir
from .schematic import Schematic, _strings, identity

STRUCT = "_struct"
INDEX_LOCK_NAME = ".index.lock"
_LOCK_TIMEOUT = 15.0
# Windows 设备名带 .xml 扩展名也不能作为普通文件创建
_RESERVED_STEMS = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
REQUIRED_STRUCTS = (
    "shell.xml", "node_v0.xml", "node_named.xml", "nodetext.xml", "wire_named.xml", "extpin.xml",
    "junction_member.xml", "junction_owner.xml", "probe_element.xml", "probe_symbol.xml", "probe_instrument.xml",
    "simstate.txt",
)
# 基本元件优先采用 multisim-mcp 验证过的那几个示例实例（示例、位号）
PREFERRED = [
    ("LabVIEW Multisim API Toolkit/RLC Values/RLC Values.ms14", "R1"),
    ("LowPassFilter.ms14", "C9"),
    ("LowPassFilter.ms14", "V1"),
    ("Non-InvertingOpAmp.ms14", "V1"),
    ("Analyses/Worst Case - Speech Filter.ms14", "V5"),
    ("LowPassFilter.ms14", "0"),
    ("Analyses/Monte Carlo - RLC Circuit.ms14", "L1"),
    ("Analyses/Batched Analyses - CMOS Common Source Amplifier.ms14", "Iref"),
    ("Analog/ClassBPushPullAmp.ms14", "D1"),
    ("Analog/ClassBPushPullAmp.ms14", "Q1"),
    ("Analog/ClassBPushPullAmp.ms14", "Q2"),
    ("Analyses/DC Sweep - CMOS Inverter.ms14", "Q1"),
    ("Analyses/DC Sweep - CMOS Inverter.ms14", "Q2"),
    ("LowPassFilter.ms14", "U4"),
    ("Non-InvertingOpAmp.ms14", "U3"),
    ("LowPassFilter.ms14", "XSC1"),
    ("Non-InvertingOpAmp.ms14", "XFG1"),
]


def _s(value):
    return xmlio.unasc(value)


def safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.+\-]", "_", name)


def _retry_access(operation, *, deadline=None):
    # 另一个进程关闭索引或删除锁期间，文件系统可能短暂返回 EACCES。
    # 只重试未成功的单个文件操作，不能重放整个写库事务或把拒绝访问当作空索引。
    for attempt in range(5):
        try:
            return operation()
        except PermissionError:
            delay = 0.05 if deadline is None else min(0.05, deadline - time.monotonic())
            if attempt == 4 or delay <= 0:
                raise
            time.sleep(delay)


def _read_index(path: Path) -> dict:
    try:
        data = json.loads(_retry_access(lambda: path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError as e:
        raise ValueError(f"元件库索引损坏：{path}，删掉后重跑 `parts init`") from e
    if not isinstance(data, dict):
        raise ValueError(f"元件库索引损坏：{path} 顶层必须是对象，删掉后重跑 `parts init`")
    return data


@contextlib.contextmanager
def _cross_process_lock(path: Path, timeout: float):
    # O_EXCL 在 POSIX 与 Windows 上都是原子创建；超时时保留锁文件以便排查持锁进程
    deadline = time.monotonic() + timeout
    while True:
        try:
            fd = _retry_access(lambda: os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644), deadline=deadline)
            break
        except FileExistsError:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"等待元件库锁超时（{timeout:g}s）：{path}；若确认无其他进程在写库，可删除该锁文件") from None
        time.sleep(min(0.05, max(0, deadline - time.monotonic())))
    try:
        try:
            os.write(fd, f"{os.getpid()}\n".encode("ascii"))
        except OSError:
            pass
        yield
    finally:
        os.close(fd)
        _retry_access(lambda: path.unlink(missing_ok=True))


def _atomic_write(path: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        _retry_access(lambda: os.replace(tmp, path))
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _is_simple_name(name: str) -> bool:
    return (bool(name) and safe_name(name) == name and len(name) <= 120
            and name.partition(".")[0].lower() not in _RESERVED_STEMS and name not in (".", ".."))


_INLINE_MODEL_CARD = re.compile(r"(?<=\S)[ \t]+(\.(?:model|subckt)\b)", re.IGNORECASE)


def _normalize_inline_model_cards(part: ET.Element) -> None:
    """把粘在器件卡后的模型卡分行，避免 Multisim 将模型名当作函数解析。"""
    for template in part.iter("CiaSpiceTmpltExprt"):
        text = template.get("String")
        if text:
            template.set("String", _INLINE_MODEL_CARD.sub(r"\n\1", text))


def spice_template(comp) -> str:
    t = next(comp.iter("CiaSpiceTmpltExprt"), None)
    return _s(t.get("String")) if t is not None else ""


def spice_pin_order(template: str, names: list[str]) -> list[str]:
    """按 SPICE 模板里 %t<引脚名> 出现的顺序排列引脚；没出现的接在后面。"""
    order = []
    by_len = sorted(names, key=len, reverse=True)
    for m in re.finditer(r"%t", template):
        rest = template[m.end():]
        hit = next((n for n in by_len if rest.startswith(n)), None)
        if hit and hit not in order:
            order.append(hit)
    return order + [n for n in names if n not in order]


class Harvester:
    """从一个解码后的电路里取出元件模板。"""

    def __init__(self, root: ET.Element, source: str):
        self.root = root
        self.source = source
        self.schematic = Schematic(root)

    def components(self):
        return self.schematic.component_items()

    def extract(self, comp_item):
        """返回 Part 元素；无法独立复用（没有符号）时返回 None。"""
        comp = comp_item.find("CiComponent")
        ident = identity(comp)
        if ident is None:
            return None
        name, family, kind = ident
        ref = _s(comp.get("LocalName"))
        sym_item = self.schematic.symbol_item_for(comp_item)
        if sym_item is None:
            return None
        sym_item = xmlio.deepcopy(sym_item)
        for node in sym_item.iter():
            if node.tag == "CIITAnimationSymbolComp":
                node.tag = "CIITSymbolComp"
            if node.get("Class") == "CIITAnimationSymbolComp":
                node.set("Class", "CIITSymbolComp")
        sym = sym_item[0]
        for key, value in (("M00", "1."), ("M01", "0."), ("M10", "0."), ("M11", "1."), ("M20", "0."), ("M21", "0.")):
            sym.set("Transformer-" + key, value)

        items = self.schematic.items
        ports = []
        for ref_item in comp.find("Ports") if comp.find("Ports") is not None else []:
            port = items.get(ref_item.get("CiID"))
            if port is not None and port.find("CiPort") is not None:
                ports.append(port)
        visible = {p.get("PortID") for p in visible_pins(sym)}
        hidden = []
        for port in ports:
            if port.get("CiID") not in visible:
                nodes = port.find("CiPort/Nodes")
                node = items.get(nodes[0].get("CiID")) if nodes is not None and len(nodes) else None
                net = _s(node[0].get("LocalName")) if node is not None else ""
                hidden.append((_s(port[0].get("LocalName")), net))

        models, seen = [], set()
        for owner in [comp] + [p[0] for p in ports]:
            mid = owner.get("Model")
            model = items.get(mid or "")
            if model is not None and model.get("Class") == "CiModel" and mid not in seen:
                seen.add(mid)
                models.append(model)

        part = ET.Element("Part", {"Name": name, "Family": family, "Kind": kind,
                                   "Source": self.source, "SourceRef": ref})
        group = ET.SubElement(part, "Items")
        for it in [comp_item, *ports, *models, sym_item]:
            group.append(xmlio.deepcopy(it))
        if kind == "instrument":
            marker = f"&ASC{ref}#".upper()
            state = next((n for n in self.schematic.instrument_nodes
                          if (n.get("CompLongName") or "").upper().startswith(marker)), None)
            if state is not None:
                ET.SubElement(part, "Instrument").append(xmlio.deepcopy(state))
        section = _s(sym.get("IRSection"))
        info = next((i for i in self.schematic.refdes_infos if _s(i.get("CIRKey")) == ref + section), None)
        if info is not None and section:
            ET.SubElement(part, "RefDesInfo").append(xmlio.deepcopy(info))
        for net_name, net in hidden:
            ET.SubElement(part, "HiddenPin", {"Name": net_name, "Net": net})
        return part


def visible_pins(sym):
    """符号上画出来的引脚（HiddenPins 下的是隐藏的电源脚）。"""
    return sym.findall("./Objects/Item[@Class='CIITPinSymbolComp']/CIITPinSymbolComp")


class Library:
    def __init__(self, path: Path | None = None):
        self.path = Path(path or library_dir())
        self.index_path = self.path / "index.json"
        self.index = _read_index(self.index_path)
        self._base = copy.deepcopy(self.index)
        self._lower = {k.lower(): k for k in self.index}
        self._forced = set()
        self._struct_cache: dict[str, ET.Element] = {}
        self._part_cache: dict[str, ET.Element] = {}

    def save_index(self):
        self.path.mkdir(parents=True, exist_ok=True)
        with _cross_process_lock(self.path / INDEX_LOCK_NAME, _LOCK_TIMEOUT):
            # 只合并本地改动。同名并发采集保留先入库者，除非明确要求覆盖。
            merged = _read_index(self.index_path)
            keys = {k.lower(): k for k in merged}
            for key in self._base.keys() - self.index.keys():
                if merged.get(key) == self._base[key]:
                    merged.pop(key, None)
            for key, info in self.index.items():
                if self._base.get(key) == info:
                    continue
                target = keys.get(key.lower(), key)
                if target in merged and key not in self._base and key not in self._forced:
                    continue
                merged[target] = info
            text = json.dumps(merged, ensure_ascii=False, indent=1, sort_keys=True)
            _atomic_write(self.index_path, text.encode("utf-8"))
        self.index = merged
        self._base = copy.deepcopy(merged)
        self._lower = {k.lower(): k for k in self.index}
        self._part_cache.clear()
        self._forced.clear()

    def _part_filename(self, name: str, taken: set[str]) -> str:
        # 即使 force，也不能在索引提交前改动旧快照正在引用的内容。
        def available(filename):
            return filename.lower() not in taken and not (self.path / filename).exists()

        if _is_simple_name(name) and available(f"{name}.xml"):
            return f"{name}.xml"
        stem = safe_name(name)[:80].rstrip(".") or "part"
        if stem.partition(".")[0].lower() in _RESERVED_STEMS:
            stem = "_" + stem
        digest = hashlib.sha256(name.encode("utf-8")).hexdigest()[:10]
        candidate = f"{stem}_{digest}.xml"
        n = 2
        while not available(candidate):
            candidate = f"{stem}_{digest}_{n}.xml"
            n += 1
        return candidate

    def resolve(self, name: str) -> str | None:
        return self._lower.get(name.lower())

    def load(self, name: str) -> ET.Element:
        key = self.resolve(name)
        if key is None:
            raise KeyError(f"元件库里没有 {name!r}；用 `multisim-cli parts list {name[:4]}` 查找，"
                           f"或在 Multisim 里放一个该元件、保存后执行 `multisim-cli parts harvest 文件.ms14`")
        part = self._part_cache.get(key)
        if part is None:
            part = xmlio.parse_text(xmlio.read(self.path / self.index[key]["file"]))
            _normalize_inline_model_cards(part)
            self._part_cache[key] = part
        return xmlio.deepcopy(part)

    def struct(self, name: str) -> ET.Element:
        """结构模板：空白电路壳、导线、外部引脚、结点等。每次返回深拷贝，调用方直接改。"""
        tree = self._struct_cache.get(name)
        if tree is None:
            self._struct_cache[name] = tree = xmlio.parse_text(xmlio.read(self.path / STRUCT / name))
        return xmlio.deepcopy(tree)

    def readiness(self) -> dict:
        missing = [name for name in REQUIRED_STRUCTS if not (self.path / STRUCT / name).is_file()]
        count = len(self.index)
        return {"ok": bool(count) and not missing, "count": count, "missing_struct": missing}

    def add(self, part: ET.Element, force: bool = False) -> bool:
        name = part.get("Name")
        existing = self.resolve(name)
        if existing and not force:
            return False
        info = describe(part)
        data = xmlio.to_text(part).encode("utf-8")
        self.path.mkdir(parents=True, exist_ok=True)
        with _cross_process_lock(self.path / INDEX_LOCK_NAME, _LOCK_TIMEOUT):
            disk = _read_index(self.index_path)
            stored = next((k for k in disk if k.lower() == name.lower()), None)
            if stored and not force:
                self.index[stored] = disk[stored]
                self._lower[stored.lower()] = stored
                return False
            key = existing or stored or name
            taken = {entry["file"].lower() for source in (self.index, disk) for entry in source.values()}
            rel = self._part_filename(key, taken)
            _atomic_write(self.path / rel, data)
        if force:
            self._forced.add(key)
        info["file"] = rel
        self.index[key] = info
        self._lower[key.lower()] = key
        self._part_cache.pop(key, None)
        return True

    def search(self, query: str = ""):
        q = query.lower()
        for name, info in sorted(self.index.items()):
            if not q or q in name.lower() or q in info.get("family", "").lower():
                yield name, info


def describe(part: ET.Element) -> dict:
    items = part.find("Items")
    comp = items.find("Item/CiComponent")
    ports = {it.get("CiID"): _s(it[0].get("LocalName")) for it in items if it.get("Class") == "CiPort"}
    sym = items.find("Item[@Class='CIITSymbolComp']/CIITSymbolComp")
    visible = [ports[p.get("PortID")] for p in visible_pins(sym) if p.get("PortID") in ports]
    template = spice_template(comp)
    if part.get("Kind") == "instrument":       # 仪器按网表写法的端口顺序
        spec = instruments.for_part(part.get("Name"))
        order = spec.pins if spec is not None else None
        visible.sort(key=lambda n: order.index(n) if order and n in order else (int(n) if n.isdigit() else 999))
    colls = _strings(comp)
    prefix = re.sub(r"%d.*", "", (colls[1][4] if len(colls) > 1 and len(colls[1]) > 4 else "")) or "U"
    model_item = items.find("Item[@Class='CiModel']/CiModel")
    model = _s(model_item.get("LocalName")).split("__")[0] if model_item is not None else None
    return {
        "family": part.get("Family"),
        "kind": part.get("Kind"),
        "model": model,
        "prefix": prefix,
        "pins": visible if part.get("Kind") == "instrument" else spice_pin_order(template, visible),
        "hidden_pins": {h.get("Name"): h.get("Net") for h in part.findall("HiddenPin")},
        "sections": int(sym.get("NumSections") or 1),
        "template": template.strip()[:160],
        "source": f"{part.get('Source')}:{part.get('SourceRef')}",
    }


def harvest_path(target: Path, lib: Library, force: bool = False, label_root: Path | None = None) -> dict:
    """采集一个 .ms14 或整个目录；返回 {新增: [...], 跳过: n, 失败: [...]}。"""
    files = sorted(target.rglob("*.ms14")) if target.is_dir() else [target]
    added, skipped, failed = [], 0, []
    preferred = [(target / rel, {ref}) for rel, ref in PREFERRED
                 if (target / rel).is_file()] if target.is_dir() else []
    jobs = preferred + [(f, None) for f in files]
    cache = {}
    for f, only in jobs:
        try:
            root = cache[f] if f in cache else xmlio.load(f)   # Element 无子节点时布尔为假，不能用 or
        except Exception as exc:
            failed.append(f"{f.name}: {exc}")
            continue
        if only:
            cache[f] = root
        label = f.relative_to(label_root or (target if target.is_dir() else f.parent)).as_posix()
        h = Harvester(root, label)
        comps = [it for it in h.components() if only is None or _s(it[0].get("LocalName")) in only]
        for comp_item in comps:
            try:
                part = h.extract(comp_item)
            except Exception as exc:
                failed.append(f"{label}:{_s(comp_item[0].get('LocalName'))}: {exc}")
                continue
            if part is None:
                continue
            if lib.add(part, force=force and target.is_file()):
                added.append(part.get("Name"))
            else:
                skipped += 1
    lib.save_index()
    return {"added": added, "skipped": skipped, "failed": failed}


def init_library(lib: Library) -> dict:
    """首次建库：结构模板（空白电路壳由本机 Multisim 新建）+ NI 官方示例里的全部元件。"""
    from . import com, structural
    samples = Path(CONFIG["samples_dir"])
    struct_dir = lib.path / STRUCT
    struct_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="init-", dir=lib.path) as tmp:
        blank = Path(tmp) / "blank.ms14"
        com.call({"op": "blank", "out": str(blank)})
        structural.extract(samples, struct_dir, blank)
    return harvest_path(samples, lib, label_root=samples)
