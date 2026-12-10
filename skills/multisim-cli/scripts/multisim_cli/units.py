"""数值解析与工程记数。"""
import math
import re

_SUFFIX = {"t": 1e12, "g": 1e9, "meg": 1e6, "k": 1e3, "": 1.0, "m": 1e-3, "u": 1e-6, "µ": 1e-6,
           "n": 1e-9, "p": 1e-12, "f": 1e-15}
_NUM = re.compile(r"^([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?)(meg|[tgkmuµnpf]?)[^\d\s]*$", re.I)


def parse_value(token) -> float:
    """数值：4.7k、100n、1meg、10mV（尾部单位字符忽略，但不能再含数字——0x10、1k2 报错而非静默截断）。

    与 Multisim 界面一致区分大小写：M 是兆（1MHz、1MΩ），m 是毫；meg 不分大小写都是兆。
    """
    if isinstance(token, (int, float)):
        return float(token)
    m = _NUM.match(str(token).strip())
    if not m:
        raise ValueError(f"无法识别的数值 {token!r}")
    suffix = m.group(2)
    return float(m.group(1)) * (1e6 if suffix == "M" else _SUFFIX[suffix.lower()])


def eng(value: float, micro="µ") -> str:
    """工程记数：0.0001 → 100µ，4700 → 4.7k。"""
    if value == 0:
        return "0"
    exp = int(math.floor(math.log10(abs(value)) / 3)) * 3
    exp = max(-15, min(12, exp))
    mant = value / 10 ** exp
    text = f"{mant:.4g}"
    if abs(float(text)) >= 1000 and exp < 12:      # 999999 → 1M，而不是 1000k
        exp += 3
        mant /= 1000
        text = f"{mant:.4g}"
    prefix = {-15: "f", -12: "p", -9: "n", -6: micro, -3: "m", 0: "", 3: "k", 6: "M", 9: "G", 12: "T"}[exp]
    return text + prefix
