"""波形导出和回归比较。显示才允许抽点；比较默认使用完整原始采样轴。"""
import csv
import math
from bisect import bisect_left
from pathlib import Path

from .exports import check_targets, indices, text_output
from .raw import read_raw


def write_csv(path, axis, x, columns, limit=None):
    if Path(path).suffix.lower() != ".csv":
        raise ValueError("CSV 输出文件需要 .csv 扩展名")
    if axis in columns or any(len(values) != len(x) for values in columns.values()):
        raise ValueError("CSV 列名冲突或数据长度不一致")
    with text_output(path) as file:
        writer = csv.writer(file)
        writer.writerow([axis, *columns])
        for i in indices(len(x), limit):
            writer.writerow([x[i], *(values[i] for values in columns.values())])


def _real_axis(values):
    if any(v.imag for v in values):
        raise ValueError("波形横轴不能是复数")
    return [v.real for v in values]


def _raw_table(vectors):
    axis, *names = vectors
    if not names:
        raise ValueError("至少需要横轴和一个波形通道")
    return axis, _real_axis(vectors[axis]), {k: vectors[k] for k in names}


def _scalar_fields(columns):
    result = {}
    for key, values in columns.items():
        if not result and key in ("frequency", "freq", "time"):
            pairs = [(key, _real_axis(values))]
        elif any(isinstance(v, complex) for v in values):
            pairs = [(key + "_real", [v.real for v in values]), (key + "_imag", [v.imag for v in values])]
        else:
            pairs = [(key, values)]
        for name, row in pairs:
            if name in result:
                raise ValueError(f"CSV 列名冲突：{name}")
            result[name] = row
    return result


def export_raw(vectors, source, csv_path=None, svg_path=None, limit=None):
    check_targets(source, csv_path, svg_path)
    count = len(next(iter(vectors.values())))
    summary = {k: {"points": len(v), "first": v[0], "last": v[-1]} for k, v in vectors.items()}
    result = {"vectors": summary, "exported_points": len(indices(count, limit))}
    if csv_path:
        fields = _scalar_fields(vectors)
        key = next(iter(fields))
        write_csv(csv_path, key, fields.pop(key), fields, limit)
        result["csv"] = str(csv_path)
    if svg_path:
        from .plot import plot
        plot(svg_path, *_raw_table(vectors), limit=limit)
        result["plot"] = str(svg_path)
    return result


def _load(path):
    if Path(path).suffix.lower() == ".raw":
        axis, x, channels = _raw_table(read_raw(path))
    else:
        with Path(path).open(encoding="utf-8-sig", newline="") as file:
            rows = csv.reader(file)
            header = next(rows, [])
            if len(header) < 2 or len(set(header)) != len(header) or not all(header):
                raise ValueError("CSV 缺少横轴或通道，或列名重复")
            columns = {k: [] for k in header}
            for row in rows:
                if len(row) != len(header):
                    raise ValueError("CSV 行宽不匹配")
                for values, token in zip(columns.values(), row):
                    v = float(token)
                    if not math.isfinite(v):
                        raise ValueError("CSV 包含非有限值")
                    values.append(v)
            axis = header[0]
            x, channels = columns.pop(axis), columns
    if not x or any(b <= a for a, b in zip(x, x[1:])):
        raise ValueError("比较轴必须非空且严格递增")
    return axis, x, channels


def _interpolate(axis, values, t):
    i = bisect_left(axis, t)
    if axis[i] == t:
        return values[i]
    factor = (t - axis[i-1]) / (axis[i] - axis[i-1])
    return values[i-1] * (1 - factor) + values[i] * factor


def compare(expected, actual, *, atol=1e-9, rtol=0., resample=False):
    """以基准文件为准做绝对/相对误差检查；复数直接按相量之差比较。"""
    if not all(math.isfinite(v) and v >= 0 for v in (atol, rtol)):
        raise ValueError("比较容差必须是有限非负数")
    axis, x, reference = _load(expected)
    other_axis, y, observed = _load(actual)
    if axis != other_axis or reference.keys() != observed.keys():
        raise ValueError("波形轴或通道名不一致")
    different = x != y
    if different and (not resample or x[0] < y[0] or x[-1] > y[-1]):
        raise ValueError("采样轴不一致；仅 --resample 允许插值，禁止外推")
    channels = {}
    for key, values in reference.items():
        actuals = observed[key]
        if different:
            actuals = [_interpolate(y, actuals, t) for t in x]
        errors = [abs(a - b) for a, b in zip(values, actuals)]
        if not all(math.isfinite(e) for e in errors):
            raise ValueError("误差超出数值范围")
        worst = max(range(len(x)), key=errors.__getitem__)
        channels[key] = {"ok": all(err <= atol + rtol * abs(v) for err, v in zip(errors, values)),
                         "max_error": errors[worst], "worst_at": x[worst]}
    return {"ok": all(c["ok"] for c in channels.values()), "axis": axis, "points": len(x),
            "atol": atol, "rtol": rtol, "resampled": different, "channels": channels}
