"""核心功能的离线测试（不需要启动 Multisim）。运行：python -m pytest tests -q"""
import re
from pathlib import Path, PurePosixPath

import pytest

from multisim_cli import builder, check, codec, config, netlist, parts, router, sim, units, xmlio
from multisim_cli.config import CONFIG
from multisim_cli.parts import Library

SAMPLES = Path(CONFIG["samples_dir"])


def _needs(cond, reason):
    """需要本机 Multisim 环境：标 multisim 并在缺资源时跳过。"""
    def deco(f):
        return pytest.mark.multisim(pytest.mark.skipif(cond, reason=reason)(f))
    return deco


needs_samples = _needs(not SAMPLES.exists(), "没有 Multisim 示例")
needs_library = _needs(not (Library().path / "index.json").exists(), "元件库未建立")


@needs_samples
@pytest.mark.parametrize("name", ["LowPassFilter.ms14", "Up-DownCounter.ms14", "PowerSupply.ms14"])
def test_codec_roundtrip(name):
    raw = (SAMPLES / name).read_bytes()
    xml = codec.decode(raw)
    assert xml.startswith(b"<?xml")
    assert codec.decode(codec.encode(xml)) == xml


@needs_samples
@pytest.mark.parametrize("name", ["LowPassFilter.ms14", "Non-InvertingOpAmp.ms14", "PowerSupply.ms14"])
def test_sample_networks_across_multiple_nodes(name):
    report = check.check_file(SAMPLES / name)
    assert report["ok"], report["problems"]
    if name == "PowerSupply.ms14":
        assert report["nets"]["7"] == ["C1.1", "D1.V+", "R2.1", "U1.IN"]
    assert check.inspect(SAMPLES / name)["nets"] == report["nets"]


@needs_samples
def test_sample_missing_wires_cannot_pass_on_electrical_metadata_alone():
    root = xmlio.load(SAMPLES / "LowPassFilter.ms14")
    circuit = check.Circuit(root)
    expected = circuit.electrical_nets()
    assert len(expected["1"]) > 1
    wires = {w for w in circuit.wires.values() if circuit.node_names.get(w[0].get("Node")) == "1"}
    assert wires
    for parent in root.iter():
        for child in list(parent):
            if child in wires:
                parent.remove(child)
    report = check.check_root(root, expected)
    assert not report["ok"] and any("网络 1 " in p for p in report["problems"])


@needs_samples
def test_xml_roundtrip_all_samples():
    """解析再输出必须与 Multisim 写的 XML 逐字节相同（只去掉个别示例里非法的 NUL）。"""
    for f in sorted(SAMPLES.rglob("*.ms14")):
        text = codec.decode(f.read_bytes()).decode("utf-8").replace("\x00", "")
        assert xmlio.to_text(xmlio.parse_text(text)) == text, f.name


def test_implode_edge_cases():
    for data in (b"", b"a", b"ab", b"abc" * 3000, bytes(range(256)) * 20):
        assert codec.explode(codec.implode(data)) == data


def test_encode_multisection():
    assert codec.decode(codec.encode(b"ab" * 600_000)) == b"ab" * 600_000   # > 900000 会分两段


def test_netlist_parse():
    document = netlist.parse("""* demo
V1 vin 0 DC 0 AC 1 SIN(0 1 1k)
; 整行注释
R1 vin vout 4.7k ; 行内注释
C1 vout GND 0.1u
XU1 inp inn vp vn out LM324AJ
U2 LM555CN GND=0 TRI=t OUT=o
XSC1 vin vout 0 nc1 0 nc2 OSCILLOSCOPE
XFG1 a 0 b FGEN WAVE=SQUARE FREQ=2k
.end
""")
    by = {i.refdes: i for i in document.instances}
    assert document.models == {}
    assert by["V1"].part == "AC_VOLTAGE" and by["V1"].source["freq"] == 1000 and by["V1"].source["ac"] == (1.0, 0.0)
    assert by["R1"].part == "RESISTOR_VIRTUAL" and by["R1"].nets == ["vin", "vout"]
    assert by["C1"].nets == ["vout", "0"]
    assert by["XU1"].part == "LM324AJ" and len(by["XU1"].nets) == 5
    assert by["U2"].named == {"GND": "0", "TRI": "t", "OUT": "o"}
    assert by["XSC1"].part == "SCOPE"
    assert by["XFG1"].params == {"WAVE": "SQUARE", "FREQ": "2k"}
    assert netlist.parse_value is units.parse_value
    assert netlist.parse_value("1meg") == 1e6 and netlist.parse_value("10mV") == 0.01
    assert netlist.parse_value("1MHz") == 1e6 and netlist.parse_value("2.2M") == 2.2e6


def test_netlist_instrument_keyword_does_not_swallow_same_named_net():
    """网络名可以叫 scope/fgen；真正的仪器关键字按最后一次出现定位。"""
    document = netlist.parse("XSC1 vin scope 0 nc1 0 nc2 OSCILLOSCOPE\n")
    inst = document.instances[0]
    assert inst.part == "SCOPE" and inst.nets == ["vin", "scope", "0", "nc1", "0", "nc2"]


def test_parse_value_strict():
    """数字后面再跟数字是误输入，报错而不是静默截断。"""
    for bad in ("0x10", "1.2.3", "abc", "1k2"):
        with pytest.raises(ValueError):
            netlist.parse_value(bad)
    assert netlist.parse_value("50%") == 50 and netlist.parse_value(".5") == 0.5


def test_netlist_errors():
    with pytest.raises(ValueError):
        netlist.parse("R1 a b 1k\nR1 c d 2k")
    with pytest.raises(ValueError):
        netlist.parse("XSC1 a b c")
    with pytest.raises(ValueError):
        netlist.parse("U1 GND=0 VCC=v")
    with pytest.raises(ValueError):
        netlist.parse("Z1 a b 1k")
    with pytest.raises(ValueError):
        netlist.parse("V1 a b")


def test_strings():
    assert xmlio.uni("1kΩ") == "&UNI1k_uc103a9"
    assert xmlio.text("&UNI1_uc100b5F") == "1µF"
    assert xmlio.text(xmlio.uni("示波器输入")) == "示波器输入"
    assert xmlio.text(xmlio.uni("示波器输入通道一二三四五六")) == "示波器输入通道一二三四五六"   # >9 个分块转义
    assert units.eng(0.0001) == "100µ" and units.eng(4700) == "4.7k" and units.eng(-4700) == "-4.7k"
    assert units.parse_value("500us") == 5e-4 and units.parse_value("1.59kHz") == 1590 and units.parse_value("1V") == 1


def test_xml_attr_newline():
    """属性里的换行是 SPICE 模型的一部分：解析成字符引用，写回时还原为原字节。"""
    text = '<?xml version="1.0" encoding="ASCII"?>\n<root a="1\n2">\n<b t="x"/>\n</root>\n'
    assert xmlio.to_text(xmlio.parse_text(text)) == text


def test_router_helpers():
    assert router.simplify([(0, 0), (9, 0), (18, 0), (18, 9)]) == [(0, 0), (18, 0), (18, 9)]
    assert router.simplify([(0, 0), (9, 0), (0, 0)]) == [(0, 0)]
    rel = router.segment_relation
    assert rel((0, 0), (9, 0), (4, -9), (4, 9)) == "crossing"
    assert rel((0, 0), (9, 0), (9, 0), (9, 9)) == "touch"
    assert rel((0, 0), (9, 0), (3, 0), (6, 0)) == "overlap"
    assert rel((0, 0), (9, 0), (0, 9), (9, 9)) is None


def test_route_island_tree():
    """三引脚网络连成一棵树：两个引脚直连，第三个经结点接入。"""
    box = {"refdes": "U1", "x": 40, "y": -9, "width": 40, "height": 40}
    path = router.route((0, 0), (100, 0), [box])
    for a, b in zip(path, path[1:]):
        assert not router.crosses_box(a, b, (40, -9, 80, 31))
    conns = [{"x": 0, "y": 0, "refdes": "A", "direction": (1, 0)},
             {"x": 100, "y": 0, "refdes": "B", "direction": (-1, 0)},
             {"x": 50, "y": 90, "refdes": "C", "direction": (0, -1)}]
    edges, junctions, fallbacks = router.route_island(conns, [], [], [])
    assert fallbacks == 0 and len(junctions) == 1
    ends = {e["a"] for e in edges} | {e["b"] for e in edges}
    assert {("pin", i) for i in range(3)} <= ends


def test_check_geometry():
    assert check._cross((0, 0), (9, 0), (4, -9), (4, 9))
    assert not check._cross((0, 0), (9, 0), (9, 0), (9, 9))
    assert check._seg_in_box((0, 0), (20, 0), (5, -5, 15, 5))
    assert not check._seg_in_box((0, 0), (20, 0), (5, 5, 15, 15))


def test_sim_helpers():
    s = sim.tran_summary([0, 1, 2, 3, 4, 5], [-1, 1, -1, 1, -1, 1])
    assert s["max"] == 1 and s["min"] == -1 and s["pp"] == 2 and s["freq"] == 0.5
    assert sim._unwrap([170, -170]) == [170, 190]
    assert sim._interp_log([10, 100], [1, 2], 10 ** 1.5) == 1.5
    ac = sim.ac_summary([10, 100, 1000], [1 + 0j, 0.5 + 0j, 0.05 + 0j], at=(50,))
    assert ac["peak"]["f"] == 10 and ac["peak"]["dB"] == 0
    assert len(ac["cutoff"]) == 1 and 30 < ac["cutoff"][0]["f"] < 40
    assert abs(ac["at"][0]["gain"] - 0.6505) < 0.01


def test_read_raw(tmp_path):
    """SPICE ASCII raw：变量行是「序号 名称 类型 [标签]」，取名称；每点序号行后跟逐行单值。"""
    raw = tmp_path / "r.raw"
    raw.write_text(
        "Title: x\nPlotname: Transient\nFlags: real\nNo. Variables: 3\nNo. Points: 2\n"
        "Variables:\n\t0\ttime\ttime\tTime\n\t1\tv(vin)\tvoltage\tV(vin)\n\t2\tv(vout)\tvoltage\tV(vout)\n"
        "Values:\n\t0\t0\n\t0.5\n\t-0.5\n\t1\t1\n\t0.6\n\t-0.4\n", encoding="utf-8")
    v = sim.read_raw(raw)
    assert v["time"] == [0.0, 1.0] and v["v(vin)"] == [0.5, 0.6] and v["v(vout)"] == [-0.5, -0.4]


def test_parts_helpers():
    assert parts.spice_pin_order("D%tA %tK .MODEL", ["A", "K"]) == ["A", "K"]
    assert parts.spice_pin_order("X%tVS+ %tVOUT", ["VOUT", "VS+"]) == ["VS+", "VOUT"]
    assert parts.spice_pin_order("R%t1 %t2", ["1", "2", "NC"]) == ["1", "2", "NC"]
    assert parts.safe_name("a/b c+d.e") == "a_b_c+d.e"


def test_describe_scope_pin_order_from_registry():
    import xml.etree.ElementTree as ET
    part = ET.Element("Part", {"Name": "SCOPE", "Family": "INSTRUMENT", "Kind": "instrument",
                               "Source": "test", "SourceRef": "XSC1"})
    items = ET.SubElement(part, "Items")
    comp_item = ET.SubElement(items, "Item", {"Class": "CiComponent"})
    ET.SubElement(comp_item, "CiComponent")
    sym_item = ET.SubElement(items, "Item", {"Class": "CIITSymbolComp"})
    sym = ET.SubElement(sym_item, "CIITSymbolComp")
    objects = ET.SubElement(sym, "Objects")
    for name in reversed(("1", "2", "3", "4", "5", "6")):
        port_id = "port" + name
        port_item = ET.SubElement(items, "Item", {"Class": "CiPort", "CiID": port_id})
        ET.SubElement(port_item, "CiPort", {"LocalName": xmlio.asc(name)})
        pin_item = ET.SubElement(objects, "Item", {"Class": "CIITPinSymbolComp"})
        ET.SubElement(pin_item, "CIITPinSymbolComp", {"PortID": port_id})
    assert parts.describe(part)["pins"] == ["1", "2", "4", "3", "5", "6"]


RC = {
    "netlist": "V1 vin 0 DC 0 AC 1 SIN(0 1 1k)\nR1 vin vout 1k\nC1 vout 0 0.1u\nXSC1 vin vout 0 nc1 0 nc2 OSCILLOSCOPE\n",
    "layout": {"V1": [100, 260], "R1": [250, 180], "C1": [400, 260, 90], "XSC1": [560, 140],
               "GND": [[100, 350], [400, 350], [610, 230]]},
    "instruments": {"XSC1": {"timebase": "500us", "a_scale": "1V", "b_scale": "1V", "trigger": "none"}},
}


@needs_library
def test_build_and_check(tmp_path):
    spec = dict(RC, output=str(tmp_path / "rc.ms14"))
    r = builder.build(spec)
    report = check.check_file(r["ms14"], r["expected"])
    assert report["ok"], report["problems"]
    # 每个 junction owner 都要在 ReferencedComponents 里，否则 GUI 拖动元件会留下悬空结点
    root = xmlio.load(r["ms14"])
    referenced = {i.get("ID") for refs in root.iter("ReferencedComponents") for i in refs}
    owners = [i for i in root.iter("Item")
              if (p := i.find("./CODPinComp")) is not None and p.find("ConnectList") is not None
              and len(p.find("ConnectList").findall("./Item")) >= 2]
    assert owners and all(o.get("ID") in referenced for o in owners)
    assert report["nets"]["vout"] == ["C1.1", "R1.2", "XSC1.2"]
    info = check.inspect(r["ms14"])
    assert {c["refdes"] for c in info["components"]} == {"V1", "R1", "C1", "XSC1"}
    assert len(info["grounds"]) == 3
    r1 = next(c for c in info["components"] if c["refdes"] == "R1")
    assert r1["value"] == "1k" and abs(r1["pos"][0] - 250) < 9 and abs(r1["pos"][1] - 180) < 9
    assert info["instruments"]["XSC1"]["NI_EWB_TIMEBASE_SCALE_VALUE"] == "0.0005"
    assert any("nc1" in w for w in report["warnings"])


@needs_library
def test_check_warns_dangling_net(tmp_path):
    """网络只接了一个引脚（一般是打错了名）→ 警告；显式 dangling 也能过 expected 校验。"""
    spec = dict(RC, output=str(tmp_path / "rc.ms14"))
    r = builder.build(spec)
    report = check.check_file(r["ms14"], r["expected"])
    assert report["ok"]
    dangles = [w for w in report["warnings"] if "只有一个连接点" in w]
    assert len(dangles) == 2 and all(("nc1" in w or "nc2" in w) for w in dangles)


def test_library_corrupt_index(tmp_path):
    (tmp_path / "index.json").write_text("{oops", encoding="utf-8")
    with pytest.raises(ValueError, match="索引损坏"):
        parts.Library(tmp_path)
    (tmp_path / "index.json").write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="顶层必须是对象"):
        parts.Library(tmp_path)


def test_init_library_cleans_blank_when_extract_fails(tmp_path, monkeypatch):
    """空白壳只是初始化临时文件；结构提取失败也不能留在 _struct 里干扰重试。"""
    monkeypatch.setitem(parts.CONFIG, "samples_dir", str(tmp_path / "samples"))
    monkeypatch.setattr("multisim_cli.com.call",
                        lambda job, **kw: Path(job["out"]).write_text("blank", encoding="utf-8"))

    def fail_extract(samples, struct_dir, blank):
        raise RuntimeError("提取失败")
    monkeypatch.setattr("multisim_cli.structural.extract", fail_extract)
    with pytest.raises(RuntimeError, match="提取失败"):
        parts.init_library(parts.Library(tmp_path / "lib"))
    assert not (tmp_path / "lib" / parts.STRUCT / "blank.ms14").exists()


@pytest.mark.parametrize("indexed,templates,ok,missing", [
    (False, (), False, list(parts.REQUIRED_STRUCTS)),
    (True, (), False, list(parts.REQUIRED_STRUCTS)),
    (False, parts.REQUIRED_STRUCTS, False, []),
    (True, parts.REQUIRED_STRUCTS, True, []),
    (True, parts.REQUIRED_STRUCTS[1:], False, ["shell.xml"]),
])
def test_library_readiness_matrix(tmp_path, indexed, templates, ok, missing):
    import json
    if indexed:
        (tmp_path / "index.json").write_text(json.dumps({"X": {"file": "x.xml"}}), encoding="utf-8")
    struct_dir = tmp_path / parts.STRUCT
    struct_dir.mkdir()
    for name in templates:
        (struct_dir / name).write_text("<Item/>", encoding="utf-8")
    state = parts.Library(tmp_path).readiness()
    assert state["ok"] is ok
    assert state["count"] == (1 if indexed else 0)
    assert state["missing_struct"] == missing


def test_install_on_posix(monkeypatch):
    """samples/db 是 Windows 路径，得按 Windows 语义解析：POSIX 下整条 C:\\... 是单段文件名，
    取 parent 得 '.'，with_name 直接抛 ValueError（CI 非 Windows 矩阵踩过）。"""
    class _Posix(PurePosixPath):
        def is_dir(self): return False
        def is_file(self): return False

    monkeypatch.setattr(config, "Path", _Posix)
    exe, samples, db = config._install()
    assert exe.endswith("multisim.exe") and samples.endswith("samples") and db.endswith("MSCOMP_S.PRD")


def test_cli_parts_list_empty(tmp_path, monkeypatch, capsys):
    from multisim_cli import cli
    monkeypatch.setitem(CONFIG, "library_dir", str(tmp_path))
    cli.main(["parts", "list"])
    out = __import__("json").loads(capsys.readouterr().out)
    assert out["count"] == 0 and "parts init" in out["hint"]


def test_netlist_document_models():
    text = ("* amp\nQ1 c b e 2N3904\n.model 2N3904 NPN(IS=1e-14\n+BF=300)\n"
            ".subckt MYOP 1 2 3\nR1 1 2 1k\n.model INNER NPN()\n.ends\nR2 a b 2k\n.end\n")
    document = netlist.parse(text)
    models = document.models
    assert models["2N3904"] == ".model 2N3904 NPN(IS=1e-14 BF=300)"
    assert models["MYOP"].startswith(".subckt MYOP 1 2 3") and models["MYOP"].endswith(".ends")
    assert ".model INNER NPN()" in models["MYOP"]
    assert set(models) == {"2N3904", "MYOP"}
    assert {i.refdes for i in document.instances} == {"Q1", "R2"}
    with pytest.raises(ValueError, match=".ends"):
        netlist.parse(".subckt X 1 2\nR1 1 2 1k\n")


@needs_library
def test_build_model_override(tmp_path):
    spec = {"output": str(tmp_path / "bjt.ms14"),
            "netlist": "V1 vcc 0 DC 12\nQ1 vcc b 0 2N3904\nV2 b 0 DC 0.7\n",
            "layout": {"V1": [100, 200], "V2": [250, 200], "Q1": [400, 200], "GND": [[100, 300], [250, 300], [400, 300]]},
            "models": {"2N3904": ".model 2N3904 NPN(IS=1e-14 BF=42)"}}
    r = builder.build(spec)
    assert not r["warnings"] or all("没被任何元件用到" not in w for w in r["warnings"])
    root = xmlio.load(r["ms14"])
    card = next(el for el in root.iter("CiaCString") if ".MODEL" in (el.get("String") or "").upper())
    assert "BF=42" in xmlio.unasc(card.get("String"))


@needs_library
def test_model_override_by_part_name(tmp_path):
    """覆盖键支持元件名：LM324AJ 的内部模型卡叫 LM158_4，用户写的是元件名。"""
    if not Library().resolve("LM324AJ"):
        pytest.skip("库里没有 LM324AJ")
    spec = {"output": str(tmp_path / "ovr.ms14"),
            "netlist": "V1 vin 0 DC 1\nV2 vcc 0 DC 15\nXU1 vin vout vcc 0 vout LM324AJ\n"
                       ".subckt LM324AJ inp inn vsp vsm out\nE1 out vsm inp inn 10\n.ends\n",
            "layout": {"V1": [100, 260], "V2": [100, 100], "XU1": [350, 200],
                       "GND": [[100, 350], [350, 320]]}}
    r = builder.build(spec)
    assert not any("没被任何元件用到" in w for w in r["warnings"])
    root = xmlio.load(r["ms14"])
    card = xmlio.unasc(next(el.get("String") for el in root.iter("CiaCString")
                            if ".SUBCKT" in (el.get("String") or "").upper()))
    assert "E1 OUT VSM INP INN 10" in card.upper()
    assert not card.lstrip().upper().startswith(".SUBCKT LM324AJ")


def _card_defines(model, name):
    card = xmlio.unasc(model.find("Attributes/Item/CiaCString").get("String"))
    return re.search(rf"(?im)^\s*\.(?:SUBCKT|MODEL)\s+{re.escape(name)}\s", card) is not None


def test_rename_model_card():
    """卡片前有注释行也要改名；有 .SUBCKT 时改它而不是子电路里的 .MODEL。"""
    card = "&ASC* SUPPLY VOLTAGE: +/-15V\n.SUBCKT TL071__OPAMP__2 1 2 3 4 5\n.MODEL DX D(IS=800E-18)\n.ENDS"
    out = builder.rename_model_card(card, "TL071__OPAMP__1")
    assert out.startswith("&ASC* SUPPLY") and ".SUBCKT TL071__OPAMP__1 1 2 3 4 5" in out
    assert ".MODEL DX D(IS=800E-18)" in out
    assert builder.rename_model_card("&ASC.MODEL 1N4728A__ZENER__1 D(IS=5e-12)", "1N4728A__ZENER__2") \
        == "&ASC.MODEL 1N4728A__ZENER__2 D(IS=5e-12)"
    assert builder.rename_model_card("* c\n.model DX D\n.subckt OP 1 2\n.ends", "OP__OPAMP__3") \
        == "* c\n.model DX D\n.subckt OP__OPAMP__3 1 2\n.ends"


@needs_library
def test_same_part_twice_card_names(tmp_path):
    """TL084CN 的模型卡以注释开头：两个实例的 .SUBCKT 名都要跟各自的模型名一致，
    否则其中一个实例找不到子电路，被 Multisim 静默丢掉（输出恒为 0）。"""
    if not Library().resolve("TL084CN"):
        pytest.skip("库里没有 TL084CN")
    spec = {"output": str(tmp_path / "two.ms14"),
            "netlist": "V1 vin 0 DC 1\nXU1 vin o1 vcc vee o1 TL084CN\nXU2 vin o2 vcc vee o2 TL084CN\n"
                       "V2 vcc 0 DC 12\nV3 0 vee DC 12\n",
            "layout": {"V1": [150, 300], "XU1": [350, 250], "XU2": [350, 450], "V2": [600, 250], "V3": [600, 450],
                       "GND": [[150, 400], [600, 350], [600, 560]]}}
    root = xmlio.load(builder.build(spec)["ms14"])
    models = [m for m in root.iter("CiModel") if xmlio.unasc(m.get("LocalName")).startswith("TL071")]
    assert len(models) == 2
    for m in models:
        assert _card_defines(m, xmlio.unasc(m.get("LocalName"))), xmlio.unasc(m.get("LocalName"))


@needs_library
def test_model_override_with_leading_comment(tmp_path):
    """spec 的 models 覆盖文本以注释开头时，.subckt 名同样要改成实例的模型名。"""
    if not Library().resolve("LM324AJ"):
        pytest.skip("库里没有 LM324AJ")
    spec = {"output": str(tmp_path / "ovr.ms14"),
            "netlist": "V1 vin 0 DC 1\nV2 vcc 0 DC 15\nXU1 vin vout vcc 0 vout LM324AJ\n",
            "layout": {"V1": [100, 260], "V2": [100, 100], "XU1": [350, 200],
                       "GND": [[100, 350], [350, 320]]},
            "models": {"LM324AJ": "* 理想放大\n.subckt LM324AJ inp inn vsp vsm out\nE1 out vsm inp inn 10\n.ends"}}
    root = xmlio.load(builder.build(spec)["ms14"])
    model = next(m for m in root.iter("CiModel") if xmlio.unasc(m.get("LocalName")).startswith("LM158_4"))
    assert _card_defines(model, xmlio.unasc(model.get("LocalName")))


@needs_library
def test_check_catches_miswire(tmp_path):
    """把一根 vout 导线改接到 vin 的引脚上，自检必须报出来。"""
    spec = dict(RC, output=str(tmp_path / "bad.ms14"))
    r = builder.build(spec)
    root = xmlio.load(r["ms14"])
    c = check.Circuit(root)
    vin_pin = next(k for k, it in c.items.items() if it.get("Class") == "CODPinComp"
                   and any(w[0].get("Connect1") == k or w[0].get("Connect2") == k for w in c.wires.values()
                           if c.nodes[w[0].get("Node")][0].get("LocalName") == "&ASCvin"))
    wire = next(w for w in c.wires.values() if c.nodes[w[0].get("Node")][0].get("LocalName") == "&ASCvout")
    wire[0].set("Connect1", vin_pin)
    xmlio.save(root, r["ms14"])
    assert not check.check_file(r["ms14"])["ok"]


@needs_library
def test_probe_nets(tmp_path):
    """--nets 缺省时探测全部有导线的网络；显式给 0 时跳过并告警。"""
    spec = dict(RC, output=str(tmp_path / "rc.ms14"))
    root = xmlio.load(builder.build(spec)["ms14"])
    nets, warn = sim.probe_nets(root, [])
    assert set(nets) == {"vin", "vout"} and not warn
    nets, warn = sim.probe_nets(root, ["VIN", "0", "vout"])
    assert nets == ["vin", "vout"] and warn


def test_codec_rejects_bad_container():
    data = codec.encode(b"abc")
    assert codec.decode(data) == b"abc"
    with pytest.raises(ValueError, match="截断|无效"):
        codec.decode(data[:-1])
    with pytest.raises(ValueError, match="末尾多出"):
        codec.decode(data + b"x")
    with pytest.raises(ValueError, match="DCL Implode"):
        codec.explode(b"")


def test_eng_normalized():
    assert units.eng(999_999) == "1M" and units.eng(-999_999) == "-1M"
    assert units.eng(999_949) == "999.9k" and units.eng(0.0001) == "100µ"


def test_netlist_rejects_ambiguous_input():
    for text in (
        "V1 a 0 SIN(0 1 1k) PULSE(0 1 0 1u 1u 1m 2m)",
        "V1 a 0 SIN(0 1 1k 0 0 0 9)",
        "R1 a b 1k EXTRA MORE",
        "XFG1 a 0 b FGEN WAVE",
        "U1 LM555CN GND=0 GND=1",
    ):
        with pytest.raises(ValueError):
            netlist.parse(text)


def test_ac_summary_exact_cutoff():
    level = 1 / 2 ** 0.5
    ac = sim.ac_summary([10, 20, 40], [1 + 0j, level + 0j, 0.1 + 0j])
    assert ac["cutoff"][0]["f"] == 20


def test_tran_summary_interpolated_frequency():
    import math
    t = [i * 0.01 for i in range(400)]
    v = [math.sin(2 * math.pi * x + 0.2) for x in t]
    assert abs(sim.tran_summary(t, v)["freq"] - 1) < 0.01


def test_tran_summary_time_weighted_on_irregular_grid():
    """自适应步长下按采样点平均会把密集区间重复计权。"""
    s = sim.tran_summary([0, 2, 3], [0, 0, 3])
    assert s["mean"] == 0.5
    assert s["rms"] == 1


def test_tran_summary_rejects_bad_time_axis():
    for t in ([0, 0], [0, 1, 0.5], [0, float("nan")], [0, float("inf")]):
        with pytest.raises(ValueError, match="时间"):
            sim.tran_summary(t, [0] * len(t))
    with pytest.raises(ValueError, match="电压"):
        sim.tran_summary([0, 1], [0, float("nan")])


def test_tran_summary_single_point():
    s = sim.tran_summary([2], [-3])
    assert s["mean"] == -3 and s["rms"] == 3 and s["freq"] is None


def test_library_load_returns_independent_copy(tmp_path):
    import json
    (tmp_path / "index.json").write_text(json.dumps({"X": {"file": "x.xml"}}), encoding="utf-8")
    (tmp_path / "x.xml").write_text("<Part><Items/></Part>", encoding="utf-8")
    lib = parts.Library(tmp_path)
    first = lib.load("X")
    first.set("Changed", "1")
    assert lib.load("X").get("Changed") is None


def test_library_normalizes_inline_model_cards(tmp_path):
    """Multisim 会把粘在器件卡后的 .model 当成函数，采集模板加载时先分行。"""
    import json
    (tmp_path / "index.json").write_text(json.dumps({"SWB": {"file": "swb.xml"}}), encoding="utf-8")
    (tmp_path / "swb.xml").write_text(
        '<Part><Items><Item><CiaSpiceTmpltExprt String="s%p a b smdl%p .model smdl%p SW() X1 a b SUB .SUBCKT SUB a b"/></Item></Items></Part>',
        encoding="utf-8")
    template = parts.Library(tmp_path).load("SWB").find(".//CiaSpiceTmpltExprt")
    assert template.get("String") == "s%p a b smdl%p\n.model smdl%p SW() X1 a b SUB\n.SUBCKT SUB a b"
    assert ".model smdl%p" in (tmp_path / "swb.xml").read_text(encoding="utf-8")
    assert "\n.model" not in (tmp_path / "swb.xml").read_text(encoding="utf-8")


def _reference_bitstream(tokens):
    out = bytearray(b"\x01\x06")
    acc = nbits = 0
    for code, bits in tokens:
        acc |= code << nbits
        nbits += bits
        while nbits >= 8:
            out.append(acc & 0xFF)
            acc >>= 8
            nbits -= 8
    if nbits:
        out.append(acc & 0xFF)
    return bytes(out)


def test_implode_bitstream_matches_independent_writer():
    literal_only = b"abcdefg"
    tokens = [codec._LIT_TOKEN[b] for b in literal_only] + [codec._LEN_TOKEN[519]]
    assert codec.implode(literal_only) == _reference_bitstream(tokens)

    repeated = b"abcabc"
    tokens = [codec._LIT_TOKEN[b] for b in b"abc"]
    tokens += [codec._LEN_TOKEN[3], codec._DIST_TOKEN[2], codec._LEN_TOKEN[519]]
    assert codec.implode(repeated) == _reference_bitstream(tokens)


def test_python32_probe_failure_is_reported(tmp_path, monkeypatch):
    import subprocess
    from multisim_cli import doctor
    exe = tmp_path / "python.exe"
    exe.write_text("", encoding="utf-8")
    monkeypatch.setitem(doctor.CONFIG, "python32", str(exe))

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], kwargs.get("timeout"))

    monkeypatch.setattr(doctor.subprocess, "run", timeout)
    row = doctor._python32()
    assert row["ok"] is False and "无法运行" in row["detail"]


def test_length_lookup_covers_every_match_prefix():
    assert all(entry is not None for entry in codec._LEN_FULL[1::2])
