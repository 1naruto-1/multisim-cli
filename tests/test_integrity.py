"""仿真前核对探针身份，仿真后拒绝截断的采样，尤其不能先导出一半的 CSV。"""
from pathlib import Path

import pytest

from multisim_cli import builder, parts, sim, structural, verify, xmlio
from multisim_cli.config import CONFIG


@pytest.fixture
def simulate(tmp_path, monkeypatch):
    monkeypatch.setitem(CONFIG, "work_dir", str(tmp_path / "work"))
    monkeypatch.setattr(sim.xmlio, "load", lambda _: None)
    monkeypatch.setattr(sim.xmlio, "save", lambda *_: None)
    monkeypatch.setattr(sim, "add_probes", lambda root, names, *_: {n: n.upper() for n in names})

    def run(results, **kw):
        def call(job, timeout):
            return {"results": [{"type": kind, "data": {"V": rows}, "missing": []} for kind, rows in results]}
        monkeypatch.setattr(sim.com, "call", call)
        return sim.run("test.ms14", ["v"], lib=object(), csv_dir=tmp_path, **kw)
    return run


@pytest.mark.parametrize("kind,options,rows", [
    ("tran", (0.01, 100000), [[0, 0.001], [0, 1]]),
    ("tran", (0.01, 100000), [[0.001, 0.01], [0, 1]]),
    ("tran", (0.01, None), [[0.01], [1]]),
    ("op", True, [[0, 1], [0.5, 1.5]]),
    ("op", True, [[0], [float("nan")]]),
    ("ac", (10, 1000, 10), [[10, 12.589254, 15.848932], [1, 1, 1], [0, 0, 0]]),
    ("ac", (10, 100, 10), [[10, 100], [1, 1], [0, 0]]),
    ("ac", (10, 1000, 1), [[10, 500, 1000], [1, 1, 1], [0, 0, 0]]),
])
def test_incomplete_analysis_rejected(simulate, tmp_path, kind, options, rows):
    with pytest.raises(ValueError):
        simulate([(kind, rows)], **{kind: options})
    assert not list(tmp_path.glob("*.csv"))


def test_missing_result_or_late_bad_channel_never_exports(simulate, tmp_path):
    for extra in ([], [("tran", [[0, 1], [1, 2]])]):
        with pytest.raises(ValueError):
            simulate([("ac", [[10, 100], [1, 2], [0, 0]]), *extra], ac=(10, 100, 1), tran=(2, None))
        assert not (tmp_path / "ac.csv").exists()


@pytest.mark.parametrize("duration", [0.01, 0.009998])
def test_native_transient_half_open_grid(simulate, tmp_path, duration):
    # Multisim 14.2, SetOutputRequest(method=2), 200 kHz: 最后一个采样在 9.995 ms。
    axis = [i / 200000 for i in range(2000)]
    simulate([("tran", [axis, [1] * len(axis)])], tran=(duration, 200000))
    assert (tmp_path / "tran.csv").read_text().splitlines()[-1].startswith("0.009995,")
    for bad in (axis[:-1], axis[:5] + axis[6:], [*axis[:-1], 0.009994], [*axis, 0.010005]):
        with pytest.raises(ValueError, match="时间轴"):
            simulate([("tran", [bad, [1] * len(bad)])], tran=(duration, 200000))


def test_non_decade_stop_and_adaptive_time(simulate):
    result = simulate([("ac", [[10, 100], [1, 2], [0, 0]]),
                       ("tran", [[0, .01, 1], [0, 2, 0]])],
                      ac=(10, 120, 1), ac_out="v", tran=(1, 2000))
    assert result["ac"]["points"] == 2
    assert result["tran"]["v"]["mean"] == pytest.approx(1)


@pytest.fixture
def probed_sample(tmp_path):
    lib = parts.Library()
    source = Path(CONFIG["samples_dir"]) / "PowerSupply.ms14"
    if not source.exists() or not lib.readiness()["ok"]:
        pytest.skip("需要含探针的官方样例和本地结构模板")
    return xmlio.load(source), lib, str(tmp_path / source.name)


@pytest.mark.multisim
def test_existing_native_probes_have_distinct_names(probed_sample):
    root, lib, path = probed_sample
    sim.add_probes(root, ["7"], lib, path)
    names = [n.get("LocalName") for n in root.iter("CiProbeExtComp")]
    assert len(set(names)) == len(names)
    with pytest.raises(ValueError, match="OutProbe"):
        sim.add_probes(root, ["7"], lib, path)


@pytest.mark.multisim
def test_inserted_probe_keeps_validated_coordinates_and_skips_claimed_ids(probed_sample, monkeypatch):
    root, lib, path = probed_sample
    old = next(root.iter("CIITProbeExtComponent"))
    next(root.iter("TotalProbeTriggers")).set("NextProbeID", old.get("UniqueID"))
    xmlio.ET.SubElement(root, "Item", {"CiID": "950000000"})
    point = (12345.6789, 2345.6789)
    monkeypatch.setattr(sim.Schematic, "wire_paths", lambda self: {"7": [[(0, point[1]), point]]})
    monkeypatch.setattr(sim.Schematic, "wired_pin_points", lambda *a, **k: {point})
    sim.add_probes(root, ["7"], lib, path)
    probe, = [x for x in root.iter("CIITProbeExtComponent") if x is not old]
    assert probe.get("UniqueID") != old.get("UniqueID")
    assert probe.get("CiProbeExtComp") != "950000000"
    assert tuple(float(probe.get("Transformer-M2" + k)) for k in "01") == point


@pytest.mark.multisim
def test_build_to_verify_with_only_com_mocked(tmp_path, monkeypatch):
    lib = parts.Library()
    sample = Path(CONFIG["samples_dir"]) / structural.RLC_SAMPLE
    if (not sample.is_file() or not lib.readiness()["ok"]
            or not all(lib.resolve(name) for name in ("DC_POWER", "RESISTOR_VIRTUAL", "GROUND"))):
        pytest.skip("需要本地样例、分压电路元件与结构模板")
    monkeypatch.setitem(CONFIG, "work_dir", str(tmp_path / "work"))
    # 从有 OutProbe 的官方电路构造空壳，测试旧前缀不会污染新电路。
    shell = structural.shell_from_blank(sample)
    assert not any(p.get("Prefix") == "&ASCOutProbe" for p in shell.iter("RefDesPrefixUsage"))
    original = lib.struct
    monkeypatch.setattr(lib, "struct", lambda name: shell if name == "shell.xml" else original(name))
    path = tmp_path / "divider.ms14"
    builder.build({"netlist": "V1 vin 0 DC 5 AC 1\nR1 vin out 1k\nR2 out 0 1k",
                   "output": str(path), "layout": {"V1": [90, 180], "R1": [270, 90],
                   "R2": [450, 180, 90], "GND": [[90, 360], [450, 360]]}}, lib)
    source = path.read_bytes()

    def analyze(job, timeout):
        target = xmlio.load(job["ms14"])
        assert len(list(target.iter("CiProbeExtComp"))) == 2
        analysis, = job["analyses"]
        assert analysis["frequency"] == 1000
        out, vin = analysis["outputs"]
        return {"results": [{"type": "ac", "data": {vin: [[1000], [1], [0]], out: [[1000], [.5], [0]]}}]}

    monkeypatch.setattr(sim.com, "call", analyze)
    result = verify.run(path, {"ac": {"input": "vin", "output": "out", "frequency": "1k",
                                     "gain": .5, "tolerance_pct": 1}})
    assert result["ok"] and source == path.read_bytes()


def test_single_frequency_does_not_invent_cutoffs(simulate):
    out = simulate([("ac", [[1234], [3], [4]])], frequency=1234, ac_out="v")["ac"]
    assert out["at"][0]["gain"] == 5
    assert out["at"][0]["phase_deg"] == pytest.approx(53.1301)
    assert "peak" not in out and "cutoff" not in out
    with pytest.raises(ValueError):
        simulate([("ac", [[1233], [3], [4]])], frequency=1234, ac_out="v")
