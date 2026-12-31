"""从数据绘制独立 SVG（不是 Multisim 仪器截图）。"""
import cmath
import math
from html import escape
from pathlib import Path

from .analysis import _unwrap
from .exports import indices, text_output

_COLORS = ("#1565a2", "#b64524", "#187260", "#7847ac", "#935b02", "#b32c67", "#028199", "#526718")


def validate_channels(count):
    if not 1 <= count <= len(_COLORS):
        raise ValueError("每幅波形图需要 1..8 个通道，请用 --nets 选择")


def _scale(values):
    lo, hi = min(values), max(values)
    pad = (hi - lo) * .06 if hi > lo else max(.05 * abs(lo), .1)
    return lo - pad, hi + pad


def _panel(svg, top, label, columns, x, xs, selected, logarithmic, markers):
    low, high = _scale([v for data in columns for v in data if v is not None] or [0])
    bottom = top + 224

    def ys(y):
        return bottom - 224 * (y - low) / (high - low)

    svg.append(f'<text x="92" y="{top-14}" font-weight="600">{label}</text>')
    for k in range(6):
        tick = low + (high - low) * k / 5
        y = ys(tick)
        tx = x[0] + (x[-1] - x[0]) * k / 5
        pos = xs(tx)
        svg.append(f'<path d="M92 {y:.2f}H926 M{pos:.2f} {top}V{bottom}" stroke="#dbe3eb"/>')
        svg.append(f'<text x="83" y="{y+4:.2f}" text-anchor="end">{tick:.4g}</text>')
        value = 10**tx if logarithmic else tx
        svg.append(f'<text x="{pos:.2f}" y="{bottom+20}" text-anchor="middle">{value:.4g}</text>')
    for values, color in zip(columns, _COLORS):
        points = []
        for i in selected:
            y = values[i]
            if y is not None:
                points.append(f"{xs(x[i]):.2f},{ys(y):.2f}")
            if (y is None or i == selected[-1]) and points:
                if len(points) == 1:
                    px, py = points[0].split(",")
                    svg.append(f'<circle cx="{px}" cy="{py}" r="3" fill="{color}"/>')
                else:
                    svg.append(f'<polyline fill="none" stroke="{color}" stroke-width="2" points="{" ".join(points)}"/>')
                points = []
    for x0, row, anchor, text in markers:
        svg.append(f'<path d="M{x0:.2f} {top}V{bottom}" stroke="#744424" stroke-dasharray="4 4"/>')
        svg.append(f'<text x="{x0:.2f}" y="{top-34-row*18}" text-anchor="{anchor}" fill="#744424">{text}</text>')


def _marker_labels(markers, xs):
    # 标注排在图外，频点相近时错行，不覆盖测得的曲线或彼此。
    ends, labels = [], []
    for name, freq in sorted(markers, key=lambda m: m[1]):
        x = xs(math.log10(freq))
        text = f"{name} {freq:.4g} Hz"
        width = len(text) * 8
        left = x if x + width <= 935 else x - width
        row = next((i for i, end in enumerate(ends) if end + 8 <= left), len(ends))
        if row == len(ends):
            if row >= 10:
                raise ValueError("图中频点标注过密，请减少 --at 频点或缩小扫频范围")
            ends.append(0)
        ends[row] = left + width
        labels.append((x, row, "start" if left == x else "end", escape(text)))
    return labels, len(ends)


def plot(path, axis, x, channels, *, markers=(), limit=None):
    if Path(path).suffix.lower() != ".svg":
        raise ValueError("--plot 需要 .svg 输出文件")
    validate_channels(len(channels))
    if len(x) < 2 or any(a >= b for a, b in zip(x, x[1:])):
        raise ValueError("绘图至少需要两个递增的横轴采样点")
    selected = indices(len(x), limit)
    frequency = axis.lower() in ("frequency", "freq")
    if frequency:
        if x[0] <= 0:
            raise ValueError("频率必须为正")
        x = [math.log10(v) for v in x]
        panels = [
            ("Magnitude (dB)", [[20 * math.log10(abs(v)) if v else None for v in data] for data in channels.values()]),
            ("Phase (°)", [_unwrap([math.degrees(cmath.phase(v)) for v in data]) for data in channels.values()]),
        ]
        title, xlabel = "Frequency response", "Frequency (Hz) · log"
    else:
        if any(v.imag for data in channels.values() for v in data):
            raise ValueError("复数波形需要频率轴，请导出 CSV 查看实部与虚部")
        panels = [("Amplitude", [[v.real for v in data] for data in channels.values()])]
        title, xlabel = "Waveform", "Time (s)" if axis.lower() == "time" else escape(axis)
    def xs(t):
        return 92 + 834 * (t - x[0]) / (x[-1] - x[0])

    labels, rows = _marker_labels(markers, xs)
    top = 92 + 20 * len(channels) + 18 * rows
    height = top + 312 * len(panels)
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="960" height="{height}" viewBox="0 0 960 {height}">',
           f'<title>{title}</title><desc>Multisim-CLI · plot of {len(selected)} of {len(x)} samples</desc>',
           '<rect width="100%" height="100%" fill="white"/>',
           '<g font-family="Segoe UI, sans-serif" font-size="12" fill="#223143">',
           f'<text x="92" y="32" font-size="19" font-weight="600">{title}</text>',
           f'<text x="926" y="32" text-anchor="end">Multisim-CLI · {len(selected)}/{len(x)} points</text>']
    for i, (name, color) in enumerate(zip(channels, _COLORS)):
        y = 55 + 20 * i
        svg.append(f'<path d="M92 {y}h25" stroke="{color}" stroke-width="3"/>')
        svg.append(f'<text x="126" y="{y+4}">{escape(name)}</text>')

    for i, (label, columns) in enumerate(panels):
        _panel(svg, top+312*i, label, columns, x, xs, selected, frequency, () if i else labels)
    svg.extend([f'<text x="509" y="{height-29}" text-anchor="middle">{xlabel}</text>', '</g></svg>'])
    with text_output(path) as file:
        file.write("\n".join(svg))
