"""核心功能的离线测试（不需要启动 Multisim）。运行：python -m pytest tests -q"""
import re
from pathlib import Path, PurePosixPath

import pytest

from multisim_cli import builder, check, codec, config, netlist, parts, router, sim, xmlio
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
    insts = netlist.parse("""* demo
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
    by = {i.refdes: i for i in insts}
    assert by["V1"].part == "AC_VOLTAGE" and by["V1"].source["freq"] == 1000 and by["V1"].source["ac"] == (1.0, 0.0)
    assert by["R1"].part == "RESISTOR_VIRTUAL" and by["R1"].nets == ["vin", "vout"]
    assert by["C1"].nets == ["vout", "0"]
    assert by["XU1"].part == "LM324AJ" and len(by["XU1"].nets) == 5
    assert by["U2"].named == {"GND": "0", "TRI": "t", "OUT": "o"}
    assert by["XSC1"].part == "SCOPE"
    assert by["XFG1"].params == {"WAVE": "SQUARE", "FREQ": "2k"}
    assert netlist.parse_value("1meg") == 1e6 and netlist.parse_value("10mV") == 0.01
    assert netlist.parse_value("1MHz") == 1e6 and netlist.parse_value("2.2M") == 2.2e6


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
    assert builder.eng(0.0001) == "100µ" and builder.eng(4700) == "4.7k" and builder.eng(-4700) == "-4.7k"
    assert builder.number("500us") == 5e-4 and builder.number("1.59kHz") == 1590 and builder.number("1V") == 1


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


def test_models_in():
    text = ("* amp\nQ1 c b e 2N3904\n.model 2N3904 NPN(IS=1e-14\n+BF=300)\n"
            ".subckt MYOP 1 2 3\nR1 1 2 1k\n.ends\n.end\n")
    m = netlist.models_in(text)
    assert m["2N3904"] == ".model 2N3904 NPN(IS=1e-14 BF=300)"
    assert m["MYOP"].startswith(".subckt MYOP 1 2 3") and m["MYOP"].endswith(".ends")
    assert {i.refdes for i in netlist.parse(text)} == {"Q1"}
    with pytest.raises(ValueError, match=".ends"):
        netlist.models_in(".subckt X 1 2\nR1 1 2 1k\n")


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
