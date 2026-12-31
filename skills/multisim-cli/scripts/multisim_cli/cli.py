"""multisim-cli 命令行入口。所有命令把结果以 JSON 打印到标准输出。"""
import argparse
import json
import math
import sys
import traceback
import xml.etree.ElementTree as ET
from pathlib import Path


class _UsageError(ValueError):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise _UsageError(f"{self.prog}: {message}")


def _out(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=1, default=str, allow_nan=False))


def _error_code(exc, command):
    if isinstance(exc, _UsageError):
        return "USAGE"
    if isinstance(exc, ET.ParseError):
        return "INVALID_XML"
    if isinstance(exc, OSError):
        return "IO_ERROR"
    if isinstance(exc, (ValueError, KeyError, IndexError, TypeError, OverflowError)):
        return "INVALID_SPEC" if command == "build" else "INVALID_INPUT"
    if isinstance(exc, RuntimeError):
        return "RUNTIME_ERROR"
    return "INTERNAL_ERROR"


def _timeout(text):
    seconds = float(text)
    if not math.isfinite(seconds) or seconds <= 0:
        raise argparse.ArgumentTypeError("超时秒数必须是有限正数")
    return seconds


def _report(result):
    _out(result)
    if not result["ok"]:
        sys.exit(2)


def cmd_parts(a):
    from . import parts
    if a.action in ("harvest", "fetch", "show") and not a.arg:
        raise ValueError(f"parts {a.action} 需要一个参数")
    lib = parts.Library()
    if a.action == "init":
        r = parts.init_library(lib)
        _out({"library": str(lib.path), "added": len(r["added"]), "failed": r["failed"]})
    elif a.action == "list":
        rows = [f"{n}  [{i['family']}]  {' '.join(i['pins'])}" for n, i in lib.search(a.arg or "")]
        out = {"count": len(rows), "parts": rows}
        if not lib.index_path.exists():
            out["hint"] = "元件库还没建：先跑 `parts init` 或 `setup`"
        _out(out)
    elif a.action == "show":
        key = lib.resolve(a.arg or "")
        if key is None:
            raise ValueError(f"元件库里没有 {a.arg!r}（可试 `parts fetch {a.arg}`）")
        part = lib.load(key)
        pin_xy, body = _pin_xy(part, lib.index[key]["pins"])
        _out({"name": key, **parts.describe(part), "pin_xy": pin_xy, "body": body})
    elif a.action == "harvest":
        r = parts.harvest_path(Path(a.arg), lib, force=a.force)
        _out(r)
    elif a.action == "fetch":
        from . import catalog
        _out(catalog.fetch(a.arg, lib, group=a.group, family=a.family))
    elif a.action == "dbindex":
        from . import catalog
        _out(catalog.build_db_index(lib))


def _pin_xy(part, pins):
    """0° 放置时各引脚相对引脚中心的坐标、引出方向，以及符号本体范围，规划布局用。"""
    from . import instruments, symbol, xmlio
    items = part.find("Items")
    sym = items.find("Item[@Class='CIITSymbolComp']")
    ports = [i for i in items if i.get("Class") == "CiPort"]
    symbol.rotate(sym, symbol.base_angle(sym, ports, pins))
    pins = symbol.pin_info(sym)
    if not pins:
        return {}, ""
    name_of = {p.get("CiID"): xmlio.unasc(p[0].get("LocalName")) for p in ports}
    xs, ys = [p["x"] for p in pins.values()], [p["y"] for p in pins.values()]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    words = {(-1, 0): "向左", (1, 0): "向右", (0, -1): "向上", (0, 1): "向下"}
    spec = instruments.for_part(part.get("Name"))
    meaning = spec.pin_names if spec is not None else {}
    pin_xy = {}
    for pid, p in pins.items():
        name = name_of.get(pid, pid)
        label = f"{name}（{meaning[name]}）" if name in meaning else name
        pin_xy[label] = f"({p['x'] - cx:g}, {p['y'] - cy:g}) {words.get(p['direction'], '')}"
    box = symbol.bbox(sym)
    body = f"x {box[0] - cx:+.0f}..{box[2] - cx:+.0f}, y {box[1] - cy:+.0f}..{box[3] - cy:+.0f}（不含名称标签）" if box else ""
    return pin_xy, body


def cmd_build(a):
    from . import builder, check, com
    spec = json.loads(Path(a.spec).read_text(encoding="utf-8-sig"))
    r = builder.build(spec)
    report = check.check_root(r["root"], r.get("expected"))
    out = {"ms14": r["ms14"], "sim_time": r["sim_time"], "warnings": r["warnings"] + report["warnings"],
           "problems": report["problems"], "placements": {p["refdes"]: p["box"] for p in r["placements"]}}
    if a.preview:
        com.call({"op": "image", "ms14": r["ms14"], "out": str(Path(a.preview).resolve())})
        out["preview"] = str(Path(a.preview).resolve())
    _out(out)
    if report["problems"]:
        sys.exit(2)


def cmd_preview(a):
    from . import com
    _out(com.call({"op": "image", "ms14": str(Path(a.ms14).resolve()), "out": str(Path(a.png).resolve())}))


def cmd_check(a):
    from . import check
    r = check.check_file(a.ms14)
    _out(r)
    if r["problems"]:
        sys.exit(2)


def cmd_inspect(a):
    from . import check
    _out(check.inspect(a.ms14))


def _settings(a):
    spec = {"op": a.op, "ac": a.ac, "freq": a.freq, "tran": a.tran, "nets": a.nets,
            "in": a.in_, "out": a.out, "at": a.at}
    return {k: v for k, v in spec.items() if v is not None}


def cmd_sim(a):
    from . import sim
    from .options import options
    _out(sim.run(a.ms14, **options(_settings(a)), csv_dir=a.csv, timeout=a.timeout,
                 plot=a.plot, max_points=a.max_points))


def cmd_raw(a):
    from . import sim, waves
    waves.indices(1, a.max_points)
    if (a.csv is not None and Path(a.csv).suffix.lower() != ".csv") or (
            a.plot is not None and Path(a.plot).suffix.lower() != ".svg"):
        raise ValueError("--csv 和 --plot 需要对应的 .csv / .svg 扩展名")
    if a.command == "spice":
        waves.check_targets(a.cir, a.csv, a.plot)
        result = sim.spice(Path(a.cir).read_text(encoding="utf-8-sig"), a.cmd, timeout=a.timeout)
        vectors = result.pop("vectors")
    else:
        result = {"raw": a.raw}
        vectors = sim.read_raw(a.raw)
    result.update(waves.export_raw(vectors, result["raw"], a.csv, a.plot, a.max_points))
    _out(result)


def cmd_compare(a):
    from .waves import compare
    _report(compare(a.expected, a.actual, atol=a.atol, rtol=a.rtol, resample=a.resample))


def _requirements(path):
    from .options import load_request
    doc = load_request(path)
    if not isinstance(doc, dict):
        raise ValueError("验收要求必须为对象")
    return doc


def cmd_verify(a):
    from . import verify
    _report(verify.run(a.ms14, _requirements(a.requirements), csv_dir=a.csv, timeout=a.timeout))


def cmd_batch(a):
    from . import experiments
    _report(experiments.batch(a.manifest, a.output, timeout=a.timeout))


def cmd_sweep(a):
    from . import experiments
    requirements = _requirements(a.requirements) if a.requirements is not None else None
    _report(experiments.sweep(a.ms14, a.output, a.param, values=a.values, tolerance=a.tolerance_pct,
                              settings=_settings(a), requirements=requirements, timeout=a.timeout))


def cmd_capture(a):
    from . import capture
    _out(capture.capture(a.ms14, a.outdir, wait=a.wait, timeout=a.timeout, keep_open=a.keep_open))


def cmd_sim_time(a):
    from . import schematic, units
    schematic.set_sim_time(a.ms14, units.parse_value(a.seconds))
    _out({"ms14": a.ms14, "sim_time": units.parse_value(a.seconds)})


def cmd_doctor(a):
    from . import doctor
    r = doctor.run()
    _out(r)
    if not r["ok"]:
        sys.exit(2)


def cmd_setup(a):
    from . import doctor
    r = doctor.setup(capture=a.capture)
    _out(r)
    if not r["ok"]:
        sys.exit(2)


def cmd_codec(a):
    from . import codec
    data = Path(a.src).read_bytes()
    Path(a.dst).write_bytes(codec.decode(data) if a.command == "decode" else codec.encode(data))
    _out({"written": a.dst})


def _analysis_args(s):
    s.add_argument("--nets", help="测量网络，逗号分隔")
    s.add_argument("--op", action="store_true", default=None, help="直流工作点")
    ac = s.add_mutually_exclusive_group()
    ac.add_argument("--ac", help="交流扫描：起始,终止[,每十倍频点数]，如 10,100k,100")
    ac.add_argument("--freq", help="原生交流单频分析，如 1k（非插值）")
    s.add_argument("--out", help="交流：输出网络")
    s.add_argument("--in", dest="in_", help="交流：输入网络，给出时按 out/in 求传递函数")
    s.add_argument("--at", help="交流扫描中要读数的频率，逗号分隔")
    s.add_argument("--tran", help="瞬态：时长[,采样率]，如 10m")
    s.add_argument("--timeout", type=_timeout, help="每个 COM 子进程的超时秒数（默认 300）")


def _exports(s, directory=False):
    s.add_argument("--csv", help="CSV 输出目录" if directory else "CSV 输出文件")
    s.add_argument("--plot", help="SVG 波形图文件，交流使用对数频率轴")
    s.add_argument("--max-points", type=int, help="每份导出最多保留的点数（含首尾），不影响数值分析")


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    from . import __version__
    p = _Parser(prog="multisim-cli", description="用文字控制 NI Multisim 14：生成电路、预览、仿真取数、真实截图")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument("--debug", action="store_true", help="命令失败时另外将异常栈写入 stderr")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("doctor", help="环境自检：Multisim、32 位 Python、截图依赖、元件库；缺什么给出修复命令")
    s.set_defaults(func=cmd_doctor)

    s = sub.add_parser("setup", help="安装 uv（如缺）、32 位 Python、pywin32 并初始化元件库")
    s.add_argument("--capture", action="store_true", help="同时给当前 Python 安装截图依赖 pywin32/pillow/numpy/scipy")
    s.set_defaults(func=cmd_setup)

    s = sub.add_parser("parts", help="元件库：init 建库 / list 查找 / show 详情 / harvest 采集 / fetch 从数据库取")
    s.add_argument("action", choices=["init", "list", "show", "harvest", "fetch", "dbindex"])
    s.add_argument("arg", nargs="?")
    s.add_argument("--force", action="store_true", help="harvest 时覆盖同名元件")
    s.add_argument("--group", help="fetch：数据库分组，如 Mixed")
    s.add_argument("--family", help="fetch：元件族，如 TIMER")
    s.set_defaults(func=cmd_parts)

    s = sub.add_parser("build", help="按 spec.json 生成 .ms14 并自检")
    s.add_argument("spec")
    s.add_argument("--preview", help="同时导出预览图 PNG")
    s.set_defaults(func=cmd_build)

    s = sub.add_parser("preview", help="用 Multisim 导出电路图 PNG")
    s.add_argument("ms14")
    s.add_argument("png")
    s.set_defaults(func=cmd_preview)

    s = sub.add_parser("check", help="自检：连线是否与网络一致、元件重叠、导线交叉")
    s.add_argument("ms14")
    s.set_defaults(func=cmd_check)

    s = sub.add_parser("inspect", help="读出电路里的元件、网络和仪器设置")
    s.add_argument("ms14")
    s.set_defaults(func=cmd_inspect)

    s = sub.add_parser("sim", help="对 .ms14 做直流工作点 / 单频交流 / 交流扫描 / 瞬态分析")
    s.add_argument("ms14")
    _analysis_args(s)
    _exports(s, directory=True)
    s.set_defaults(func=cmd_sim)

    s = sub.add_parser("spice", help="用 Multisim 的命令行引擎运行任意 SPICE 网表")
    s.add_argument("cir")
    s.add_argument("--cmd", action="append", required=True, help='分析命令，如 "tran 1u 10m"，可写多个')
    s.add_argument("--timeout", type=_timeout, default=120, help="引擎等待秒数（默认 120）")
    _exports(s)
    s.set_defaults(func=cmd_raw)

    s = sub.add_parser("raw", help="离线读取 SPICE3 文本 RAW 并导出 CSV/SVG")
    s.add_argument("raw")
    _exports(s)
    s.set_defaults(func=cmd_raw)

    s = sub.add_parser("compare", help="回归比较两份 CSV 或 RAW，默认严格对齐采样轴")
    s.add_argument("expected")
    s.add_argument("actual")
    s.add_argument("--atol", type=float, default=1e-9)
    s.add_argument("--rtol", type=float, default=0.)
    s.add_argument("--resample", action="store_true", help="允许在实际波形覆盖范围内线性重采样")
    s.set_defaults(func=cmd_compare)

    s = sub.add_parser("verify", help="按 JSON 中的工作点、增益、截止频率或瞬态指标验收")
    s.add_argument("ms14")
    s.add_argument("requirements")
    s.add_argument("--csv", help="输出目录")
    s.add_argument("--timeout", type=_timeout)
    s.set_defaults(func=cmd_verify)

    s = sub.add_parser("batch", help="按 JSON 清单串行仿真，各工程独立副本")
    s.add_argument("manifest")
    s.add_argument("--output", required=True, help="新的结果目录")
    s.add_argument("--timeout", type=_timeout)
    s.set_defaults(func=cmd_batch)

    s = sub.add_parser("sweep", help="在副本上扫描虚拟 R/C/L 的值或枚举容差角点")
    s.add_argument("ms14")
    s.add_argument("--param", required=True, help="位号；容差分析可逗号分隔")
    group = s.add_mutually_exclusive_group(required=True)
    group.add_argument("--values", help="逐项仿真的数值，如 1k,2k,5k")
    group.add_argument("--tolerance-pct", help="容差百分比，如 5 或 5,10")
    s.add_argument("--output", required=True, help="新的结果目录")
    s.add_argument("--requirements", help="复用 verify 验收要求，替代仿真参数")
    _analysis_args(s)
    s.set_defaults(func=cmd_sweep)

    s = sub.add_parser("capture", help="打开 Multisim 运行仿真，截取电路、仪器面板和整屏")
    s.add_argument("ms14")
    s.add_argument("outdir")
    s.add_argument("--wait", type=float, default=1.5, help="画面静止多久算仿真结束（秒）")
    s.add_argument("--timeout", type=_timeout, default=90, help="最长等待（秒）")
    s.add_argument("--keep-open", action="store_true", help="截完不关闭 Multisim")
    s.set_defaults(func=cmd_capture)

    s = sub.add_parser("set-sim-time", help="修改交互式仿真结束时间")
    s.add_argument("ms14")
    s.add_argument("seconds")
    s.set_defaults(func=cmd_sim_time)

    for name in ("decode", "encode"):
        s = sub.add_parser(name, help=".ms14 ↔ XML（调试用）")
        s.add_argument("src")
        s.add_argument("dst")
        s.set_defaults(func=cmd_codec)

    args = None
    try:
        args = p.parse_args(argv)
        from . import config  # noqa: F401  明确触发 config.json 校验
        args.func(args)
    except Exception as exc:
        # Agent 只读 stdout；保留原 error 字符串，诊断栈只走显式开启的 stderr。
        if args and args.debug:
            traceback.print_exc()
        code = _error_code(exc, args.command if args else None)
        message = str(exc) if code == "USAGE" else f"{type(exc).__name__}: {exc}"
        result = {"ok": False, "code": code, "error": message}
        if getattr(exc, "diagnostic", None):
            result["diagnostic"] = exc.diagnostic
        _out(result)
        sys.exit(2 if code == "USAGE" else 1)


if __name__ == "__main__":
    main()
