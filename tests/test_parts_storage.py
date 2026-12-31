"""元件库存储安全：文件名无冲突、跨进程合并索引、原子写入与锁边界。"""
import json
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from multisim_cli import parts, xmlio


@pytest.fixture(autouse=True)
def _fresh_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("MULTISIM_CLI_HOME", str(home))


def make_part(name: str, marker: str = "1") -> ET.Element:
    part = ET.Element("Part", {"Name": name, "Family": "TEST", "Kind": "component",
                               "Source": f"test:{marker}", "SourceRef": "U1"})
    items = ET.SubElement(part, "Items")
    comp_item = ET.SubElement(items, "Item", {"Class": "CiComponent"})
    ET.SubElement(comp_item, "CiComponent", {"Tag": marker})
    sym_item = ET.SubElement(items, "Item", {"Class": "CIITSymbolComp"})
    ET.SubElement(sym_item, "CIITSymbolComp", {"NumSections": "1"})
    return part


def marker_of(lib: parts.Library, name: str) -> str:
    comp = lib.load(name).find(".//CiComponent")
    return comp.get("Tag")


def test_simple_safe_name_keeps_plain_filename(tmp_path):
    lib = parts.Library(tmp_path / "parts")
    assert lib.add(make_part("LM555CN"))
    lib.save_index()
    assert lib.index["LM555CN"]["file"] == "LM555CN.xml"
    assert (lib.path / "LM555CN.xml").is_file()
    assert marker_of(lib, "lm555cn") == "1"


def test_colliding_and_unsafe_names_get_distinct_files(tmp_path):
    lib = parts.Library(tmp_path / "parts")
    names = ["X/Y", "X_Y", "X\\Y", "../escape", "CON", "CON.a", "A:B"]
    for i, name in enumerate(names):
        assert lib.add(make_part(name, str(i)))
    lib.save_index()

    files = [info["file"] for info in lib.index.values()]
    assert len(files) == len(set(files))
    assert all(Path(rel).name == rel for rel in files)  # 不允许目录穿越或子目录
    for i, name in enumerate(names):
        assert lib.resolve(name.upper()) is not None
        assert marker_of(parts.Library(lib.path), name) == str(i)
    assert not (tmp_path / "escape.xml").exists()
    assert all(not rel.lower().startswith("con.") for rel in files)


def test_legacy_file_entries_are_not_clobbered(tmp_path):
    path = tmp_path / "parts"
    path.mkdir()
    legacy_xml = xmlio.to_text(make_part("Legacy", "legacy"))
    (path / "X_Y.xml").write_text(legacy_xml, encoding="utf-8")
    (path / "index.json").write_text(json.dumps({
        "Legacy": {"file": "X_Y.xml", "family": "OLD"},
        "Other": {"file": "shared.xml"},
    }), encoding="utf-8")

    lib = parts.Library(path)
    assert lib.add(make_part("X_Y", "new"))
    assert lib.index["X_Y"]["file"] != "X_Y.xml"
    # 强制覆盖同名大小写变体也不能写到别的 legacy 文件里
    assert lib.add(make_part("x_y", "forced"), force=True)
    lib.save_index()

    reloaded = parts.Library(path)
    assert (path / "X_Y.xml").read_text(encoding="utf-8") == legacy_xml
    assert marker_of(reloaded, "Legacy") == "legacy"
    assert marker_of(reloaded, "X_Y") == "forced"
    assert reloaded.resolve("x_y") == "X_Y"


def test_hashed_candidate_avoids_legacy_file_owner(tmp_path):
    import hashlib
    path = tmp_path / "parts"
    path.mkdir()
    digest = hashlib.sha256(b"X/Y").hexdigest()[:10]
    colliding = f"X_Y_{digest}.xml"
    (path / colliding).write_text(xmlio.to_text(make_part("Other", "other")), encoding="utf-8")
    (path / "index.json").write_text(json.dumps({"Other": {"file": colliding, "family": "OLD"}}), encoding="utf-8")

    lib = parts.Library(path)
    lib.add(make_part("X/Y", "new"))
    lib.save_index()
    reloaded = parts.Library(path)
    assert reloaded.index["X/Y"]["file"] != colliding
    assert marker_of(reloaded, "Other") == "other"
    assert marker_of(reloaded, "X/Y") == "new"


def test_force_replacement_preserves_live_snapshot_and_invalidates_cache(tmp_path):
    lib = parts.Library(tmp_path / "parts")
    lib.add(make_part("LM555CN", "v1"))
    lib.save_index()
    assert marker_of(lib, "LM555CN") == "v1"

    assert not lib.add(make_part("LM555CN", "v2"))
    assert lib.add(make_part("lm555cn", "v3"), force=True)
    assert list(lib.index) == ["LM555CN"]
    assert marker_of(parts.Library(lib.path), "LM555CN") == "v1"
    assert marker_of(lib, "LM555CN") == "v3"
    lib.add(make_part("NEW1", "new"))
    assert marker_of(lib, "NEW1") == "new"
    assert "NEW1" not in json.loads((lib.path / "index.json").read_text(encoding="utf-8"))  # 未 save_index 前磁盘索引未变

    lib.save_index()
    assert marker_of(parts.Library(lib.path), "LM555CN") == "v3"


def test_outdated_writer_cannot_silently_replace_a_new_part(tmp_path):
    first, stale = parts.Library(tmp_path), parts.Library(tmp_path)
    first.add(make_part("Chip", "first"))
    first.save_index()
    assert not stale.add(make_part("CHIP", "stale"))
    stale.save_index()
    assert marker_of(parts.Library(tmp_path), "chip") == "first"


def test_competing_writers_preserve_first_saved_part_without_force(tmp_path):
    first, second = parts.Library(tmp_path), parts.Library(tmp_path)
    first.add(make_part("Chip", "first"))
    second.add(make_part("CHIP", "second"))
    first.save_index()
    second.save_index()
    assert marker_of(parts.Library(tmp_path), "chip") == "first"


def test_save_index_merges_only_changed_entries(tmp_path):
    path = tmp_path / "parts"
    seed = parts.Library(path)
    seed.add(make_part("A", "a1"))
    seed.save_index()

    lib1 = parts.Library(path)
    lib2 = parts.Library(path)
    lib1.add(make_part("B", "b1"))
    lib2.add(make_part("C", "c1"))
    lib1.save_index()
    lib2.save_index()

    on_disk = parts.Library(path)
    assert set(on_disk.index) == {"A", "B", "C"}
    assert marker_of(on_disk, "B") == "b1" and marker_of(on_disk, "C") == "c1"
    assert set(lib2.index) == {"A", "B", "C"} and on_disk.resolve("b") == "B"

    # lib2 持有旧的 A 快照，save_index 不得用它覆盖别人对 A 的并发强制更新
    lib3 = parts.Library(path)
    lib3.add(make_part("A", "a2"), force=True)
    lib3.add(make_part("D", "d1"))
    lib3.save_index()
    lib2.add(make_part("E", "e1"))
    lib2.index["Direct"] = {"file": "direct.xml", "pins": []}  # 直接改 dict 也算本地变更
    lib2.save_index()

    merged = parts.Library(path)
    assert set(merged.index) == {"A", "B", "C", "D", "E", "Direct"}
    assert marker_of(merged, "A") == "a2"


def test_save_index_from_shared_empty_snapshot_loses_nothing(tmp_path):
    path = tmp_path / "parts"
    writers = [parts.Library(path) for _ in range(4)]
    for i, lib in enumerate(writers):
        lib.add(make_part(f"P{i}/x", f"m{i}a"))
        lib.add(make_part(f"P{i}_x", f"m{i}b"))
    for lib in reversed(writers):
        lib.save_index()

    final = parts.Library(path)
    assert len(final.index) == 8
    for i in range(4):
        assert marker_of(final, f"P{i}/x") == f"m{i}a"
        assert marker_of(final, f"P{i}_x") == f"m{i}b"


def test_add_does_not_write_index_per_part(tmp_path, monkeypatch):
    lib = parts.Library(tmp_path / "parts")
    replaces = []
    real_replace = os.replace

    def tracking_replace(src, dst):
        replaces.append(Path(dst).name)
        return real_replace(src, dst)

    monkeypatch.setattr(parts.os, "replace", tracking_replace)
    for i in range(5):
        lib.add(make_part(f"Part{i}", str(i)))
    assert "index.json" not in replaces
    assert not lib.index_path.exists()
    lib.save_index()
    assert replaces.count("index.json") == 1
    assert not [p for p in lib.path.iterdir() if p.name.endswith(".tmp")]


def test_atomic_write_failure_releases_lock_and_cleans_temp(tmp_path, monkeypatch):
    lib = parts.Library(tmp_path / "parts")
    lib.add(make_part("X"))
    real_replace = os.replace

    def fail_replace(src, dst):
        if Path(dst).name == "index.json":
            raise OSError("simulated replace failure")
        return real_replace(src, dst)

    monkeypatch.setattr(parts.os, "replace", fail_replace)
    with pytest.raises(OSError, match="simulated"):
        lib.save_index()
    monkeypatch.setattr(parts.os, "replace", real_replace)
    assert list(lib.path.glob("*.tmp*")) == []
    lib.save_index()  # 锁已释放，可以立即重试成功
    assert lib.index_path.is_file()


def test_lock_retries_transient_access_denial_without_breaking_exclusivity(tmp_path, monkeypatch):
    path = tmp_path / parts.INDEX_LOCK_NAME
    real_open = os.open
    attempts = []

    def denied_while_deleting(file, flags, *args, **kwargs):
        if file == path:
            attempts.append(flags)
            if len(attempts) <= 2:
                raise PermissionError(13, "lock deletion pending", str(file))
        return real_open(file, flags, *args, **kwargs)

    monkeypatch.setattr(parts.os, "open", denied_while_deleting)
    with parts._cross_process_lock(path, 2):
        assert path.read_text().strip() == str(os.getpid())
    assert len(attempts) == 3 and all(f & os.O_EXCL for f in attempts)
    assert not path.exists()


def test_permanent_lock_denial_keeps_original_error_and_file(tmp_path, monkeypatch):
    path = tmp_path / parts.INDEX_LOCK_NAME
    path.write_text("other writer")
    error = PermissionError(13, "read-only", str(path))

    def deny(*args, **kwargs):
        raise error

    monkeypatch.setattr(parts.os, "open", deny)
    with pytest.raises(PermissionError) as caught:
        with parts._cross_process_lock(path, 0.05):
            pytest.fail("must not enter without creating the lock")
    assert caught.value is error
    assert path.read_text() == "other writer"


def test_opening_library_during_index_replacement(tmp_path, monkeypatch):
    lib = parts.Library(tmp_path)
    lib.add(make_part("Before"))
    lib.save_index()
    read_text = Path.read_text
    blocked = []

    def sharing_violation(path, *args, **kwargs):
        if path == lib.index_path and not blocked:
            blocked.append(path)
            raise PermissionError(13, "index is being replaced", str(path))
        return read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", sharing_violation)
    snapshot = parts.Library(tmp_path)
    assert blocked and snapshot.resolve("Before") == "Before"


def test_atomic_replace_retries_while_reader_closes_file(tmp_path, monkeypatch):
    lib = parts.Library(tmp_path)
    lib.add(make_part("Before"))
    lib.save_index()
    lib.add(make_part("After"))
    replace = os.replace
    attempts = []

    def sharing_violation(src, dst):
        attempts.append(Path(src))
        if len(attempts) == 1:
            assert set(parts.Library(tmp_path).index) == {"Before"}
            raise PermissionError(13, "active reader", str(dst))
        return replace(src, dst)

    monkeypatch.setattr(parts.os, "replace", sharing_violation)
    lib.save_index()
    assert len(attempts) == 2 and attempts[0] == attempts[1]
    assert set(parts.Library(tmp_path).index) == {"Before", "After"}
    assert not (tmp_path / parts.INDEX_LOCK_NAME).exists() and not list(tmp_path.glob("*.tmp"))


def test_bounded_lock_timeout(tmp_path, monkeypatch):
    path = tmp_path / "parts"
    path.mkdir()
    (path / parts.INDEX_LOCK_NAME).write_text("busy", encoding="utf-8")
    monkeypatch.setattr(parts, "_LOCK_TIMEOUT", 0.2)
    lib = parts.Library(path)
    start = time.monotonic()
    with pytest.raises(TimeoutError):
        lib.save_index()
    assert time.monotonic() - start < 3.0
    assert (path / parts.INDEX_LOCK_NAME).exists()  # 不删别人的锁


def test_cross_process_concurrent_saves_keep_all_entries(tmp_path):
    path = tmp_path / "parts"
    scripts_dir = str(Path(parts.__file__).resolve().parent.parent)
    worker = """
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from multisim_cli import parts

path, proc = Path(sys.argv[1]), int(sys.argv[2])
def make_part(name, marker):
    p = ET.Element("Part", {"Name": name, "Family": "T", "Kind": "component", "Source": "s", "SourceRef": "U1"})
    items = ET.SubElement(p, "Items")
    ci = ET.SubElement(items, "Item", {"Class": "CiComponent"})
    ET.SubElement(ci, "CiComponent", {"Tag": marker})
    ET.SubElement(ET.SubElement(items, "Item", {"Class": "CIITSymbolComp"}), "CIITSymbolComp", {"NumSections": "1"})
    return p

lib = parts.Library(path)
for i in range(4):
    lib.add(make_part(f"N{proc}-{i}/x", f"{proc}-{i}a"))
    lib.add(make_part(f"N{proc}-{i}_x", f"{proc}-{i}b"))
    if i == 2:
        lib.save_index()
lib.save_index()
"""
    env = dict(os.environ, PYTHONPATH=scripts_dir, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    procs = [subprocess.Popen([sys.executable, "-c", worker, str(path), str(n)],
                              env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
             for n in range(4)]
    for p in procs:
        out, err = p.communicate(timeout=60)
        assert p.returncode == 0, f"{out}\n{err}"

    lib = parts.Library(path)
    assert len(lib.index) == 4 * 8
    for proc in range(4):
        for i in range(4):
            assert marker_of(lib, f"N{proc}-{i}/x") == f"{proc}-{i}a"
            assert marker_of(lib, f"N{proc}-{i}_x") == f"{proc}-{i}b"
    assert not (path / parts.INDEX_LOCK_NAME).exists()
    assert not [f for f in path.iterdir() if f.suffix == ".tmp"]
