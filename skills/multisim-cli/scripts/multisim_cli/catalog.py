"""从 Multisim 主数据库索引、取用元件的高层工作流。"""
import json
import subprocess
import tempfile
from pathlib import Path

from . import builder, com, xmlio
from .config import CONFIG, PACKAGE_DIR
from .parts import Harvester, Library, describe, safe_name
from .workspace import Workspace

# 从 Multisim 数据库取元件：在载体电路里用 COM ReplaceComponent 换成目标元件，再采集。
# 载体必须与目标同类，否则 ReplaceComponent 会让进程崩溃：模拟器件用三极管，数字器件用 7404N
CARRIERS = [("Q1", "Q1 a b c 2N3904"), ("U1", "U1 7404N 1A=a 1Y=b")]


def build_db_index(lib: Library) -> dict:
    """读主元件库（Jet 数据库），生成 {元件名: [组, 族]}。需要 Node.js 和 electronics-workbench-decoder。"""
    out = lib.path / "db_index.json"
    lib.path.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="db-", dir=lib.path) as tmp:
        staging = Path(tmp) / out.name
        try:
            r = subprocess.run(["node", str(PACKAGE_DIR / "dbindex.js"), CONFIG["master_db"], str(staging),
                                CONFIG["node_decoder"]], capture_output=True, text=True, timeout=900)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("读取主元件库超时（900 秒）") from exc
        if r.returncode != 0:
            raise RuntimeError(f"读取主元件库失败：{r.stderr.strip()[-500:]}")
        if not isinstance(json.loads(staging.read_text(encoding="utf-8")), dict):
            raise ValueError("主元件库索引顶层必须是对象")
        staging.replace(out)
    return {"components": int(r.stdout.strip() or 0), "index": str(out)}


def db_lookup(lib: Library, name: str):
    path = lib.path / "db_index.json"
    if not path.exists():
        build_db_index(lib)
    try:
        index = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        index = None
    if not isinstance(index, dict):
        build_db_index(lib)
        index = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(index, dict):
            raise ValueError(f"主元件库索引损坏：{path} 顶层必须是对象")
    hit = index.get(name) or next((v for k, v in index.items() if k.lower() == name.lower()), None)
    if hit is None:
        close = [k for k in index if name.lower() in k.lower()][:15]
        raise KeyError(f"Multisim 数据库里没有 {name!r}；相近的有 {close}")
    return hit


def fetch(name: str, lib: Library, group=None, family=None) -> dict:
    if lib.resolve(name):
        return {"name": lib.resolve(name), "already": True}
    if not (group and family):
        group, family = db_lookup(lib, name)
    tried = []
    for ref, line in CARRIERS:
        with Workspace("fetch") as work:
            carrier = work.path / f"carrier_{ref}.ms14"
            builder.build({"netlist": line, "output": str(carrier), "layout": {ref: [300, 300]}}, lib)
            out = work.path / f"{safe_name(name)}.ms14"
            try:
                com.call({"op": "replace", "ms14": str(carrier), "ref": ref, "group": group,
                          "family": family, "name": name, "out": str(out)}, timeout=180)
            except com.ComError as exc:
                tried.append(f"{ref}: {exc}")
                continue
            root = xmlio.load(out)
        h = Harvester(root, f"Multisim 数据库 {group}/{family}")
        for comp_item in h.components():
            part = h.extract(comp_item)
            if part is not None and part.get("Name").lower() == name.lower():
                lib.add(part)
                lib.save_index()
                return {"name": part.get("Name"), "group": group, "family": family, **describe(part)}
        tried.append(f"{ref}: 替换后文件里没有 {name}")
    raise RuntimeError(f"没能取到 {name}（{group}/{family}）：{tried}")
