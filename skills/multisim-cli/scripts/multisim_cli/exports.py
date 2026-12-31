"""同目录原子写入与等间距抽样；只影响导出，不参与仿真统计。"""
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path


def check_targets(source, *targets):
    seen = [Path(source).resolve()]
    for file in filter(None, targets):
        path = Path(file).resolve()
        if path.is_dir() or any(p.exists() and not p.is_dir() for p in path.parents):
            raise ValueError(f"导出文件或其父目录不可用：{file}")
        if any(path in p.parents or p in path.parents for p in seen):
            raise ValueError(f"输入输出路径不能同时作为文件和目录：{file}")
        if path.suffix.lower() not in {".svg", ".csv"} or path in seen or (
                path.exists() and any(other.exists() and other.samefile(path) for other in seen)):
            raise ValueError(f"导出路径必须独立于输入和其他文件且以 .csv 或 .svg 结尾：{file}")
        seen.append(path)


@contextmanager
def text_output(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = tempfile.NamedTemporaryFile(mode="w", newline="", encoding="utf-8", dir=path.parent, delete=False)
    try:
        with temp:
            yield temp
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def indices(count, limit):
    if limit is None:
        return range(count)
    if type(limit) is not int or limit < 2:
        raise ValueError("--max-points 至少为 2")
    if count <= limit:
        return range(count)
    return [round(i * (count - 1) / (limit - 1)) for i in range(limit)]
