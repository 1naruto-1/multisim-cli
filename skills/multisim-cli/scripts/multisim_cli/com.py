"""Multisim 官方自动化接口（COM）。

Multisim 14 的 COM 服务只能被 32 位进程调用，所以每个任务都起一个 32 位 Python 子进程执行：
连接（自动启动一个隐藏的 Multisim 实例，约 3 秒）→ 干活 → 断开（实例随之退出）。
个别接口会让进程直接崩溃（ReportNetlist、不兼容的 ReplaceComponent）。无法证明进程归属时，
宁可报告可能的残留，也不能误关用户窗口。用法：com.call({"op": "image", "ms14": ..., "out": ...})。
执行端按文件路径运行，不能 import 本包的其他模块。
"""
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

PROG_ID = "MultisimInterface.MultisimApp"

_BUSY = {0x8001010A, 0x80010001}  # RPC_E_SERVERCALL_RETRYLATER / RPC_E_CALL_REJECTED
_DISCONNECTED = {0x80010108, 0x800401FD, 0x80010006, 0x80010007, 0x80010012, 0x800706BA, 0x800706BE}
_UNREGISTERED = {0x80040154, 0x800401F3, 0x8002801D}
_SERVER_MISSING = {0x800401F8, 0x800401F5}

_STAGES = {
    "worker", "Connect", "OpenFile", "NewFile", "Circuit", "GetCircuitImage",
    "EnumOutputs", "EnumComponents", "ClearOutputRequest", "SetOutputRequest", "RunSimulation",
    "OutputReady", "GetOutputData", "DoDCOperatingPoint", "DoACSweep",
    "DoACSingleFrequency", "StopSimulation", "ReplaceComponent", "SaveAs",
    "DoCommandLine",
}
_FIX = {
    "busy": "Multisim 正忙或已有仿真运行，请稍后重试；本次操作未重放。",
    "com_disconnected": "COM 会话已断开，请重新打开目标工程；未重放操作。",
    "license_rejected": "COM 明确拒绝授权，请核对当前 NI 许可证是否支持该功能。",
    "com_unregistered": "32 位 Multisim COM 注册不完整，请用 NI 安装器修复自动化组件。",
    "com_server_missing": "注册的 Multisim 自动化服务缺失，请用 NI 安装器修复。",
    "com_launch_failed": "Multisim COM 服务未能启动，请检查安装与许可证状态。",
    "access_denied": "当前操作权限被拒绝，请检查文件占用与访问权限。",
    "wrong_circuit": "Multisim 当前工程与目标文件不一致，操作已取消，未重放。",
    "timeout": "等待超时，结果未发布；请确认目标状态后再手动重试。",
    "connection_failed": "Multisim 未确认连接，未执行后续操作。",
    "not_found": "未找到目标 .ms14 工程文件。",
    "invalid_image": "未生成完整可解码的新 PNG，原目标文件保持不变。",
    "missing_output": "请求的探针不在电路输出列表中。",
    "worker_unavailable": "32 位 Python 不可用，请运行 doctor 查看配置步骤。",
    "worker_lost": "32 位 worker 进程异常退出，操作结果未确认，未重放。",
    "worker_protocol": "worker 返回格式无效，未重放请求。",
    "failed": "Multisim 未能完成该操作。",
}


class ComError(RuntimeError):
    def __init__(self, message, diagnostic=None):
        super().__init__(message)
        self.diagnostic = diagnostic or {}


def _hresults(exc):
    codes = []
    current = exc
    for _ in range(4):
        if current is None:
            break
        info = getattr(current, "excepinfo", None)
        nested = info[5] if isinstance(info, (tuple, list)) and len(info) >= 6 else None
        for value in (getattr(current, "hresult", None), nested):
            if type(value) is int and value:
                code = value & 0xFFFFFFFF
                if code not in codes:
                    codes.append(code)
        current = current.__cause__
    return codes


def _is_busy(exc):
    return any(code in _BUSY for code in _hresults(exc))


def _diagnostic(stage, reason, exc=None):
    codes = _hresults(exc) if exc is not None else []
    if 0x80040112 in codes:  # CLASS_E_NOTLICENSED：不能从权限拒绝反推许可证
        reason = "license_rejected"
    elif isinstance(exc, PermissionError) or 0x80070005 in codes:
        reason = "access_denied"
    elif any(code in _DISCONNECTED for code in codes):
        reason = "com_disconnected"
    elif any(code in _UNREGISTERED for code in codes):
        reason = "com_unregistered"
    elif any(code in _SERVER_MISSING for code in codes):
        reason = "com_server_missing"
    elif 0x80080005 in codes:
        reason = "com_launch_failed"
    elif any(code in _BUSY for code in codes):
        reason = "busy"
    elif isinstance(exc, TimeoutError):
        reason = "timeout"
    elif isinstance(exc, FileNotFoundError):
        reason = "not_found"
    elif reason not in _FIX:
        reason = "failed"
    result = {"stage": stage if isinstance(stage, str) and stage in _STAGES else "worker",
              "reason": reason}
    if codes:
        result["hresult"] = f"0x{codes[0]:08X}"
    # fix 只取静态文案，诊断中绝不放原始 COM 报错文本（可能含用户路径或工程内容）
    result["fix"] = _FIX[reason]
    return result


def _checked_diagnostic(value):
    if not isinstance(value, dict):
        return None
    stage, reason = value.get("stage"), value.get("reason")
    if not isinstance(stage, str) or stage not in _STAGES or not isinstance(reason, str) or reason not in _FIX:
        return None
    result = {"stage": stage, "reason": reason}
    code = value.get("hresult")
    if (isinstance(code, str) and len(code) == 10 and code.startswith("0x")
            and code[2:] == code[2:].upper() and all(c in "0123456789ABCDEF" for c in code[2:])):
        result["hresult"] = code
    result["fix"] = _FIX[reason]
    return result


@contextmanager
def _stage(stage, reason="failed"):
    try:
        yield
    except Exception as exc:
        if not getattr(exc, "native_diagnostic", None):
            info = exc.diagnostic if isinstance(exc, ComError) and exc.diagnostic else _diagnostic(stage, reason, exc)
            try:
                exc.native_diagnostic = info
            except Exception:
                pass
        raise


def _read(fn, deadline=None, retries=4):
    """有界重试瞬时 busy HRESULT；只用于纯读取，绝不包住副作用调用。"""
    for attempt in range(retries + 1):
        try:
            return fn()
        except Exception as exc:
            if not _is_busy(exc) or attempt == retries:
                raise
            delay = 0.05
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise
                delay = min(delay, remaining)
            time.sleep(delay)


def call(job: dict, timeout: float = 300) -> dict:
    from .config import CONFIG
    python32 = CONFIG["python32"]
    if not os.path.isfile(python32):
        raise ComError(f"没有找到 32 位 Python（{python32}），COM 功能不可用；运行 `doctor` 查看安装步骤",
                       _diagnostic("worker", "worker_unavailable"))
    failure = f"Multisim COM 任务 {job.get('op')} 失败"
    orphan = "若有残留 Multisim 实例，请确认归属后手动关闭"
    try:
        # 按文件路径运行本模块的执行端（它只用标准库和 pywin32）；-I 隔离模式不把调用方的 PYTHONPATH、
        # 用户 site-packages 和脚本目录带进 32 位解释器
        proc = subprocess.run([python32, "-I", "-X", "utf8", __file__],
                              input=json.dumps(job), capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        # run 在超时时已终止它创建的解释器。COM 服务器不一定是其子进程。
        raise ComError(f"{failure}（{timeout:g} 秒超时）；{orphan}",
                       _diagnostic("worker", "timeout", exc)) from exc
    if proc.returncode:
        detail = (proc.stderr or "").strip()[-400:]
        raise ComError(f"{failure}（进程退出码 {proc.returncode}，{detail}）；{orphan}",
                       _diagnostic("worker", "worker_lost"))
    try:
        result = json.loads(proc.stdout.strip().splitlines()[-1])
        if not isinstance(result, dict):
            raise ValueError("不是 JSON 对象")
    except (IndexError, ValueError) as exc:
        raise ComError(f"{failure}（输出无法解析）；{orphan}",
                       _diagnostic("worker", "worker_protocol", exc)) from exc
    if result.get("error"):
        raise ComError(result["error"], _checked_diagnostic(result.get("diagnostic"))
                       or _diagnostic("worker", "failed"))
    return result


def _cache_in_progress():
    # .temp 可能是另一个进程尚未写完的文件；绕开缓存，不清空用户的共享 gen_py。
    from win32com import client
    root = client.gencache.GetGeneratePath()
    return any(name.endswith(".temp") for _, _, files in os.walk(root) for name in files)


def _connect():
    import pythoncom
    from win32com import client
    pythoncom.CoInitialize()
    with _stage("Connect", "connection_failed"):
        if _cache_in_progress():
            app = client.dynamic.Dispatch(PROG_ID)
        else:
            try:
                app = client.gencache.EnsureDispatch(PROG_ID)
            except (AttributeError, ImportError, TypeError):
                app = client.dynamic.Dispatch(PROG_ID)
        owned = not _read(lambda: app.IsConnected)
        if owned:
            app.Connect()
            # Connect 返回不代表会话已建立；未确认连接时也不能去 Disconnect 别人的会话
            if not _read(lambda: app.IsConnected):
                raise ComError("Multisim 未确认连接", _diagnostic("Connect", "connection_failed"))
    return app, owned


def _file_name(circuit, initial=False):
    name = _read(lambda: circuit.FileName)
    if initial and not name:
        # OpenFile 返回有效代理时 FileName 可能尚未填充；只重查该代理，绝不重调 OpenFile
        time.sleep(0.05)
        name = _read(lambda: circuit.FileName)
    return name


def _verify_file_binding(circuit, path, stage="Circuit", initial=False):
    with _stage(stage, "wrong_circuit"):
        name = _file_name(circuit, initial=initial)
        if not isinstance(name, str) or not name or not os.path.isabs(name):
            raise RuntimeError("无法确认当前工程路径")
        try:
            same = os.path.samefile(path, name)
        except OSError as exc:
            raise RuntimeError("Multisim 当前工程无法核对") from exc
        if not same:
            raise RuntimeError("Multisim 返回了其他工程文件")


def _open(app, path):
    path = os.path.abspath(path)
    with _stage("OpenFile", "failed"):
        if not os.path.isfile(path):          # 路径不存在时 OpenFile 会直接崩溃
            raise FileNotFoundError(path)
        circuit = app.OpenFile(path)
    _verify_file_binding(circuit, path, stage="OpenFile", initial=True)
    return circuit


def _new_file(app):
    with _stage("NewFile"):
        circuit = app.NewFile()
    with _stage("NewFile", "wrong_circuit"):
        name = _read(lambda: circuit.FileName)
        if name is not None and not isinstance(name, str):
            raise RuntimeError("无法确认新建工程")
    return circuit, name or ""


def _check_new_binding(circuit, bound_name):
    with _stage("Circuit", "wrong_circuit"):
        name = _read(lambda: circuit.FileName)
        if name is None:
            name = ""
        if not isinstance(name, str) or os.path.normcase(name) != os.path.normcase(bound_name):
            raise RuntimeError("Multisim 新建工程绑定已改变")


def _require_idle(circuit):
    with _stage("RunSimulation", "busy"):
        if _read(lambda: circuit.SimulationState) != 0:
            raise RuntimeError("电路已有仿真在运行，未启动新任务")


def _bstrs(values):
    import pythoncom
    from win32com import client
    return client.VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_BSTR, list(values))


def _clean(text):
    # Multisim 把 UTF-8 字节当成 BSTR 码位返回
    try:
        return str(text).encode("latin-1").decode("utf-8", errors="replace")
    except Exception:
        return str(text)


def _collect(circuit, names, timeout, check=None):
    import pythoncom
    deadline = time.monotonic() + max(0.0, timeout)
    pending = list(names)
    while pending and time.monotonic() < deadline:
        if check:
            check()
        ready = []
        try:
            for n in pending:
                with _stage("OutputReady"):
                    if _read(lambda n=n: circuit.OutputReady(n), deadline=deadline):
                        ready.append(n)
        except Exception as exc:
            if not _is_busy(exc) or time.monotonic() >= deadline:
                raise
        pending = [n for n in pending if n not in ready]
        if pending:
            time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
    data = {}
    for n in names:
        if n not in pending:
            if check:
                check()
            with _stage("GetOutputData"):
                rows, _ = _read(lambda n=n: circuit.GetOutputData(n, pythoncom.Missing, pythoncom.Missing),
                                deadline=deadline)
                data[n] = [list(r) for r in rows]
    if check:
        check()
    return data, pending


def _run_tran(circuit, a, names, path, timeout):
    def check():
        _verify_file_binding(circuit, path)

    _require_idle(circuit)
    rate = float(a.get("rate") or 2000 / float(a["time"]))
    count = math.ceil(float(a["time"]) * rate) + 1
    started = False
    try:
        for n in names:
            check()
            with _stage("ClearOutputRequest"):
                try:
                    circuit.ClearOutputRequest(n)
                except Exception as exc:
                    # 全新探针可能没有旧请求可清除，但明确的忙碌、断连等错误不能忽略。
                    if _diagnostic("ClearOutputRequest", "failed", exc)["reason"] != "failed":
                        raise
            check()
            with _stage("SetOutputRequest"):
                circuit.SetOutputRequest(n, 2, rate, count, False)
        check()
        with _stage("RunSimulation"):
            circuit.RunSimulation(float(a["time"]), False)
            started = True
        return _collect(circuit, names, timeout, check=check)
    finally:
        if started:
            # 超时、失败和正常结束时都先复核绑定，绝不停止被换进来的其他工程仿真
            check()
            if _read(lambda: circuit.SimulationState):
                check()
                with _stage("StopSimulation"):
                    circuit.StopSimulation()


def _analyze(app, job):
    path = os.path.abspath(job["ms14"])
    c = _open(app, path)

    def check():
        _verify_file_binding(c, path)

    with _stage("EnumOutputs"):
        outputs = list(_read(lambda: c.EnumOutputs(0)) or ())
    results = []
    for a in job.get("analyses", []):
        names = a.get("outputs") or outputs
        missing = set(names) - set(outputs)
        if not names or missing:
            raise ComError(f"未识别指定输出 {sorted(missing)}；现有输出 {outputs}",
                           _diagnostic("EnumOutputs", "missing_output"))
        kind = a["type"]
        timeout = float(a.get("timeout", 120))
        check()
        if kind == "tran":
            data, pending = _run_tran(c, a, names, path, timeout)
        else:
            _require_idle(c)
            _dispatch(c, kind, a, names)
            data, pending = _collect(c, names, timeout, check=check)
        check()
        results.append({"type": kind, "data": data, "missing": pending,
                        "last_error": _clean(_read(lambda: c.LastErrorMessage)) if pending else ""})
        if pending:
            break
    return {"outputs": outputs, "results": results}


def _dispatch(c, kind, a, names):
    if kind == "op":
        with _stage("DoDCOperatingPoint"):
            c.DoDCOperatingPoint(_bstrs(names))
    elif kind == "ac" and "frequency" in a:
        freq = float(a["frequency"])
        if not math.isfinite(freq) or freq <= 0:
            raise ValueError("单频 AC 的 frequency 必须为有限正数")
        with _stage("DoACSingleFrequency"):
            c.DoACSingleFrequency(freq, _bstrs(names))
    elif kind == "ac":
        sweep = {"dec": 0, "oct": 1, "lin": 2}[a.get("sweep", "dec")]
        with _stage("DoACSweep"):
            c.DoACSweep(sweep, int(a.get("points", 100)), float(a["start"]), float(a["stop"]), _bstrs(names))
    else:
        raise ValueError(f"未知分析类型 {kind}")


def _spice(app, job):
    work = job["work"]
    os.makedirs(work, exist_ok=True)
    with open(os.path.join(work, "circuit.cir"), "w", encoding="utf-8") as f:
        f.write(job["netlist"])
    raw = os.path.join(work, "result.raw")
    if os.path.exists(raw):
        os.remove(raw)
    with open(os.path.join(work, "run.txt"), "w", encoding="utf-8") as f:      # 路径必须写绝对路径
        f.write(f"source {os.path.join(work, 'circuit.cir')}\n" + "\n".join(job["commands"]) + f"\nwrite {raw}\n")
    c, bound_name = _new_file(app)
    log = os.path.join(work, "run.log")
    _require_idle(c)
    _check_new_binding(c, bound_name)
    with _stage("DoCommandLine"):
        c.DoCommandLine(os.path.join(work, "run.txt"), log)
    deadline = time.monotonic() + float(job.get("timeout", 120))
    with _stage("RunSimulation"):
        while _read(lambda: c.SimulationState):
            if time.monotonic() >= deadline:
                _check_new_binding(c, bound_name)
                with _stage("StopSimulation"):
                    c.StopSimulation()
                raise TimeoutError("SPICE 仿真超时，未读取可能不完整的结果")
            time.sleep(0.2)
    _check_new_binding(c, bound_name)
    text = Path(log).read_text(encoding="utf-8", errors="replace") if os.path.exists(log) else ""
    return {"raw": raw if os.path.exists(raw) else None, "log": text, "last_error": _clean(c.LastErrorMessage)}


def _replace(app, job):
    path = os.path.abspath(job["ms14"])
    c = _open(app, path)
    with _stage("Circuit", "wrong_circuit"):
        names = list(_read(lambda: c.EnumComponents(0)) or ())
    if job["ref"] not in names:                # 不存在的位号也会让进程崩溃
        raise RuntimeError(f"载体电路里没有 {job['ref']}，现有 {names}")
    _verify_file_binding(c, path)
    _require_idle(c)
    with _stage("ReplaceComponent"):
        new_ref = c.ReplaceComponent(job["ref"], "", 0, job["group"], job["family"], job["name"], job.get("model", ""))
    _verify_file_binding(c, path)
    with _stage("SaveAs"):
        c.SaveAs(os.path.abspath(job["out"]))
    return {"ref": str(new_ref), "components": list(c.EnumComponents(0) or ()), "last_error": _clean(c.LastErrorMessage)}


def _png_complete(path):
    if path.is_symlink():
        raise RuntimeError("暂存图片路径不能是链接")
    if not path.is_file():
        return False
    size = path.stat().st_size
    if size < 45:
        return False
    with path.open("rb") as f:
        head = f.read(16)
        if head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
            raise RuntimeError("Multisim 返回了非 PNG 格式")
        f.seek(-8, os.SEEK_END)
        return f.read(8) == b"IEND\xaeB\x60\x82"


def _decode_png(path):
    if os.name != "nt":
        return
    import ctypes
    from ctypes import byref, c_int, c_uint, c_void_p, wintypes

    class Startup(ctypes.Structure):
        _fields_ = [("version", c_uint), ("callback", c_void_p),
                    ("no_thread", wintypes.BOOL), ("no_codecs", wintypes.BOOL)]

    gdip = ctypes.WinDLL("gdiplus")
    gdi32 = ctypes.WinDLL("gdi32")
    gdip.GdiplusStartup.argtypes = [ctypes.POINTER(c_void_p), ctypes.POINTER(Startup), c_void_p]
    gdip.GdiplusStartup.restype = c_int
    gdip.GdipLoadImageFromFile.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(c_void_p)]
    gdip.GdipLoadImageFromFile.restype = c_int
    gdip.GdipGetImageWidth.argtypes = [c_void_p, ctypes.POINTER(c_uint)]
    gdip.GdipGetImageWidth.restype = c_int
    gdip.GdipGetImageHeight.argtypes = [c_void_p, ctypes.POINTER(c_uint)]
    gdip.GdipGetImageHeight.restype = c_int
    gdip.GdipCreateHBITMAPFromBitmap.argtypes = [c_void_p, ctypes.POINTER(c_void_p), c_uint]
    gdip.GdipCreateHBITMAPFromBitmap.restype = c_int
    gdip.GdipDisposeImage.argtypes = [c_void_p]
    gdip.GdipDisposeImage.restype = c_int
    gdip.GdiplusShutdown.argtypes = [c_void_p]
    gdi32.DeleteObject.argtypes = [c_void_p]
    gdi32.DeleteObject.restype = wintypes.BOOL

    token, image, bitmap = c_void_p(), c_void_p(), c_void_p()
    if gdip.GdiplusStartup(byref(token), byref(Startup(1, None, False, True)), None):
        raise RuntimeError("Windows image decoder unavailable")
    try:
        width, height = c_uint(), c_uint()
        if (gdip.GdipLoadImageFromFile(str(path), byref(image))
                or gdip.GdipGetImageWidth(image, byref(width))
                or gdip.GdipGetImageHeight(image, byref(height))
                or not width.value or not height.value
                or gdip.GdipCreateHBITMAPFromBitmap(image, byref(bitmap), 0)):
            raise RuntimeError("Cannot decode exported schematic image")
    finally:
        if bitmap:
            gdi32.DeleteObject(bitmap)
        if image:
            gdip.GdipDisposeImage(image)
        gdip.GdiplusShutdown(token)


def _export_png(circuit, target, check_binding=None, source=None):
    target = Path(os.path.abspath(target))
    if source and (os.path.normcase(str(target)) == os.path.normcase(os.path.abspath(source))
                   or (target.exists() and os.path.samefile(target, source))):
        raise ValueError("图片目标不能覆盖当前电路文件")
    if target.suffix.lower() != ".png":
        raise ValueError("电路图输出目标必须是 PNG 文件")
    target.parent.mkdir(parents=True, exist_ok=True)
    with _stage("GetCircuitImage", "invalid_image"):
        with tempfile.TemporaryDirectory(dir=str(target.parent), prefix=".ms-img-") as folder:
            staged = Path(folder) / "image.png"
            circuit.GetCircuitImage(0, str(staged))  # 导出是副作用，busy 或写盘慢都不重放
            complete = False
            for delay in (0.0, 0.025, 0.05, 0.1, 0.1):
                if delay:
                    time.sleep(delay)
                try:
                    if _png_complete(staged):
                        complete = True
                        break
                except PermissionError:
                    continue
            if not complete:
                raise RuntimeError("Multisim 未生成完整的新 PNG")
            _decode_png(staged)
            if check_binding:
                check_binding()
            staged.replace(target)


def _run(job):
    app, owned = _connect()
    try:
        op = job["op"]
        if not owned and op in {"blank", "image", "components", "analyze", "spice", "replace"}:
            raise ComError("已有 Multisim COM 会话，不接管其他任务", _diagnostic("Connect", "busy"))
        if op == "blank":
            c, bound_name = _new_file(app)
            _check_new_binding(c, bound_name)
            with _stage("SaveAs"):
                c.SaveAs(os.path.abspath(job["out"]))
            return {"out": job["out"]}
        if op == "image":
            path = os.path.abspath(job["ms14"])
            c = _open(app, path)
            _export_png(c, job["out"], check_binding=lambda: _verify_file_binding(c, path), source=path)
            return {"out": job["out"], "last_error": _clean(c.LastErrorMessage)}
        if op == "components":
            path = os.path.abspath(job["ms14"])
            c = _open(app, path)
            with _stage("EnumOutputs"):
                components = list(_read(lambda: c.EnumComponents(0)) or ())
                outputs = list(_read(lambda: c.EnumOutputs(0)) or ())
            _verify_file_binding(c, path)
            return {"components": components, "outputs": outputs}
        if op == "analyze":
            report = _analyze(app, job)
            if any(r["missing"] for r in report["results"]):
                raise ComError("等待仿真输出超时，未发布部分读数", _diagnostic("OutputReady", "timeout"))
            return report
        if op == "spice":
            return _spice(app, job)
        if op == "replace":
            return _replace(app, job)
        raise ValueError(f"未知任务 {op}")
    finally:
        if owned:
            try:
                app.Disconnect()
            except Exception:
                pass


def _error_result(exc):
    detail = exc.diagnostic if isinstance(exc, ComError) else getattr(exc, "native_diagnostic", None)
    info = _checked_diagnostic(detail) or _diagnostic("Circuit", "failed", exc)
    message = info["fix"] if _hresults(exc) else _clean(exc)
    return {"error": f"{type(exc).__name__}: {message}", "diagnostic": info}


if __name__ == "__main__":
    try:
        result = _run(json.loads(sys.stdin.read()))
    except Exception as exc:
        result = _error_result(exc)
    print(json.dumps(result, ensure_ascii=False))
