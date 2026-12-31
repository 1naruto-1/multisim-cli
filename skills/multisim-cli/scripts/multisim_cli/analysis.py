"""在计算峰值、传递函数或导出数据前校验采样轴与各通道。"""
import cmath
import math
from bisect import bisect_left


MAX_POINTS = 1_000_000


def requests(op=False, ac=None, tran=None, frequency=None):
    jobs = []
    if op:
        jobs.append({"type": "op"})
    if ac is not None:
        start, stop, points = ac
        if (frequency is not None or not 0 < start < stop or not math.isfinite(stop)
                or type(points) is not int or not 1 <= points <= 10000):
            raise ValueError("--ac 需要递增的正频率和 1..10000 个点/十倍频，不能与 --freq 同用")
        if not 1 <= _intervals(start, stop, points) < MAX_POINTS:
            raise ValueError("交流扫描范围过窄或点数超限")
        jobs.append({"type": "ac", "start": start, "stop": stop, "points": points})
    if frequency is not None:
        if not math.isfinite(frequency) or frequency <= 0:
            raise ValueError("--freq 需要有限正频率")
        jobs.append({"type": "ac", "frequency": frequency})
    if tran is not None:
        duration, rate = tran
        if not math.isfinite(duration) or duration <= 0:
            raise ValueError("--tran 时长必须是有限正数")
        rate = 2000 / duration if rate is None else rate
        if not math.isfinite(rate) or not 1 <= duration * rate < MAX_POINTS:
            raise ValueError("--tran 采样率无效或采样点数超限")
        jobs.append({"type": "tran", "time": duration, "rate": rate})
    if not jobs:
        raise ValueError("至少选一种分析：--op / --ac / --freq / --tran")
    return jobs


def _intervals(start, stop, points):
    return math.floor(points * (math.log10(stop) - math.log10(start)) + 1e-9)


def _check_axis(job, axis):
    if job["type"] == "op":
        if len(axis) != 1:
            raise ValueError("直流工作点应恰好返回一个采样点")
    elif job["type"] == "tran":
        duration, rate = job["time"], job["rate"]
        if len(axis) < 2 or abs(axis[0]) > min(1e-12, duration * 1e-7):
            raise ValueError("瞬态时间轴起点不为零或样本不足")
        if not math.isclose(axis[-1], duration, rel_tol=1e-7):
            # Multisim 14.2 可返回 [0, duration) 的等间隔采样；不放宽对截断数据的检查。
            count = math.ceil(duration * rate - 1e-9)
            if len(axis) != count or any(not math.isclose(t, i / rate, rel_tol=1e-8)
                                         for i, t in enumerate(axis)):
                raise ValueError("瞬态时间轴未覆盖请求时长或采样网格不完整")
    elif "frequency" in job:
        if len(axis) != 1 or not math.isclose(axis[0], job["frequency"], rel_tol=1e-9):
            raise ValueError("单频交流分析返回了错误的频点")
    else:
        start, stop, ppd = job["start"], job["stop"], job["points"]
        if len(axis) != _intervals(start, stop, ppd) + 1 or any(
                not math.isclose(x, 10 ** (math.log10(start) + i / ppd), rel_tol=1e-7)
                for i, x in enumerate(axis)):
            raise ValueError("交流分析的频率轴或点数与请求不符")


def validate_results(jobs, results, outputs):
    if not isinstance(results, list) or len(jobs) != len(results):
        raise ValueError("仿真分析结果不完整")
    checked = {}
    for job, result in zip(jobs, results):
        kind = job["type"]
        data = result.get("data")
        if (result.get("type") != kind or result.get("missing") or result.get("timed_out")
                or not isinstance(data, dict) or set(data) != set(outputs.values())):
            raise ValueError(f"{kind} 分析输入/输出探针数据不完整：{result.get('missing')} {result.get('last_error', '')}")
        expected = {"ac": (3,), "op": (1, 2), "tran": (2,)}[kind]
        traces = {}
        for net, name in outputs.items():
            rows = data[name]
            if (not isinstance(rows, list) or len(rows) not in expected or not rows[0]
                    or len(rows[0]) > MAX_POINTS or any(len(row) != len(rows[0]) for row in rows)
                    or any(type(v) not in (float, int) or not math.isfinite(v) for row in rows for v in row)):
                raise ValueError(f"{kind} 分析输出 {net} 的数据矩阵无效")
            _check_axis(job, rows[0])
            if kind == "tran" and traces and rows[0] != next(iter(traces.values()))[0]:
                raise ValueError("瞬态分析各网络的时间轴不一致")
            traces[net] = rows
        checked[kind] = traces
    return checked


def _validate_frequency(freq):
    if not freq or any(not math.isfinite(f) or f <= 0 for f in freq) or any(
            a >= b for a, b in zip(freq, freq[1:])):
        raise ValueError("交流频率序列必须非空、严格递增且都是有限正数")


def ac_samples(data):
    """COM 返回频率、实部、虚部三行；不同步的通道不能按下标相除或写进同一张表。"""
    freq = next(iter(data.values()))[0]
    _validate_frequency(freq)
    traces = {}
    for name, rows in data.items():
        if rows[0] != freq:
            raise ValueError(f"交流分析 {name} 与其他网络的频率轴不一致")
        if len(rows[1]) != len(freq) or len(rows[2]) != len(freq):
            raise ValueError(f"交流分析 {name} 的实部、虚部与频率序列长度不一致")
        values = [complex(r, i) for r, i in zip(rows[1], rows[2])]
        if any(not math.isfinite(abs(v)) for v in values):
            raise ValueError(f"交流分析 {name} 含非有限数值")
        traces[name] = values
    return freq, traces


def _interp_log(f, y, x):
    """对数频率轴上线性插值，不外推或借用端点值。"""
    if not f[0] <= x <= f[-1]:
        raise ValueError(f"查询频率 {x:g} Hz 超出实际扫频范围 [{f[0]:g}, {f[-1]:g}] Hz")
    i = bisect_left(f, x)
    if f[i] == x:
        return y[i]
    a, b = math.log10(f[i - 1]), math.log10(f[i])
    t = (math.log10(x) - a) / (b - a)
    return y[i - 1] + t * (y[i] - y[i - 1])


def _unwrap(phases):
    out, offset = [], 0.0
    for k, p in enumerate(phases):
        if k:
            d = p + offset - out[-1]
            offset -= 360 * round(d / 360)
        out.append(p + offset)
    return out


def ac_summary(freq, h, at=()):
    """幅频/相频要点：峰值（谐振频率）、-3 dB 频率及其相位、指定频率处的增益和相位。"""
    _validate_frequency(freq)
    if len(h) != len(freq) or any(not math.isfinite(abs(v)) for v in h):
        raise ValueError("交流数据必须与频率序列等长且都是有限数值")
    mag = [abs(v) for v in h]
    phase = _unwrap([math.degrees(cmath.phase(v)) for v in h])
    k = max(range(len(mag)), key=mag.__getitem__)
    level = mag[k] / math.sqrt(2)
    cutoffs = []
    if mag[0] == level:
        cutoffs.append(freq[0])
    for i in range(len(mag) - 1):
        a, b = mag[i] - level, mag[i + 1] - level
        if a * b < 0:
            t = (level - mag[i]) / (mag[i + 1] - mag[i])
            fc = 10 ** (math.log10(freq[i]) + t * (math.log10(freq[i + 1]) - math.log10(freq[i])))
            cutoffs.append(max(freq[i], min(fc, freq[i + 1])))
        elif b == 0 and a != 0:
            cutoffs.append(freq[i + 1])

    def point(x):
        g = _interp_log(freq, mag, x)
        return {"f": x, "gain": g, "dB": 20 * math.log10(g) if g > 0 else None, "phase_deg": _interp_log(freq, phase, x)}

    return {"peak": {"f": freq[k], "gain": mag[k], "dB": 20 * math.log10(mag[k]) if mag[k] > 0 else None},
            "cutoff": [point(x) for x in cutoffs], "at": [point(x) for x in at]}


def tran_summary(t, v):
    """按时间积分求平均和 RMS；采样点间线性插值，并用过均值上升沿估计频率。"""
    if len(t) != len(v) or not v:
        raise ValueError("瞬态数据的时间和电压序列不能为空且长度一致")
    if any(not math.isfinite(x) for x in t) or any(b <= a for a, b in zip(t, t[1:])):
        raise ValueError("瞬态时间序列必须严格递增且都是有限数值")
    if any(not math.isfinite(x) for x in v):
        raise ValueError("瞬态电压序列必须都是有限数值")
    n = len(v)
    if n == 1:
        mean, mean_square = v[0], v[0] * v[0]
    else:
        duration = t[-1] - t[0]
        mean = math.fsum((t[i + 1] - t[i]) * (v[i] + v[i + 1]) / 2 for i in range(n - 1)) / duration
        # 线性区间内 ∫v²dt = Δt(a² + ab + b²)/3；直接对平方值做梯形积分会系统性偏高
        mean_square = math.fsum((t[i + 1] - t[i]) * (v[i] ** 2 + v[i] * v[i + 1] + v[i + 1] ** 2) / 3
                                for i in range(n - 1)) / duration
    rms = math.sqrt(max(0.0, mean_square))
    crossings = []
    for i in range(n - 1):
        a, b = v[i] - mean, v[i + 1] - mean
        if a < 0 <= b:
            frac = -a / (b - a)             # 采样点之间线性插值，避免频率随采样相位偏移
            crossings.append(t[i] + frac * (t[i + 1] - t[i]))
    period = (crossings[-1] - crossings[0]) / (len(crossings) - 1) if len(crossings) > 1 else None
    return {"max": max(v), "min": min(v), "pp": max(v) - min(v), "mean": mean, "rms": rms,
            "period": period, "freq": 1 / period if period else None}
