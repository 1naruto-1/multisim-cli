"""从真实 CLI 解析到导出，只在 COM 边界注入确定的分析矩阵。"""
import csv
import json
import xml.etree.ElementTree as ET

from multisim_cli import cli, sim
from multisim_cli.config import CONFIG


def _run(capsys, *args, status=0):
    try:
        cli.main(list(map(str, args)))
    except SystemExit as exc:
        assert exc.code == status, capsys.readouterr()
    else:
        assert status == 0
    return json.loads(capsys.readouterr().out)


def test_raw_csv_svg_and_compare(tmp_path, capsys):
    source, table, plot = tmp_path / "input.raw", tmp_path / "wave.csv", tmp_path / "wave.svg"
    source.write_text("Plotname: Transient\nNo. Points: 3\nNo. Variables: 2\nVariables:\n"
                      "0 time time\n1 out voltage\nValues:\n0 0 0\n1 1 2\n2 2 3\n")
    doc = _run(capsys, "raw", source, "--csv", table, "--plot", plot, "--max-points", 2)
    assert doc["exported_points"] == 2 and doc["vectors"]["out"]["points"] == 3
    assert len(table.read_text().splitlines()) == 3 and ET.parse(plot).getroot().tag.endswith("svg")
    assert _run(capsys, "compare", table, table)["ok"]
    assert not _run(capsys, "compare", source, table, "--resample", status=2)["ok"]
    assert _run(capsys, "raw", source, "--csv", source, status=1)["code"] == "INVALID_INPUT"
    assert source.read_text().startswith("Plotname:")


def test_multisim_raw_uses_physical_channels_and_real_frequency_axis(tmp_path, capsys):
    src = tmp_path / "native.raw"
    csv_path, plot = tmp_path / "native.csv", tmp_path / "native.svg"
    data = ("Plotname: AC Analysis\nFlags: complex\nNo. Variables: 3\nNo. Points: 2\n"
            "Variables:\n0 n1 frequency frequency grid=3\n1 n2 voltage V(out)\n2 n3 current I(v1)\n"
            "Values:\n0 10,0 1,0 0,0\n1 100,0 0.5,-0.5 0,-1\n")
    src.write_text(data)
    result = _run(capsys, "raw", src, "--csv", csv_path, "--plot", plot)
    assert list(result["vectors"]) == ["frequency", "v(out)", "i(v1)"]
    assert "Magnitude (dB)" in plot.read_text(encoding="utf-8")
    assert csv_path.read_text().splitlines()[0] == "frequency,v(out)_real,v(out)_imag,i(v1)_real,i(v1)_imag"
    other = tmp_path / "wrong.raw"
    other.write_text(data.replace("V(out)", "V(unrelated)"))
    assert _run(capsys, "compare", src, other, status=1)["code"] == "INVALID_INPUT"


def test_ac_plot_uses_transfer_not_voltage(tmp_path, capsys, monkeypatch):
    monkeypatch.setitem(CONFIG, "work_dir", str(tmp_path / "work"))
    monkeypatch.setattr(sim.xmlio, "load", lambda _: None)
    monkeypatch.setattr(sim.xmlio, "save", lambda *_: None)
    monkeypatch.setattr(sim, "add_probes", lambda root, names, *_: {n: n.upper() for n in names})
    requested = []

    def call(job, timeout):
        spec, = job["analyses"]
        requested.append(spec)
        axis = [spec["frequency"]] if "frequency" in spec else [10, 100, 1000]
        return {"results": [{"type": "ac", "missing": [], "data": {
            "A": [axis, [2.] * len(axis), [0.] * len(axis)],
            "B": [axis, [4., 2., 1.][:len(axis)], [0.] * len(axis)]}}]}

    monkeypatch.setattr(sim.com, "call", call)
    args = ["sim", "rc.ms14", "--in", "a", "--out", "b"]
    dest = tmp_path / "bode.svg"
    result = _run(capsys, *args, "--ac", "10,1k,1", "--plot", dest, "--csv", tmp_path, "--max-points", 2)
    assert result["ac"]["peak"]["gain"] == 2 and result["ac"]["points"] == 3
    assert "b/a" in dest.read_text(encoding="utf-8") and "-3 dB" in dest.read_text(encoding="utf-8")
    with (tmp_path / "ac.csv").open() as file:
        assert [float(r["b_mag"]) for r in csv.DictReader(file)] == [4, 1]
    r = _run(capsys, *args, "--freq", "1k")
    assert requested[-1]["frequency"] == 1000 and r["ac"]["at"][0]["gain"] == 2
    r = _run(capsys, "sim", "rc.ms14", "--nets", "a,b", "--freq", "1k")
    assert r["ac"]["channels"]["a"]["gain"] == 2 and r["ac"]["channels"]["b"]["gain"] == 4


def test_invalid_sim_request_does_not_touch_com(capsys, monkeypatch, tmp_path):
    monkeypatch.setitem(CONFIG, "work_dir", str(tmp_path / "work"))
    monkeypatch.setattr(sim.xmlio, "load", lambda _: None)
    monkeypatch.setattr(sim.xmlio, "save", lambda *_: None)
    monkeypatch.setattr(sim, "add_probes", lambda root, nets, *_: {n: n.upper() for n in nets})
    calls = []
    monkeypatch.setattr(sim.com, "call", lambda *a, **kw: calls.append(a))
    occupied = tmp_path / "file"
    occupied.touch()
    for args in (["--op", "--nets", "v", "--csv", occupied],
                 ["--freq", "1k", "--in", "V", "--out", "v"],
                 ["--tran", "1m", "--nets", "a,b,c,d,e,f,g,h,i", "--plot", tmp_path / "wave.svg"]):
        report = _run(capsys, "sim", "test.ms14", *args, status=1)
        assert report["code"] == "INVALID_INPUT" and not calls


def test_duplicate_goal_keys_rejected(capsys, monkeypatch, tmp_path):
    doc = tmp_path / "limits.json"
    doc.write_text('{"op":{"out":{"min":1,"min":0}}}')
    calls = []
    monkeypatch.setattr(sim, "run", lambda *a, **kw: calls.append(a))
    result = _run(capsys, "verify", "rc.ms14", doc, status=1)
    assert result["code"] == "INVALID_INPUT" and not calls


def test_spice_reject_invalid_exports_before_dispatch(capsys, monkeypatch, tmp_path):
    circuit = tmp_path / "a.cir"
    circuit.write_text("test")
    calls = []
    monkeypatch.setattr(sim, "spice", lambda *a, **k: calls.append(a))
    for arg, bad in [("--csv", "wrong.svg"), ("--plot", "wrong.csv"), ("--max-points", 1)]:
        result = _run(capsys, "spice", circuit, "--cmd", "op", arg, bad, status=1)
        assert not result["ok"] and not calls
