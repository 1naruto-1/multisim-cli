"""使用 COM 返回的行格式验证数值与任务隔离，不依赖安装 Multisim。"""
from pathlib import Path

import pytest

from multisim_cli import com, sim
from multisim_cli.config import CONFIG


@pytest.fixture
def analyze(tmp_path, monkeypatch):
    monkeypatch.setitem(CONFIG, "work_dir", str(tmp_path / "work"))
    monkeypatch.setattr(sim.xmlio, "load", lambda path: None)
    monkeypatch.setattr(sim.xmlio, "save", lambda root, path: path.write_text("probe"))
    monkeypatch.setattr(sim, "add_probes", lambda root, nets, lib, path: {n: n.upper() for n in nets})
    files = []

    def run(data, **options):
        def call(job, timeout):
            path = Path(job["ms14"])
            files.append(path)
            assert path.read_text() == "probe"
            names = job["analyses"][0]["outputs"]
            return {"results": [{"type": "ac", "data": data, "missing": sorted(set(names) - set(data)),
                                 "last_error": "probe missing"}]}

        monkeypatch.setattr(com, "call", call)
        return sim.run(options.pop("source", "rc.ms14"), [], lib=object(), ac=(10, 100, 1),
                       ac_out="out", at=[100], **options)

    run.files = files
    return run


SIGNAL = [[10, 100], [6, 4], [0, 0]]


@pytest.mark.parametrize("data", [
    {"OUT": SIGNAL}, {"IN": SIGNAL}, {}, {"OUT": SIGNAL, "IN": [[], [], []]},
    {"OUT": SIGNAL, "IN": [[10, 100], [0, 1], [0, 0]]},
])
def test_transfer_requires_both_probes_and_nonzero_input(analyze, data):
    with pytest.raises(ValueError, match="输入|输出"):
        analyze(data, ac_in="IN")


def test_voltage_and_transfer_are_distinct(analyze):
    voltage = analyze({"OUT": SIGNAL})["ac"]
    assert voltage["kind"] == "voltage" and voltage["at"][0]["gain"] == 4
    transfer = analyze({"OUT": SIGNAL, "IN": [[10, 100], [0, 0], [2, 2]]}, ac_in="In")["ac"]
    assert transfer["kind"] == "transfer"
    assert transfer["at"][0]["gain"] == 2
    assert transfer["at"][0]["phase_deg"] == pytest.approx(-90)


@pytest.mark.parametrize("at", [1, 101, float("nan"), float("inf")])
def test_ac_never_relabels_a_sweep_endpoint(at):
    with pytest.raises(ValueError, match="范围"):
        sim.ac_summary([10, 100], [1, 2], at=[at])


@pytest.mark.parametrize("axis,h", [([], []), ([10], [1, 2]), ([0], [1]), ([10, 10], [1, 2]),
                                    ([20, 10], [1, 2]), ([float("inf")], [1]), ([10], [complex(0, float("nan"))])])
def test_ac_rejects_invalid_samples(axis, h):
    with pytest.raises(ValueError):
        sim.ac_summary(axis, h)


@pytest.mark.parametrize("rows", [
    [[10, 200], [1, 2], [0, 0]], [[10, 100], [1], [0, 0]], [[10, 100], [1, 2, 3], [0, 0]],
    [[10, 100], [1, 2], [float("inf"), 0]],
])
def test_transfer_never_zips_misaligned_samples(analyze, rows, tmp_path):
    with pytest.raises(ValueError):
        analyze({"OUT": SIGNAL, "IN": rows}, ac_in="in", csv_dir=tmp_path)
    assert not (tmp_path / "ac.csv").exists()


def test_mismatched_transient_times_not_written_as_one_csv(tmp_path, monkeypatch):
    monkeypatch.setitem(CONFIG, "work_dir", str(tmp_path / "work"))
    monkeypatch.setattr(sim.xmlio, "load", lambda path: None)
    monkeypatch.setattr(sim.xmlio, "save", lambda root, path: None)
    monkeypatch.setattr(sim, "add_probes", lambda *args: {"x": "X", "y": "Y"})
    rows = {"X": [[0, 1], [1, 2]], "Y": [[0, 2], [3, 4]]}
    monkeypatch.setattr(com, "call", lambda job, timeout: {"results": [
        {"type": "tran", "data": rows, "missing": []}]})
    with pytest.raises(ValueError, match="时间轴"):
        sim.run("a.ms14", ["x", "y"], tran=(2, 1), csv_dir=tmp_path, lib=object())
    assert not (tmp_path / "tran.csv").exists()


def test_ac_export_uses_raw_channels_not_transfer_values(analyze, tmp_path):
    import csv
    analyze({"OUT": SIGNAL, "IN": [[10, 100], [0, 0], [2, 2]]}, ac_in="in", csv_dir=tmp_path)
    with (tmp_path / "ac.csv").open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 2
    assert float(rows[1]["out_mag"]) == 4 and float(rows[1]["in_phase_deg"]) == 90


def test_probe_preserves_filename_and_cleans_every_job(analyze):
    analyze({"OUT": SIGNAL}, source="a/rc.ms14")
    analyze({"OUT": SIGNAL}, source="b/rc.ms14")
    assert len({p.parent for p in analyze.files}) == 2
    assert all(p.name == "rc.ms14" and not p.parent.exists() for p in analyze.files)


def test_spice_results_survive_subsequent_jobs(tmp_path, monkeypatch):
    if " " in str(tmp_path):
        pytest.skip("Multisim 命令行引擎的目录不能含空格")
    monkeypatch.setitem(CONFIG, "work_dir", str(tmp_path / "work"))

    def call(job, timeout):
        work = Path(job["work"])
        work.mkdir(exist_ok=True, parents=True)
        raw = work / "result.raw"
        raw.write_text("Plotname: Transient\nNo. Variables: 1\nNo. Points: 1\n"
                       "Variables:\n0 time time\nValues:\n0 " + job["netlist"])
        return {"raw": str(raw), "log": ""}

    monkeypatch.setattr(com, "call", call)
    first, second = (sim.spice(n, []) for n in ("1", "2"))
    assert first["raw"] != second["raw"]
    assert sim.read_raw(first["raw"]) == {"time": [1.0]}
