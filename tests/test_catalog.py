"""catalog 分层：数据库索引、fetch 工作流和依赖方向。"""
import ast
import json
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from multisim_cli import catalog, cli, parts
from multisim_cli.config import CONFIG


def test_build_db_index_uses_node_decoder_output(tmp_path, monkeypatch):
    """node decoder 进程写出的索引文件就是 db_lookup 使用的 {元件名: [组, 族]}。"""
    lib = parts.Library(tmp_path)
    monkeypatch.setitem(CONFIG, "master_db", "master.prd")
    monkeypatch.setitem(CONFIG, "node_decoder", "decoder")
    rows = {"LM555CN": ["Mixed", "TIMER"], "2N3904": ["Discrete", "BJT"]}

    def fake_run(cmd, **kwargs):
        assert cmd[:3] == ["node", str(catalog.PACKAGE_DIR / "dbindex.js"), "master.prd"]
        staging = Path(cmd[3])
        assert staging.parent.parent == tmp_path and staging.name == "db_index.json"
        assert cmd[4:] == ["decoder"]
        assert kwargs == {"capture_output": True, "text": True, "timeout": 900}
        staging.write_text(json.dumps(rows), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, stdout="2\n", stderr="")

    monkeypatch.setattr(catalog.subprocess, "run", fake_run)
    assert catalog.build_db_index(lib) == {"components": 2, "index": str(tmp_path / "db_index.json")}
    assert json.loads((tmp_path / "db_index.json").read_text(encoding="utf-8")) == rows
    assert catalog.db_lookup(lib, "lm555cn") == ["Mixed", "TIMER"]


def test_db_lookup_case_insensitive_and_close_names(tmp_path):
    lib = parts.Library(tmp_path)
    rows = {
        "LM555CN": ["Mixed", "TIMER"],
        "LM555CM": ["Mixed", "TIMER"],
        "2N3904": ["Discrete", "BJT"],
    }
    (tmp_path / "db_index.json").write_text(json.dumps(rows), encoding="utf-8")

    assert catalog.db_lookup(lib, "lm555cn") == ["Mixed", "TIMER"]
    with pytest.raises(KeyError) as exc:
        catalog.db_lookup(lib, "lm555")
    message = str(exc.value)
    assert "Multisim 数据库里没有 'lm555'" in message
    assert "LM555CN" in message and "LM555CM" in message and "2N3904" not in message


def test_db_lookup_rebuilds_missing_or_corrupt_index(tmp_path, monkeypatch):
    lib = parts.Library(tmp_path)
    calls = []

    def rebuild(rebuild_lib):
        assert rebuild_lib is lib
        calls.append("build")
        (tmp_path / "db_index.json").write_text(json.dumps({"X": ["G", "F"]}), encoding="utf-8")

    monkeypatch.setattr(catalog, "build_db_index", rebuild)
    assert catalog.db_lookup(lib, "x") == ["G", "F"]

    (tmp_path / "db_index.json").write_text("{oops", encoding="utf-8")
    assert catalog.db_lookup(lib, "x") == ["G", "F"]
    assert calls == ["build", "build"]


def test_db_lookup_rebuilds_nonobject_index(tmp_path, monkeypatch):
    lib = parts.Library(tmp_path)
    (tmp_path / "db_index.json").write_text("[]", encoding="utf-8")
    monkeypatch.setattr(catalog, "build_db_index", lambda rebuild_lib:
                        (tmp_path / "db_index.json").write_text(json.dumps({"X": ["G", "F"]}), encoding="utf-8"))
    assert catalog.db_lookup(lib, "x") == ["G", "F"]


def test_build_db_index_timeout_is_runtime_error(tmp_path, monkeypatch):
    lib = parts.Library(tmp_path)

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], kwargs.get("timeout"))
    monkeypatch.setattr(catalog.subprocess, "run", timeout)
    with pytest.raises(RuntimeError, match="超时"):
        catalog.build_db_index(lib)


def test_fetch_already_in_library_short_circuits(tmp_path, monkeypatch):
    (tmp_path / "index.json").write_text(json.dumps({"LM555CN": {"file": "missing.xml"}}), encoding="utf-8")
    lib = parts.Library(tmp_path)

    def forbidden(*args, **kwargs):
        raise AssertionError("已入库元件不应再查数据库或生成载体")

    monkeypatch.setattr(catalog, "db_lookup", forbidden)
    monkeypatch.setattr(catalog.builder, "build", forbidden)
    assert catalog.fetch("lm555cn", lib) == {"name": "LM555CN", "already": True}


def test_fetch_retries_carriers_and_returns_part_description(tmp_path, monkeypatch):
    lib = parts.Library(tmp_path / "library")
    monkeypatch.setitem(CONFIG, "work_dir", str(tmp_path / "work"))
    builds, jobs = [], []

    def fake_build(spec, build_lib):
        builds.append((spec, build_lib))

    def fake_call(job, timeout=300):
        jobs.append((job, timeout))
        if job["ref"] == "Q1":
            raise catalog.com.ComError("replace failed")
        return {"ref": job["ref"]}

    part = ET.Element("Part", {"Name": "LM555CN", "Family": "TIMER", "Kind": "component",
                               "Source": "Multisim 数据库 Mixed/TIMER", "SourceRef": "U1"})
    items = ET.SubElement(part, "Items")
    comp_item = ET.SubElement(items, "Item", {"Class": "CiComponent"})
    ET.SubElement(comp_item, "CiComponent")
    port_item = ET.SubElement(items, "Item", {"Class": "CiPort", "CiID": "p1"})
    ET.SubElement(port_item, "CiPort", {"LocalName": "&ASC1"})
    sym_item = ET.SubElement(items, "Item", {"Class": "CIITSymbolComp"})
    sym = ET.SubElement(sym_item, "CIITSymbolComp", {"NumSections": "1"})
    objects = ET.SubElement(sym, "Objects")
    pin_item = ET.SubElement(objects, "Item", {"Class": "CIITPinSymbolComp"})
    ET.SubElement(pin_item, "CIITPinSymbolComp", {"PortID": "p1"})

    class FakeHarvester:
        def __init__(self, root, source):
            self.source = source

        def components(self):
            return [object()]

        def extract(self, comp_item):
            return part

    lookups = []

    def fake_db_lookup(lookup_lib, lookup_name):
        lookups.append((lookup_lib, lookup_name))
        return ["Mixed", "TIMER"]

    monkeypatch.setattr(catalog, "db_lookup", fake_db_lookup)
    monkeypatch.setattr(catalog.builder, "build", fake_build)
    monkeypatch.setattr(catalog.com, "call", fake_call)
    monkeypatch.setattr(catalog.xmlio, "load", lambda path: object())
    monkeypatch.setattr(catalog, "Harvester", FakeHarvester)

    result = catalog.fetch("lm555cn", lib)

    assert lookups == [(lib, "lm555cn")]
    assert result == {"name": "LM555CN", "group": "Mixed", "family": "TIMER", "kind": "component",
                      "model": None, "prefix": "U", "pins": ["1"], "hidden_pins": {}, "sections": 1,
                      "template": "", "source": "Multisim 数据库 Mixed/TIMER:U1"}
    assert lib.resolve("lm555cn") == "LM555CN"
    assert (lib.path / "index.json").is_file() and (lib.path / "LM555CN.xml").is_file()
    assert [spec["netlist"] for spec, _ in builds] == [line for _, line in catalog.CARRIERS]
    assert all(build_lib is lib for _, build_lib in builds)
    assert [spec["layout"] for spec, _ in builds] == [{ref: [300, 300]} for ref, _ in catalog.CARRIERS]
    assert [job["ref"] for job, _ in jobs] == ["Q1", "U1"]
    assert [job["ms14"] for job, _ in jobs] == [spec["output"] for spec, _ in builds]
    assert all(timeout == 180 for _, timeout in jobs)
    assert jobs[0][0]["out"].endswith("lm555cn.ms14")
    assert jobs[0][0]["group"] == "Mixed" and jobs[0][0]["family"] == "TIMER"
    assert jobs[0][0]["name"] == "lm555cn"
    assert len({Path(job["out"]).parent for job, _ in jobs}) == len(jobs)
    assert all(not Path(job["ms14"]).parent.exists() for job, _ in jobs)


def test_failed_db_index_rebuild_preserves_existing_file(tmp_path, monkeypatch):
    lib = parts.Library(tmp_path)
    path = tmp_path / "db_index.json"
    path.write_text('{"X": ["G", "F"]}', encoding="utf-8")

    def fail(cmd, **kwargs):
        Path(cmd[3]).write_text("{", encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 1, "", "decoder failed")

    monkeypatch.setattr(catalog.subprocess, "run", fail)
    with pytest.raises(RuntimeError, match="decoder failed"):
        catalog.build_db_index(lib)
    assert catalog.db_lookup(lib, "X") == ["G", "F"]


def test_cli_parts_fetch_delegates_to_catalog(tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(CONFIG, "library_dir", str(tmp_path))
    seen = {}

    def fake_fetch(name, lib, group=None, family=None):
        seen.update(name=name, lib=lib, group=group, family=family)
        return {"name": name, "group": group, "family": family}

    monkeypatch.setattr(catalog, "fetch", fake_fetch)
    cli.main(["parts", "fetch", "LM555CN", "--group", "Mixed", "--family", "TIMER"])

    out = json.loads(capsys.readouterr().out)
    assert out == {"name": "LM555CN", "group": "Mixed", "family": "TIMER"}
    assert seen["name"] == "LM555CN" and seen["group"] == "Mixed" and seen["family"] == "TIMER"
    assert isinstance(seen["lib"], parts.Library) and seen["lib"].path == tmp_path


def test_cli_parts_dbindex_delegates_to_catalog(tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(CONFIG, "library_dir", str(tmp_path))
    seen = {}

    def fake_build_db_index(lib):
        seen["lib"] = lib
        return {"components": 7, "index": str(tmp_path / "db_index.json")}

    monkeypatch.setattr(catalog, "build_db_index", fake_build_db_index)
    cli.main(["parts", "dbindex"])

    out = json.loads(capsys.readouterr().out)
    assert out == {"components": 7, "index": str(tmp_path / "db_index.json")}
    assert isinstance(seen["lib"], parts.Library) and seen["lib"].path == tmp_path


def _forbidden_module_name(name):
    return bool({"builder", "catalog"} & set((name or "").split(".")))


def _forbidden_import_lines(tree):
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(_forbidden_module_name(alias.name) for alias in node.names):
                lines.append(node.lineno)
        elif isinstance(node, ast.ImportFrom):
            imported = {alias.name for alias in node.names}
            if _forbidden_module_name(node.module) or imported & {"builder", "catalog"}:
                lines.append(node.lineno)
        elif isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant):
            module = node.args[0].value
            if not isinstance(module, str) or not _forbidden_module_name(module):
                continue
            func = node.func
            direct = isinstance(func, ast.Name) and func.id == "__import__"
            importlib = isinstance(func, ast.Attribute) and func.attr == "import_module"
            if direct or importlib:
                lines.append(node.lineno)
    return lines


def test_parts_never_imports_builder_or_catalog():
    tree = ast.parse(Path(parts.__file__).read_text(encoding="utf-8"))
    assert _forbidden_import_lines(tree) == []
    for name in ("CARRIERS", "build_db_index", "db_lookup", "fetch"):
        assert not hasattr(parts, name)
