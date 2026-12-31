"""导线与探针位置的纯几何校验（仅标准库，不依赖 XML 或 Multisim）。"""
import math
from collections.abc import Mapping

TOLERANCE = 0.01


def finite_point(point):
    """转成有限的 (x, y) 二元组；形状或数值不合法返回 None。"""
    if isinstance(point, (str, bytes)):
        return None
    try:
        if len(point) != 2:
            return None
        x, y = float(point[0]), float(point[1])
    except (TypeError, ValueError, IndexError, KeyError, OverflowError):
        return None
    return (x, y) if math.isfinite(x) and math.isfinite(y) else None


def point_near(point, target, tolerance=TOLERANCE):
    a, b = finite_point(point), finite_point(target)
    return a is not None and b is not None and abs(a[0] - b[0]) <= tolerance and abs(a[1] - b[1]) <= tolerance


def point_on_segment(point, start, end, tolerance=TOLERANCE):
    """点在轴对齐或任意线段上（含端点；零长线段退化为点重合判定）。"""
    p, a, b = finite_point(point), finite_point(start), finite_point(end)
    if p is None or a is None or b is None:
        return False
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dy)
    if length <= 1e-12:
        return math.dist(p, a) <= tolerance
    distance = abs((p[0] - a[0]) * dy - (p[1] - a[1]) * dx) / length
    return (distance <= tolerance
            and min(a[0], b[0]) - tolerance <= p[0] <= max(a[0], b[0]) + tolerance
            and min(a[1], b[1]) - tolerance <= p[1] <= max(a[1], b[1]) + tolerance)


def point_on_path(point, path, tolerance=TOLERANCE):
    """点在折线上；合法的单点路径以其唯一顶点为几何位置。"""
    p = finite_point(point)
    if p is None or isinstance(path, (str, bytes)):
        return False
    try:
        raw = list(path)
    except TypeError:
        return False
    if not raw:
        return False
    pts = [finite_point(q) for q in raw]
    if any(q is None for q in pts):
        return False
    if len(pts) == 1:
        return math.dist(p, pts[0]) <= tolerance
    return any(point_on_segment(p, a, b, tolerance) for a, b in zip(pts, pts[1:]))


def _iter_paths(paths):
    if paths is None:
        return
    if isinstance(paths, Mapping):
        for value in paths.values():
            yield from _iter_paths(value)
        return
    yield from paths


def point_on_paths(point, paths, tolerance=TOLERANCE):
    """paths 是折线序列（或 {网络: 折线序列}）。"""
    return any(point_on_path(point, path, tolerance) for path in _iter_paths(paths))


def validate_probe(point, paths, others, *, tolerance=TOLERANCE):
    """校验探针落在目标网络导线上（允许线段内部/中点）且不落在其他网络导线上。

    paths 为目标网络的折线序列，others 为其他网络的折线序列（同样接受映射形式）。
    不合法时抛 ValueError，合法时返回 None。
    """
    p = finite_point(point)
    if p is None:
        raise ValueError(f"探针坐标必须是有限的 (x, y) 数值对：{point!r}")
    if not point_on_paths(p, paths, tolerance):
        raise ValueError(f"探针坐标 {p} 不在目标网络的导线上")
    if point_on_paths(p, others, tolerance):
        raise ValueError(f"探针坐标 {p} 落在其他网络的导线上")
    return None
