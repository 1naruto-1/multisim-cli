"""解析电路网表（SPICE 写法 + 少量扩展），得到要放置的元件实例和内联模型。

支持的行：
    R/C/L   R1 a b 1k                       电阻 / 电容 / 电感
    V       V1 a 0 DC 12 | DC 0 AC 1 SIN(0 1 1k) | PULSE(0 5 0 1u 1u 1m 2m)
    I       I1 a 0 DC 1m
    POT     POT RV1 a wiper b 10k [百分比]
    D/Q/M/J D1 a k 1N4148    Q1 c b e 2N3904    M1 d g s b 2N7000
    X/U     XU1 n1 n2 ... LM324AJ           按 `parts show` 的引脚顺序
            U1 LM555CN GND=0 TRI=n1 ...     按引脚名连接（引脚多的芯片更清楚）
    仪器    XSC1 A+ B+ A- T+ B- T- OSCILLOSCOPE
            XFG1 + COM - FGEN WAVE=SQUARE FREQ=1k AMPLITUDE=2 OFFSET=0
            XBP1 IN+ IN- OUT+ OUT- BODE
            XMM1 + - MULTIMETER
注释用 * 开头，.end 及其它点命令忽略；+ 开头的行接在上一行后面。
parse() 单遍返回 NetlistDocument：顶层实例在 instances，顶层 .model 和完整 .subckt...ends 在 models；
subckt 内的实例不进 instances，里面的 .model 也只作为 subckt 文本的一部分。
网络名不区分大小写，0 和 gnd 都是地。
"""
import math
import re
from dataclasses import dataclass, field

from . import instruments, units

parse_value = units.parse_value  # 兼容旧调用；包内新代码直接用 units

NODE_COUNT = {"R": 2, "C": 2, "L": 2, "V": 2, "I": 2, "D": 2, "Q": 3, "J": 3, "M": 4}


def net_name(token: str) -> str:
    t = token.strip()
    return "0" if t.lower() in ("0", "gnd") else t.lower()


@dataclass
class Instance:
    refdes: str
    part: str                       # 元件库名称
    nets: list = field(default_factory=list)       # 位置写法
    named: dict = field(default_factory=dict)      # 引脚名写法 {引脚: 网络}
    value: str | None = None        # R/C/L 数值
    source: dict | None = None      # 电源参数 {"type": "dc"/"sin"/"pulse", ...}
    params: dict = field(default_factory=dict)     # 仪器参数，如 XFG 的 WAVE/FREQ
    line: str = ""
    percent: float | None = None


@dataclass
class NetlistDocument:
    instances: list[Instance]
    models: dict[str, str]


def _logical_lines(text: str):
    lines = []
    for raw in text.splitlines():
        s = raw.split(";", 1)[0].strip()         # SPICE 里 ; 起是行内注释
        if not s or s.startswith("*"):
            continue
        if s.startswith("+") and lines:
            lines[-1] += " " + s[1:].strip()
        else:
            lines.append(s)
    return lines


def _source(rest: str, refdes: str) -> dict:
    """解析电压/电流源的 DC / AC / SIN / PULSE 部分。"""
    text = rest.strip()
    if not text:
        raise ValueError(f"{refdes}: 电源要写明参数，如 `DC 12` / `DC 0 AC 1 SIN(0 1 1k)` / `PULSE(0 5 0 1u 1u 1m 2m)`")
    out = {"type": "dc", "dc": 0.0, "ac": None}
    sin = re.search(r"(?i)\bsin\s*\(([^)]*)\)", text)
    pulse = re.search(r"(?i)\bpulse\s*\(([^)]*)\)", text)
    if sin and pulse:
        raise ValueError(f"{refdes}: SIN 和 PULSE 只能选一种")
    m = sin
    if m:
        args = [units.parse_value(a) for a in m.group(1).replace(",", " ").split()]
        if not 3 <= len(args) <= 6:
            raise ValueError(f"{refdes}: SIN 需要 3..6 个参数 (偏置 峰值 频率 [延时 [阻尼 [相位]]])")
        out.update(type="sin", offset=args[0], amplitude=args[1], freq=args[2],
                   delay=args[3] if len(args) > 3 else 0.0, damping=args[4] if len(args) > 4 else 0.0,
                   phase=args[5] if len(args) > 5 else 0.0)
        text = text[:m.start()] + text[m.end():]
    m = pulse
    if m:
        args = [units.parse_value(a) for a in m.group(1).replace(",", " ").split()]
        if len(args) != 7:
            raise ValueError(f"{refdes}: PULSE 需要 7 个参数 (低 高 延时 上升 下降 脉宽 周期)")
        out.update(type="pulse", pulse=args)
        text = text[:m.start()] + text[m.end():]
    m = re.search(r"(?i)\bac\s+(\S+)(?:\s+([+-]?[\d.]+))?", text)
    if m:
        out["ac"] = (units.parse_value(m.group(1)), float(m.group(2)) if m.group(2) else 0.0)
        text = text[:m.start()] + text[m.end():]
    m = re.search(r"(?i)\bdc\s+(\S+)", text)
    if m:
        out["dc"] = units.parse_value(m.group(1))
        text = text[:m.start()] + text[m.end():]
    leftover = text.split()
    if leftover and out["type"] == "dc" and len(leftover) == 1:
        out["dc"] = units.parse_value(leftover[0])      # V1 a 0 12
    elif leftover:
        raise ValueError(f"{refdes}: 无法识别的电源参数 {' '.join(leftover)!r}")
    return out


def _instance(line: str) -> Instance:
    tokens = line.split()
    if tokens[0].upper() == "POT":
        if len(tokens) not in (6, 7) or not re.fullmatch(r"[a-zA-Z][\w-]*", tokens[1]):
            raise ValueError("电位器写成 POT RV1 端1 滑片 端2 阻值 [百分比]")
        resistance = units.parse_value(tokens[5])
        pct = float(tokens[6]) if len(tokens) == 7 else 50.
        if not math.isfinite(resistance) or resistance <= 0 or not 0 <= pct <= 100:
            raise ValueError("电位器阻值必须为正且滑片位置在 0..100 之间")
        return Instance(tokens[1], "POTENTIOMETER_VIRTUAL", [net_name(n) for n in tokens[2:5]],
                        value=tokens[5], percent=pct, line=line)
    ref = tokens[0]
    key = ref.upper()
    inst = Instance(refdes=ref, part="", line=line)
    spec = instruments.for_refdes(ref)
    if spec is not None:
        matches = [i for i, t in enumerate(tokens) if t.upper() in spec.keywords]
        idx = matches[-1] if matches else None
        if idx is None:
            keyword = sorted(spec.keywords)[0]
            raise ValueError(f"{ref}: 仪器行要以 {keyword} 结尾，例如 {line} {keyword}")
        inst.part = spec.part
        inst.nets = [net_name(t) for t in tokens[1:idx]]
        for t in tokens[idx + 1:]:
            k, sep, v = t.partition("=")
            if not sep or not k or v == "":
                raise ValueError(f"{ref}: 仪器参数要写成 名称=值，收到 {t!r}")
            inst.params[k.upper()] = v
    elif key[0] in "RCL" and not key.startswith("LED"):
        if len(tokens) < 4:
            raise ValueError(f"{ref}: 写成 {ref} 节点1 节点2 数值")
        inst.part = {"R": "RESISTOR_VIRTUAL", "C": "CAPACITOR_VIRTUAL", "L": "INDUCTOR_VIRTUAL"}[key[0]]
        inst.nets = [net_name(t) for t in tokens[1:3]]
        inst.value = tokens[3]
        units.parse_value(inst.value)
        if len(tokens) > 5:
            raise ValueError(f"{ref}: 数值后最多再跟一个库元件名，多余参数 {' '.join(tokens[5:])!r}")
        if len(tokens) > 4:
            inst.part = tokens[4]          # 指定库元件，例如电解电容
    elif key[0] in "VI":
        inst.nets = [net_name(t) for t in tokens[1:3]]
        inst.source = _source(" ".join(tokens[3:]), ref)
        kind = inst.source["type"]
        if key[0] == "V":
            inst.part = {"dc": "DC_POWER", "sin": "AC_VOLTAGE", "pulse": "PULSE_VOLTAGE"}[kind]
        else:
            if kind != "dc":
                raise ValueError(f"{ref}: 电流源目前只支持 DC")
            inst.part = "DC_CURRENT"
    elif key[0] in "DQJM":
        n = NODE_COUNT[key[0]]
        if len(tokens) != n + 2:
            raise ValueError(f"{ref}: 写成 {ref} {' '.join(['节点'] * n)} 型号")
        inst.nets = [net_name(t) for t in tokens[1:n + 1]]
        inst.part = tokens[n + 1]
    elif key[0] in "XU" or key.startswith("LED"):
        body = tokens[1:]
        if any("=" in t for t in body):
            names = [t for t in body if "=" not in t]
            if len(names) != 1:
                raise ValueError(f"{ref}: 引脚名写法应为 {ref} 型号 引脚=网络 ...")
            inst.part = names[0]
            for t in body:
                if "=" in t:
                    pin, _, net = t.partition("=")
                    if pin in inst.named:
                        raise ValueError(f"{ref}: 引脚 {pin} 重复连接")
                    inst.named[pin] = net_name(net)
        else:
            if len(body) < 2:
                raise ValueError(f"{ref}: 写成 {ref} 节点... 型号")
            inst.part = body[-1]
            inst.nets = [net_name(t) for t in body[:-1]]
    else:
        raise ValueError(f"不支持的元件行：{line}")
    return inst


def parse(text: str) -> NetlistDocument:
    instances, models, seen, subckt = [], {}, set(), []
    for line in _logical_lines(text):
        low = line.lower()
        if subckt:
            subckt.append(line)
            if low.startswith(".ends"):
                models[subckt[0].split()[1]] = "\n".join(subckt)
                subckt = []
            continue
        if low.startswith(".subckt"):
            if len(line.split()) < 2:
                raise ValueError(f"无法识别的 .subckt 行：{line}")
            subckt = [line]
            continue
        if low.startswith(".model"):
            fields = line.split(None, 2)
            if len(fields) < 3:
                raise ValueError(f"无法识别的 .model 行：{line}")
            models[fields[1]] = line
            continue
        if line.startswith("."):
            continue
        inst = _instance(line)
        ref = inst.refdes
        key = ref.upper()
        if key in seen:
            raise ValueError(f"位号重复：{ref}")
        seen.add(key)
        instances.append(inst)
    if subckt:
        raise ValueError(f".subckt {subckt[0].split()[1]} 没有 .ends 收尾")
    return NetlistDocument(instances, models)
