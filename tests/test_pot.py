import pytest

from multisim_cli import builder, check, netlist, parts, xmlio


def test_three_explicit_pot_pins():
    inst = netlist.parse("POT RV1 in wiper 0 10k").instances[0]
    assert inst.part == "POTENTIOMETER_VIRTUAL" and inst.nets == ["in", "wiper", "0"]
    assert inst.percent == 50
    with pytest.raises(ValueError, match="重复"):
        netlist.parse("POT R5 a w 0 2k\nR5 w 0 1k")


@pytest.mark.parametrize("values", ["-5k", "0", "10k nan", "10k 101", "10k -1", "10k 1k", "10k 10 20"])
def test_invalid_pot(values):
    with pytest.raises(ValueError):
        netlist.parse("POT R5 a w b " + values)


@pytest.mark.multisim
@pytest.mark.parametrize("percent,angle", [(60, 90), (0, 0), (100, 270)])
def test_native_pot_roundtrip(tmp_path, percent, angle):
    lib = parts.Library()
    if not lib.resolve("POTENTIOMETER_VIRTUAL") or not lib.readiness()["ok"]:
        pytest.skip("需要本地 PowerSupply.ms14 元件与结构模板")
    out = tmp_path / "pot.ms14"
    spec = {"output": str(out), "netlist": f"V1 in 0 DC 5\nPOT RV1 in w 0 50k {percent}\nR1 w 0 1k",
            "layout": {"V1": [144, 216], "RV1": [360, 216, angle], "R1": [612, 216, 90], "GND": [[360, 450]]}}
    result = builder.build(spec, lib)
    root = xmlio.load(out)
    report = check.check_root(root, result["expected"])
    assert report["ok"], report["problems"]
    assert "RV1.2" in report["nets"]["w"]
    comp = next(x for x in root.iter("CiComponent") if x.get("LocalName") == "&ASCRV1")
    assert float(comp.findall(".//CiaParamList/doubles/Item")[5].get("Value")) == 50000
    assert any(x.get("Value", "").endswith(f";{percent:.6f};") for x in comp.iter("Item"))
    assert any(x.get("Output") == f"&ASC{percent} %" for x in root.iter("CIITVariableSymText"))
    readback = next(v for v in check.inspect(out)["components"] if v["refdes"] == "RV1")
    assert readback["wiper"] == f"{percent} %" and readback["value"] == "50k"
