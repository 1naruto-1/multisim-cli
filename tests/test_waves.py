import csv
import math
import xml.etree.ElementTree as ET

import pytest

from multisim_cli import waves
from multisim_cli.plot import plot


def test_compare_strict_or_opt_in_resampling(tmp_path):
    baseline = tmp_path / "expected.csv"
    signal = tmp_path / "actual.csv"
    baseline.write_text("time,x\n0,0\n1,1\n2,2\n")
    signal.write_text("time,x\n0,0\n2,2\n")
    with pytest.raises(ValueError, match="轴"):
        waves.compare(baseline, signal)
    result = waves.compare(baseline, signal, resample=True)
    assert result["ok"] and result["resampled"]
    signal.write_text("time,x\n0,0\n1,0\n2,2\n")
    result = waves.compare(baseline, signal)
    assert not result["ok"] and result["channels"]["x"]["worst_at"] == 1
    assert waves.compare(baseline, signal, atol=1)["ok"]


@pytest.mark.parametrize("bad", ["time,x\n1,1\n2,2", "time,x\n0,0\n0,1", "freq,x\n0,0\n2,2",
                                 "time,x\n0,nan\n2,2", "time,x\n0,1,2\n2,2", "time,y\n0,1\n2,2"])
def test_compare_invalid_or_extrapolated(tmp_path, bad):
    baseline = tmp_path / "expected.csv"
    signal = tmp_path / "actual.csv"
    baseline.write_text("time,x\n0,0\n2,2")
    signal.write_text(bad)
    with pytest.raises(ValueError):
        waves.compare(baseline, signal, resample=True)


def test_complex_raw_respects_phase(tmp_path):
    header = ("Plotname: AC Analysis\nFlags: complex\nNo. Variables: 2\nNo. Points: 2\n"
              "Variables:\n0 frequency frequency\n1 v(out) voltage\nValues:\n0 1 1,0\n1 10 ")
    a = tmp_path / "a.raw"
    b = tmp_path / "b.raw"
    a.write_text(header+"0,1")
    b.write_text(header+"0,-1")
    r = waves.compare(a, b)
    assert not r["ok"] and r["channels"]["v(out)"]["max_error"] == 2


def test_csv_decimation_and_svg(tmp_path):
    x = list(range(100))
    columns = {"a&<v>": x, "b": [math.sin(v) for v in x]}
    out = tmp_path / "wave.csv"
    waves.write_csv(out, "time", x, columns, 6)
    with out.open(newline="") as src:
        rows = list(csv.reader(src))
    assert len(rows) == 7 and rows[1][0] == "0" and rows[-1][0] == "99"
    path = tmp_path / "wave.svg"
    plot(path, "time", x, columns)
    svg = ET.parse(path)
    assert "a&<v>" in "".join(svg.getroot().itertext())
    assert len(svg.findall(".//{*}polyline")) == 2


def test_bode_markers_and_log_axis(tmp_path):
    path = tmp_path / "bode.svg"
    plot(path, "freq", [1, 10, 100], {"out/in": [1+0j, .5-.5j, .01-.1j]}, markers=[("cutoff", 10)])
    svg = ET.parse(path)
    text = "".join(svg.getroot().itertext())
    assert "dB" in text and "°" in text and "cutoff" in text
    points = svg.find(".//{*}polyline").get("points").split()
    x = [float(p.split(",")[0]) for p in points]
    assert 2*x[1] == pytest.approx(x[0]+x[2])
    # Marker labels must not be written on top of the measured traces.
    label = next(el for el in svg.findall(".//{*}text") if el.text.startswith("cutoff"))
    assert float(label.get("y")) < min(float(p.split(",")[1]) for p in points)
