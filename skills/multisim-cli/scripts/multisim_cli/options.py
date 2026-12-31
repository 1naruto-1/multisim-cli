"""单次运行、批处理和验收共用的仿真参数。"""
import json
import math
from pathlib import Path

from . import analysis, units


def load_request(path):
    # 默认 JSON 加载器静默覆盖同名键，可能把严格的验收条件或工程路径换掉。
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"实验配置中的重复键 {key!r}")
            result[key] = value
        return result

    path = Path(path)
    if path.stat().st_size > 1024**2:
        raise ValueError("实验配置超过 1 MiB")
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)


def number(value):
    if isinstance(value, bool) or not isinstance(value, (str, float, int)):
        raise ValueError(f"无效数值 {value!r}")
    result = units.parse_value(value)
    if not math.isfinite(result):
        raise ValueError(f"{value!r} 必须是有限数值")
    return result


def numbers(value, counts=None):
    tokens = value.split(",") if isinstance(value, str) else value if isinstance(value, list) else [value]
    if not tokens or (counts and len(tokens) not in counts):
        raise ValueError(f"参数 {value!r} 的个数不对")
    return [number(v) for v in tokens]


def net(name):
    if not isinstance(name, str) or not name.strip():
        raise ValueError("测量网络名不能为空")
    return name.strip().lower()


def options(spec, *, default_op=False):
    unknown = spec.keys() - {"op", "ac", "freq", "in", "out", "at", "tran", "nets"}
    if unknown:
        raise ValueError(f"未知仿真参数 {sorted(unknown)}")
    op = spec.get("op", default_op and not any(k in spec for k in ("ac", "freq", "tran")))
    if type(op) is not bool:
        raise ValueError("op 必须为布尔值")
    values = spec.get("nets", [])
    if isinstance(values, str):
        values = values.split(",")
    if not isinstance(values, list):
        raise ValueError("nets 应为列表或逗号分隔的网络名")
    nets = [net(n) for n in values]
    ac = tran = None
    frequency = number(spec["freq"]) if "freq" in spec else None
    if "ac" in spec:
        v = numbers(spec["ac"], (2, 3))
        if len(v) == 3 and not v[2].is_integer():
            raise ValueError("--ac 每十倍频点数必须为正整数")
        ac = (v[0], v[1], int(v[2]) if len(v) == 3 else 100)
    if "tran" in spec:
        v = numbers(spec["tran"], (1, 2))
        tran = (v[0], v[1] if len(v) > 1 else None)
    for key in ("in", "out"):
        if key in spec and (not isinstance(spec[key], str) or not spec[key].strip()):
            raise ValueError(f"--{key} 网络名不能为空")
    output = net(spec["out"]) if "out" in spec else None
    source = net(spec["in"]) if "in" in spec else None
    if output and not ac and frequency is None:
        raise ValueError("--out 只在 --ac 或 --freq 时使用")
    if (source or "at" in spec) and not output:
        raise ValueError("--in/--at 需要指定 --out 输出网络")
    if source and source == output:
        raise ValueError("传递函数的输入和输出必须是不同的网络")
    if "0" in (source, output):
        raise ValueError("交流读数不能指定地线 0")
    at = numbers(spec["at"]) if "at" in spec else []
    if at and (not ac or any(not ac[0] <= f <= ac[1] for f in at)):
        raise ValueError("--at 查询频率必须在 --ac 指定的扫频范围内")
    analysis.requests(op, ac, tran, frequency)
    return dict(nets=nets, op=op, ac=ac, frequency=frequency, tran=tran, ac_out=output, ac_in=source, at=at)
