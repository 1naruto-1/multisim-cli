"""doctor 契约：检查项显式 required、capture 依赖单一来源、元件库统一 readiness、setup 进程内建库。"""
import json
import os

import pytest

from multisim_cli import doctor, parts


class _NtOs:
    """doctor 模块里的 os 替身：name 装成 nt，其余委托给真 os。

    不能猴子补丁全局 os.name：pathlib 实例化 Path 时按它选 Windows/POSIX 风味，
    在 Linux 上改掉它会让测试自己的 tmp_path 操作全部走错解析。
    """

    name = "nt"

    def __init__(self, real):
        self._real = real

    def __getattr__(self, key):
        return getattr(self._real, key)


def _patch_paths_ok(tmp_path, monkeypatch):
    """让 run() 里的路径/工作目录检查全部通过。"""
    for key in ("multisim_exe", "samples_dir", "master_db"):
        f = tmp_path / key
        f.write_text("", encoding="utf-8")
        monkeypatch.setitem(doctor.CONFIG, key, str(f))
    monkeypatch.setitem(doctor.CONFIG, "work_dir", "C:/msim_work")
    monkeypatch.setattr(doctor, "com_registration", lambda _: {"status": "registered"})


def _fake_setup_env(monkeypatch):
    """setup 的外部依赖全部换成假的：os 是 Windows、uv 可用、子进程步骤全成功、收尾 doctor 全绿。

    返回 _do 记录到的 (step 名, argv)，用来断言哪些安装步骤真的走了子进程。
    """
    monkeypatch.setattr(doctor, "os", _NtOs(os))
    monkeypatch.setattr(doctor, "_find_uv", lambda: "uv")
    monkeypatch.setattr(doctor, "_python32", lambda: {"ok": False})
    monkeypatch.setattr(doctor, "run", lambda: {"ok": True, "checks": []})
    calls = []

    def fake_do(steps, name, argv):
        steps.append({"step": name, "command": list(argv), "ok": True, "detail": ""})
        calls.append((name, list(argv)))
        return True

    monkeypatch.setattr(doctor, "_do", fake_do)
    return calls


def _fake_init(monkeypatch, result=None, exc=None):
    """把 parts.init_library 换成假的，返回记录到调用的列表。"""
    calls = []

    def fake(lib):
        calls.append(lib)
        if exc is not None:
            raise exc
        return result if result is not None else {"added": ["RESISTOR_VIRTUAL"], "skipped": 0, "failed": []}

    monkeypatch.setattr(doctor.parts, "init_library", fake)
    return calls


def _make_library(path, count, structs):
    """count 为 None 时不写 index.json；structs 是要存在的结构模板文件名。"""
    path.mkdir(parents=True, exist_ok=True)
    if count is not None:
        index = {f"PART{i}": {"file": f"p{i}.xml"} for i in range(count)}
        (path / "index.json").write_text(json.dumps(index), encoding="utf-8")
    struct_dir = path / parts.STRUCT
    struct_dir.mkdir(exist_ok=True)
    for name in structs:
        (struct_dir / name).write_text("<Item/>", encoding="utf-8")


def test_every_check_row_has_explicit_required():
    report = doctor.run()
    assert report["checks"]
    for row in report["checks"]:
        assert isinstance(row.get("required"), bool), row
    by_name = {c["name"]: c for c in report["checks"]}
    assert by_name["node_decoder"]["required"] is False
    others = [c for c in report["checks"] if c["name"] != "node_decoder"]
    assert others and all(c["required"] is True for c in others)


def test_node_decoder_failure_does_not_affect_ok(tmp_path, monkeypatch):
    _patch_paths_ok(tmp_path, monkeypatch)
    monkeypatch.setitem(doctor.CONFIG, "node_decoder", str(tmp_path / "no-such-decoder"))
    monkeypatch.setattr(doctor, "_python32", lambda: doctor._item("python32", True, "fake"))
    monkeypatch.setattr(doctor, "_capture_deps", lambda: doctor._item("capture_deps", True, "fake"))
    monkeypatch.setattr(doctor, "_library", lambda: doctor._item("library", True, "fake"))
    report = doctor.run()
    node = next(c for c in report["checks"] if c["name"] == "node_decoder")
    assert node["ok"] is False and node["required"] is False
    assert report["ok"] is True


def test_capture_deps_failure_breaks_ok(tmp_path, monkeypatch):
    """按当前契约 capture_deps 是必选项：缺截图依赖时 doctor 不 ok。"""
    _patch_paths_ok(tmp_path, monkeypatch)
    monkeypatch.setattr(doctor, "_python32", lambda: doctor._item("python32", True, "fake"))
    monkeypatch.setattr(doctor, "_library", lambda: doctor._item("library", True, "fake"))
    monkeypatch.setattr(doctor.importlib.util, "find_spec", lambda name: None)
    report = doctor.run()
    row = next(c for c in report["checks"] if c["name"] == "capture_deps")
    assert row["ok"] is False and row["required"] is True
    assert report["ok"] is False


def test_capture_deps_check_and_install_share_one_mapping(tmp_path, monkeypatch):
    """换掉 _CAPTURE_DEPS 后，检查缺的包和安装命令里的包必须一起变。"""
    fake = {"mod_a": "pkg-a", "mod_b": "pkg-b"}
    monkeypatch.setattr(doctor, "_CAPTURE_DEPS", fake)
    monkeypatch.setattr(doctor.importlib.util, "find_spec", lambda name: None)
    row = doctor._capture_deps()
    assert row["ok"] is False and "pkg-a" in row["detail"] and "pkg-b" in row["detail"]

    calls = _fake_setup_env(monkeypatch)
    monkeypatch.setitem(doctor.CONFIG, "library_dir", str(tmp_path / "lib"))
    _fake_init(monkeypatch)
    doctor.setup(capture=True)
    argv = next(argv for name, argv in calls if name == "capture deps")
    assert argv[-len(fake):] == list(fake.values())


@pytest.mark.parametrize("count,structs,ok", [
    (None, (), False),                              # 无索引
    (0, parts.REQUIRED_STRUCTS, False),             # 空索引（模板齐全也不行）
    (1, (), False),                                 # 有元件但缺模板
    (1, parts.REQUIRED_STRUCTS[1:], False),         # 缺部分模板
    (1, parts.REQUIRED_STRUCTS, True),              # 完整
])
def test_library_check_matches_readiness(tmp_path, monkeypatch, count, structs, ok):
    _make_library(tmp_path, count, structs)
    monkeypatch.setitem(doctor.CONFIG, "library_dir", str(tmp_path))
    row = doctor._library()
    assert row["ok"] is ok
    assert row["ok"] == parts.Library(tmp_path).readiness()["ok"]
    assert row["required"] is True
    if ok:
        assert "缺结构模板" not in row["detail"] and "1 种元件" in row["detail"]
    elif count:
        assert "缺结构模板" in row["detail"]


def test_library_check_reports_corrupt_index(tmp_path, monkeypatch):
    (tmp_path / "index.json").write_text("{oops", encoding="utf-8")
    monkeypatch.setitem(doctor.CONFIG, "library_dir", str(tmp_path))
    row = doctor._library()
    assert row["ok"] is False and "索引损坏" in row["detail"]


def test_setup_initializes_library_in_process(tmp_path, monkeypatch):
    calls = _fake_setup_env(monkeypatch)
    libdir = tmp_path / "lib"
    monkeypatch.setitem(doctor.CONFIG, "library_dir", str(libdir))
    inits = _fake_init(monkeypatch)
    result = doctor.setup()
    assert not hasattr(doctor, "_cli_argv")
    assert len(inits) == 1 and isinstance(inits[0], parts.Library) and str(inits[0].path) == str(libdir)
    step = next(s for s in result["steps"] if s["step"] == "parts init")
    assert step["ok"] is True and "command" not in step and "新增 1 种元件" in step["detail"]
    # “parts init” 没有也不会再走调用本包 CLI 的子进程
    assert "parts init" not in [name for name, _ in calls]
    assert all(not any("msim.py" in a or a == "multisim_cli" for a in argv) for _, argv in calls)
    assert result["ok"] is True


def test_setup_skips_init_when_library_ready(tmp_path, monkeypatch):
    _fake_setup_env(monkeypatch)
    libdir = tmp_path / "lib"
    _make_library(libdir, 1, parts.REQUIRED_STRUCTS)
    monkeypatch.setitem(doctor.CONFIG, "library_dir", str(libdir))
    inits = _fake_init(monkeypatch)
    result = doctor.setup()
    assert inits == []
    assert not [s for s in result["steps"] if s["step"] == "parts init"]


@pytest.mark.parametrize("count,structs", [
    (0, parts.REQUIRED_STRUCTS),     # index.json 在但是空的：老逻辑只看文件存在会跳过
    (1, ()),                         # 有索引但缺结构模板
])
def test_setup_inits_when_library_not_ready(tmp_path, monkeypatch, count, structs):
    """是否建库跟 doctor 一样按 readiness 判定，而不是只看 index.json 是否存在。"""
    _fake_setup_env(monkeypatch)
    libdir = tmp_path / "lib"
    _make_library(libdir, count, structs)
    monkeypatch.setitem(doctor.CONFIG, "library_dir", str(libdir))
    inits = _fake_init(monkeypatch)
    doctor.setup()
    assert len(inits) == 1


def test_setup_init_exception_enters_steps(tmp_path, monkeypatch):
    _fake_setup_env(monkeypatch)
    monkeypatch.setitem(doctor.CONFIG, "library_dir", str(tmp_path / "lib"))
    _fake_init(monkeypatch, exc=RuntimeError("boom"))
    result = doctor.setup()
    assert result["ok"] is False
    step = next(s for s in result["steps"] if s["step"] == "parts init")
    assert step["ok"] is False and "boom" in step["detail"] and "RuntimeError" in step["detail"]
    assert any("元件库初始化失败" in h for h in result["hints"])


def test_setup_init_partial_harvest_is_reported(tmp_path, monkeypatch):
    _fake_setup_env(monkeypatch)
    monkeypatch.setitem(doctor.CONFIG, "library_dir", str(tmp_path / "lib"))
    _fake_init(monkeypatch, result={"added": [], "skipped": 2, "failed": ["x.ms14: 解码失败"]})
    result = doctor.setup()
    step = next(s for s in result["steps"] if s["step"] == "parts init")
    assert step["ok"] is True and "采集失败" in step["detail"] and "解码失败" in step["detail"]
