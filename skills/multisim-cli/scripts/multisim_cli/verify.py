"""把指标编译成一次仿真请求；未测得的指标不能算通过。"""
import math
from dataclasses import dataclass

from . import sim
from .options import net, number, options


@dataclass(frozen=True)
class Criterion:
    path: tuple
    minimum: float | None
    maximum: float | None
    target: float | None = None

    def evaluate(self, result):
        actual = result
        for key in self.path:
            if isinstance(actual, dict):
                actual = actual.get(key)
            elif isinstance(actual, list) and isinstance(key, int) and key < len(actual):
                actual = actual[key]
            else:
                actual = None
                break
        valid = type(actual) in (float, int) and math.isfinite(actual)
        passed = valid and (self.minimum is None or actual >= self.minimum) and (
            self.maximum is None or actual <= self.maximum)
        row = {"metric": ".".join(map(str, self.path)), "actual": actual if valid else None,
               "min": self.minimum, "max": self.maximum, "ok": passed}
        if self.target is not None:
            row["target"] = self.target
            row["error_pct"] = abs(actual / self.target - 1) * 100 if valid else None
        if not valid:
            row["reason"] = "未取得所需指标"
        return row


def _bounds(path, rule):
    low = number(rule["min"]) if "min" in rule else None
    high = number(rule["max"]) if "max" in rule else None
    if (low is None and high is None) or (low is not None and high is not None and low > high):
        raise ValueError(f"{path} 需要有效的 min 或 max")
    return Criterion(path, low, high)


def _ac(spec, rule):
    source, output = net(rule.get("input")), net(rule.get("output"))
    spec.update({"in": source, "out": output})
    allowed = {"input", "output", "tolerance_pct"}
    if "frequency" in rule:
        allowed |= {"frequency", "gain"}
        spec["freq"] = number(rule["frequency"])
        target, path = number(rule.get("gain")), ("ac", "at", 0, "gain")
    else:
        allowed |= {"start", "stop", "points", "cutoff", "index"}
        spec["ac"] = [rule.get("start"), rule.get("stop"), rule.get("points", 100)]
        index = rule.get("index", 0)
        if type(index) is not int or index < 0:
            raise ValueError("cutoff 的 index 需为非负整数")
        target, path = number(rule.get("cutoff")), ("ac", "cutoff", index, "f")
    tol = number(rule.get("tolerance_pct"))
    if rule.keys() - allowed or target <= 0 or not 0 <= tol < 100:
        raise ValueError("ac 要求正目标值和 0..100（不含 100）的 tolerance_pct，不能混用增益和截止频率")
    low, high = target * (1 - tol / 100), target * (1 + tol / 100)
    if not math.isfinite(high) or low <= 0:
        raise ValueError("交流目标上下限超出数值范围")
    return Criterion(path, low, high, target)


def plan(requirements):
    if (not isinstance(requirements, dict) or not requirements or requirements.keys() - {"ac", "op", "tran"}
            or any(not isinstance(rule, dict) or not rule for rule in requirements.values())):
        raise ValueError("验收要求必须包含非空的 ac、op 或 tran 对象")
    spec = {"nets": []}
    checks = []
    if "op" in requirements:
        spec["op"] = True
        for name, rule in requirements["op"].items():
            if not isinstance(rule, dict) or rule.keys() - {"min", "max"}:
                raise ValueError("op 需要按网络名提供 min/max")
            spec["nets"].append(net(name))
            checks.append(_bounds(("op", net(name)), rule))
    if "tran" in requirements:
        rule = requirements["tran"]
        metric = rule.get("metric")
        if (rule.keys() - {"duration", "rate", "output", "metric", "min", "max"}
                or metric not in ("min", "max", "pp", "mean", "rms", "freq", "period")):
            raise ValueError("未知的 tran 验收字段或指标")
        output = net(rule.get("output"))
        spec["nets"].append(output)
        spec["tran"] = [rule.get("duration")] + ([rule["rate"]] if "rate" in rule else [])
        checks.append(_bounds(("tran", output, metric), rule))
    if "ac" in requirements:
        checks.append(_ac(spec, requirements["ac"]))
    if "0" in spec["nets"]:
        raise ValueError("不能验收地线 0")
    return options(spec), checks


def run(source, requirements, *, csv_dir=None, timeout=None):
    settings, checks = plan(requirements)
    data = sim.run(source, **settings, csv_dir=csv_dir, timeout=timeout)
    rows = [check.evaluate(data) for check in checks]
    return {"ok": all(c["ok"] for c in rows), "checks": rows, "measurements": data}
