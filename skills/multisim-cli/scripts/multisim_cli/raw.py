"""严格读取 SPICE3 文本 RAW；保留原始复数，取模只能发生在展示层。"""
import io
import math
import re
from pathlib import Path

_SCALAR = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?", re.I)


def _number(token, complex_mode):
    parts = token.split(",")
    if len(parts) > (2 if complex_mode else 1) or not all(_SCALAR.fullmatch(x) for x in parts):
        raise ValueError(f"RAW 非法数值 {token!r}")
    value = float(token) if len(parts) == 1 else complex(*map(float, parts))
    if not math.isfinite(abs(value)):
        raise ValueError("RAW 含非有限数值")
    return value


def _parse(lines):
    headers = {}
    for line in lines:
        if line.lower() == "variables:":
            break
        key, sep, value = line.partition(":")
        key = key.strip().lower()
        if sep and key in ("no. variables", "no. points", "flags", "plotname"):
            if key in headers:
                raise ValueError(f"RAW 重复字段 {key}")
            headers[key] = value.strip()
    else:
        raise ValueError("缺少 Variables 段；只支持 SPICE3 文本 RAW")
    width = int(headers.get("no. variables", "0"))
    count = int(headers.get("no. points", "0"))
    if min(width, count) < 1 or not headers.get("plotname"):
        raise ValueError("RAW 缺少有效的 Plotname、No. Variables 或 No. Points")
    flags = headers.get("flags", "real").lower().split()
    complex_mode = "complex" in flags
    if ("real" in flags) == complex_mode:
        raise ValueError("RAW Flags 必须指定 real 或 complex")

    vectors, identifiers = {}, set()
    for line in lines:
        if line.lower() == "values:":
            break
        fields = line.split()
        if len(fields) < 3 or fields[0] != str(len(vectors)):
            raise ValueError("RAW 变量序号不连续或缺少类型")
        ident = name = fields[1].lower()
        # 14.2 将信号名放在第四列；n1/n2 只是本文件内的编号，不能用于跨工程匹配。
        if len(fields) >= 4 and re.fullmatch(r"n\d+", ident):
            label = fields[3].lower()
            if label in ("time", "frequency") or re.fullmatch(r"[vi]\(.+\)", label):
                name = label
        if ident in identifiers or name in vectors:
            raise ValueError(f"RAW 变量名或标签重复：{name}")
        identifiers.add(ident)
        vectors[name] = []
    else:
        raise ValueError("缺少 RAW Values 段")
    if len(vectors) != width:
        raise ValueError("RAW 变量数与声明不符")

    index, row = 0, []
    for line in lines:
        fields = line.split()
        if not row:
            if len(fields) < 2 or fields.pop(0) != str(index) or index >= count:
                raise ValueError(f"RAW 采样点序号错误，应为 {index}")
        elif len(fields) != 1:
            raise ValueError(f"RAW 采样点 {index} 的续行错位")
        row.extend(_number(token, complex_mode) for token in fields)
        if len(row) > width:
            raise ValueError(f"RAW 采样点 {index} 超出声明列数")
        if len(row) == width:
            # 频率列允许单独使用实数；其余列应遵循 Flags。
            if complex_mode and any(not isinstance(v, complex) for v in row[1:] or row):
                raise ValueError("复数 RAW 缺少虚部")
            for column, value in zip(vectors.values(), row):
                column.append(value)
            row = []
            index += 1
    if row or index != count:
        raise ValueError(f"RAW 数据截断：声明 {count} 点，完整读取 {index} 点")
    return vectors


def read_raw(path) -> dict:
    with Path(path).open("rb") as stream:
        prefix = stream.read(2)
        stream.seek(0)
        encoding = "utf-8-sig"
        if prefix in (b"\xff\xfe", b"\xfe\xff"):
            encoding = "utf-16"
        elif prefix.endswith(b"\0"):
            encoding = "utf-16le"
        with io.TextIOWrapper(stream, encoding=encoding) as text:
            return _parse(line.strip() for line in text if line.strip())
