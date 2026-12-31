"""在计算峰值、传递函数或导出数据前校验采样轴与各通道。"""
import cmath
import math
from bisect import bisect_left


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
