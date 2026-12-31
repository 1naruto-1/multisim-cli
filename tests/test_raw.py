import pytest

from multisim_cli import sim

HEADER = ("Title: x\nPlotname: Transient\nFlags: real\nNo. Variables: 2\nNo. Points: 2\n"
          "Variables:\n0 time time\n1 v(out) voltage\nValues:\n")


@pytest.mark.parametrize("body", ["0 0\n1\n1 2\n", "0 0 1\n8 1 2", "0 0 1\n1 1 nan", "0 0 1\n1 1 1 2",
                                  "0 0 1\n1 1 1,0", "0 0 1\n1 1 1e900", "0 0 1\n1 1 2\n2 2 4", ""])
def test_reject_incomplete_or_misaligned(tmp_path, body):
    path = tmp_path / "test.raw"
    path.write_text(HEADER + body)
    with pytest.raises(ValueError):
        sim.read_raw(path)


@pytest.mark.parametrize("old,new", [("1 v(out)", "2 v(out)"), ("v(out)", "TIME"), ("Points: 2", "Points: 1"),
                                      ("Flags: real", "Flags: complex"), ("Values:", "Binary:")])
def test_reject_invalid_metadata(tmp_path, old, new):
    path = tmp_path / "test.raw"
    path.write_text(HEADER.replace(old, new) + "0 0 1\n1 1 2")
    with pytest.raises(ValueError):
        sim.read_raw(path)


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "utf-16le"])
def test_packed_and_split_rows(tmp_path, encoding):
    path = tmp_path / "test.raw"
    path.write_text(HEADER + "0 0 0.5\n1 1\n0.6", encoding=encoding)
    assert sim.read_raw(path) == {"time": [0., 1.], "v(out)": [.5, .6]}


def test_native_labels_do_not_replace_unrelated_spice_names(tmp_path):
    path = tmp_path / "tran.raw"
    header = HEADER.replace("0 time time", "0 n1 time time").replace("1 v(out) voltage", "1 n2 voltage V(out)")
    data = "0 0 1\n1 1 2"
    path.write_text(header + data)
    assert list(sim.read_raw(path)) == ["time", "v(out)"]
    path.write_text(header.replace("n2 voltage V(out)", "n2 voltage grid=3") + data)
    assert list(sim.read_raw(path)) == ["time", "n2"]
    path.write_text(header.replace("n2 voltage V(out)", "n1 voltage V(out)") + data)
    with pytest.raises(ValueError):
        sim.read_raw(path)


def test_complex_with_real_frequency(tmp_path):
    path = tmp_path / "ac.raw"
    path.write_text(HEADER.replace("real", "complex").replace("time", "frequency") + "0 10 1,2\n1 100,0\n3,-4")
    assert sim.read_raw(path)["v(out)"] == [1+2j, 3-4j]
