import json
from pathlib import Path

import pytest

from multisim_cli import cli, experiments, sim, verify, xmlio

GOAL = {"ac": {"input": "vin", "output": "vout", "frequency": "1k", "gain": 10, "tolerance_pct": 5}}


def test_exact_gain_limit(monkeypatch):
    calls = []

    def run(source, **options):
        calls.append(options)
        return {"ac": {"kind": "transfer", "at": [{"f": 1000, "gain": 9.5}]}}
    monkeypatch.setattr(sim, "run", run)
    result = verify.run("case.ms14", GOAL)
    assert result["ok"] and result["checks"][0]["error_pct"] == pytest.approx(5)
    assert calls[0]["frequency"] == 1000 and calls[0]["ac_in"] == "vin"
    assert not verify.run("case.ms14", {"ac": dict(GOAL["ac"], tolerance_pct=4)})["ok"]


@pytest.mark.parametrize("goal", [{}, {"typo": 1}, {"ac": {}}, {"op": {"out": {"min": 2, "max": 1}}},
                                  {"ac": dict(GOAL["ac"], input="VOUT")},
                                  {"ac": dict(GOAL["ac"], tolerance_pct=100)},
                                  {"ac": dict(GOAL["ac"], gain=False)},
                                  {"ac": dict(GOAL["ac"], gain=1.7976931348623157e308)},
                                  {"ac": dict(GOAL["ac"], timout=1)}])
def test_bad_goal_cannot_simulate(goal, monkeypatch):
    monkeypatch.setattr(sim, "run", lambda *a, **k: pytest.fail("invalid goal dispatched"))
    with pytest.raises(ValueError):
        verify.run("c.ms14", goal)


def test_multiple_criteria_and_missing_metric(monkeypatch):
    goal = {"op": {"out": {"min": 3, "max": 4}},
            "tran": {"output": "out", "duration": "10m", "metric": "pp", "max": "100m"},
            "ac": {"input": "in", "output": "out", "start": 10, "stop": "10k",
                   "cutoff": "1k", "tolerance_pct": 5}}
    response = {"op": {"out": 3.5}, "tran": {"out": {"pp": .05}},
                "ac": {"kind": "transfer", "cutoff": [{"f": 1010}]}}
    monkeypatch.setattr(sim, "run", lambda *a, **kw: response)
    assert verify.run("rc.ms14", goal)["ok"]
    response["ac"]["cutoff"] = []
    report = verify.run("rc.ms14", goal)
    assert not report["ok"] and any(not c["ok"] for c in report["checks"])


def test_batch_paths_log_and_refuse_overwrite(tmp_path, monkeypatch):
    source = tmp_path / "c.ms14"
    source.write_bytes(b"original")
    manifest = tmp_path / "cases.json"
    manifest.write_text(json.dumps([{"path": source.name, "tran": "10m", "nets": ["out"]}]))
    out = tmp_path / "data"
    calls = []

    def run(path, **settings):
        path = Path(path)
        assert path != source and path.name == source.name and path.read_bytes() == b"original"
        assert settings["tran"][0] == .01 and settings["nets"] == ["out"]
        calls.append(path)
        return {"tran": {"out": {"pp": 5}}}
    monkeypatch.setattr(sim, "run", run)
    result = experiments.batch(manifest, out)
    assert result["ok"] and result["completed"] == 1
    assert (out / "run-0001" / "result.json").exists()
    assert [json.loads(s)["event"] for s in (out / "journal.jsonl").read_text().splitlines()] == [
        "intent", "measured", "finished"]
    with pytest.raises(FileExistsError):
        experiments.batch(manifest, out)
    assert len(calls) == 1 and source.read_bytes() == b"original"


def test_interrupted_batch_never_replays(tmp_path, monkeypatch):
    for name in ("one", "two"):
        (tmp_path / (name+".ms14")).write_bytes(b"input")
    manifest = tmp_path / "manifest.json"
    manifest.write_text('["one.ms14", "two.ms14"]')
    calls = []

    def fail(path, **options):
        calls.append(path)
        raise TimeoutError("dispatch uncertain")
    monkeypatch.setattr(sim, "run", fail)
    out = tmp_path / "work"
    with pytest.raises(TimeoutError):
        experiments.batch(manifest, out)
    assert len(calls) == 1
    assert "intent" in (out / "journal.jsonl").read_text() and "finished" not in (out / "journal.jsonl").read_text()


@pytest.mark.parametrize("bad", ['["one.ms14","./one.ms14"]', '["one.ms14",{"path":"two.ms14","typo":1}]',
                                  '["one.ms14",{"path":"two.ms14","tran":"-5"}]',
                                  '[{"path":"one.ms14","path":"two.ms14"}]', '[]'])
def test_batch_validation_before_dispatch(tmp_path, monkeypatch, bad):
    for name in ("one", "two"):
        (tmp_path / (name+".ms14")).write_bytes(b"input")
    manifest = tmp_path / "m.json"
    manifest.write_text(bad)
    monkeypatch.setattr(sim, "run", lambda *a, **k: pytest.fail("bad manifest dispatched"))
    with pytest.raises(ValueError):
        experiments.batch(manifest, tmp_path / "dest")


def _fixture(tmp_path):
    path = tmp_path / "rc.ms14"
    comps = []
    for ref, name, value in [("R1", "RESISTOR_VIRTUAL", 1000), ("C1", "CAPACITOR_VIRTUAL", 1e-6)]:
        comps.append(f"""<Item Class="CiComponent" CiID="{ref}"><CiComponent LocalName="&amp;ASC{ref}">
          <CiaCollString><strings><Item/><Item Value="&amp;ASC{name}"/></strings></CiaCollString>
          <CiaParamList><doubles><Item/><Item Value="{value}"/></doubles>
          <parameters><Item/><Item Value="&amp;ASC{value}"/></parameters></CiaParamList>
          </CiComponent></Item>""")
    xmlio.save(xmlio.parse_text('<Doc><CIITDiagram><Components><CODComposite/></Components>'
                                '<Elements><Item Class="CiCircuit"><CiCircuit/></Item>' + "".join(comps)
                                + '</Elements></CIITDiagram></Doc>'), path)
    return path


def test_sweep_and_tolerance_corners_read_back_each_copy(tmp_path, monkeypatch):
    path = _fixture(tmp_path)
    old = path.read_bytes()
    observed = []

    def readback(circuit, **kw):
        vals = [float(p.get("Value")) for p in xmlio.load(circuit).findall(".//doubles/Item[2]")]
        observed.append(vals)
        return {"op": {"out": vals[0]}}
    monkeypatch.setattr(sim, "run", readback)
    result = experiments.sweep(path, tmp_path / "values", "R1", values="1k,2k")
    assert result["completed"] == 2 and [row[0] for row in observed] == [1000, 2000]
    observed.clear()
    result = experiments.sweep(path, tmp_path / "corners", "R1,C1", tolerance="5,10")
    assert result["completed"] == 5
    assert sorted(row[0] for row in observed) == [950, 950, 1000, 1050, 1050]
    assert min(row[1] for row in observed) == pytest.approx(9e-7)
    assert result["ranges"]["op.out"] == {"min": 950, "max": 1050, "count": 5}
    assert len((tmp_path / "corners" / "summary.csv").read_text().splitlines()) == 6
    assert path.read_bytes() == old


@pytest.mark.parametrize("param,options", [("R2", {"values": "1k"}), ("R1", {"values": "1k,0"}),
                                           ("C1", {"tolerance": "100"}), ("C1,c1", {"tolerance": "2"})])
def test_bad_sweep_rejected_before_execution(tmp_path, monkeypatch, param, options):
    monkeypatch.setattr(sim, "run", lambda *a, **kw: pytest.fail("bad sweep dispatched"))
    with pytest.raises(ValueError):
        experiments.sweep(_fixture(tmp_path), tmp_path / "out", param, **options)


def test_single_frequency_summary_includes_measured_voltages(tmp_path, monkeypatch):
    monkeypatch.setattr(sim, "run", lambda *args, **kw: {
        "ac": {"channels": {"vout": {"f": 1000, "gain": 2, "phase_deg": -30}}}})
    result = experiments.sweep(_fixture(tmp_path), tmp_path / "freq", "R1", values="1k,2k",
                               settings={"freq": "1k", "nets": ["vout"]})
    assert result["ranges"]["ac.vout.gain"]["max"] == 2
    assert result["ranges"]["ac.vout.phase_deg"]["count"] == 2


def test_batch_and_sweep_cli_use_only_copies(tmp_path, monkeypatch, capsys):
    path = _fixture(tmp_path)
    original = path.read_bytes()
    manifest = tmp_path / "cases.json"
    manifest.write_text(json.dumps([{"path": path.name, "op": True}]))
    goals = tmp_path / "limits.json"
    goals.write_text(json.dumps({"op": {"out": {"min": 950, "max": 1020}}}))
    seen = []

    def measure(copy, **kw):
        assert copy != path and copy.name == path.name and copy.parent == kw["csv_dir"]
        r = experiments._values(xmlio.load(copy), ["R1"])["R1"]
        seen.append(r)
        return {"op": {"out": r}}

    monkeypatch.setattr(sim, "run", measure)
    cli.main(["batch", str(manifest), "--output", str(tmp_path / "batch")])
    assert json.loads(capsys.readouterr().out)["ok"]
    with pytest.raises(SystemExit) as ex:
        cli.main(["sweep", str(path), "--param", "R1", "--values", "1k,2k,990",
                  "--requirements", str(goals), "--output", str(tmp_path / "sweep")])
    assert ex.value.code == 2
    result = json.loads(capsys.readouterr().out)
    assert [run["ok"] for run in result["runs"]] == [True, False, True]
    assert seen == [1000, 1000, 2000, 990] and path.read_bytes() == original


def test_verify_cli_failed_goal_reports_measurements(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sim, "run", lambda *args, **kw: {
        "ac": {"kind": "transfer", "at": [{"f": 1000, "gain": 6}]}})
    path = tmp_path / "goal.json"
    path.write_text(json.dumps(GOAL))
    with pytest.raises(SystemExit) as ex:
        cli.main(["verify", "c.ms14", str(path)])
    assert ex.value.code == 2
    assert json.loads(capsys.readouterr().out)["checks"][0]["actual"] == 6
