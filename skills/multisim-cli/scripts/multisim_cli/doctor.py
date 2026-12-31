"""环境自检与安装；检查只读。除 --capture 的截图包外，setup 只在数据目录里装东西。"""
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import parts
from .com import PROG_ID
from .config import CONFIG, CONFIG_PATH, HOME, PACKAGE_DIR, com_registration

_UV32 = "cpython-3.12-windows-x86-none"

# 截图依赖的 import 名 → pip 包名；capture_deps 检查和 setup --capture 安装都用这张表，两处不能再各写一份
_CAPTURE_DEPS = {"win32gui": "pywin32", "PIL": "pillow", "numpy": "numpy", "scipy": "scipy"}


def _self_cmd() -> str:
    """调用本工具的命令：在 skill 目录里就是 scripts/msim.py，pip 安装的就是 multisim-cli。"""
    entry = PACKAGE_DIR.parent / "msim.py"
    return f'python "{entry}"' if entry.is_file() else "multisim-cli"


def _item(name, ok, detail, fix=None, needed_by=None, required=True):
    row = {"name": name, "ok": bool(ok), "detail": detail, "required": bool(required)}
    if needed_by:
        row["needed_by"] = needed_by
    if fix and not ok:
        row["fix"] = fix
    return row


_SETUP = f"{_self_cmd()} setup"


def _registration():
    info = com_registration(PROG_ID)
    status = info["status"]
    fix = {"unsupported": "原生 COM 操作需要 Windows + Multisim 14",
           "unreadable": "检查当前账户是否能读取 32 位 COM 注册表"}.get(
               status, "请用 NI 安装器修复 Multisim 32 位自动化组件和 MSInterface.dll；不要手动改注册表")
    return _item("com_registration", status == "registered", info, fix, "preview / sim / spice / parts init|fetch")


def _python32():
    exe, need = CONFIG["python32"], "preview / sim / spice / parts init|fetch"
    if not Path(exe).is_file():
        return _item("python32", False, f"不存在：{exe}", _SETUP, need)
    probe = "import struct, win32com.client; print(struct.calcsize('P') * 8)"
    try:
        r = subprocess.run([exe, "-I", "-c", probe], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return _item("python32", False, f"{exe} 无法运行：{exc}", _SETUP, need)
    if r.returncode != 0:
        return _item("python32", False, f"{exe} 里导入 pywin32 失败：{r.stderr.strip()[-200:]}",
                     _SETUP, need)
    bits = r.stdout.strip()
    return _item("python32", bits == "32", f"{exe}（{bits} 位）", _SETUP, need)


def _capture_deps():
    # setup 可能刚把包装进 site-packages，先清掉 find_spec 的目录缓存
    importlib.invalidate_caches()
    missing = [pkg for mod, pkg in _CAPTURE_DEPS.items() if importlib.util.find_spec(mod) is None]
    return _item("capture_deps", not missing, f"当前 Python {sys.executable}" + (f" 缺 {missing}" if missing else ""),
                 f"{_self_cmd()} setup --capture", "capture")


def _readiness() -> dict:
    """元件库就绪情况，doctor 检查和 setup 共用同一个判定；索引损坏按未就绪处理，错误文本随结果带回。"""
    try:
        return parts.Library().readiness()
    except ValueError as exc:
        return {"ok": False, "count": 0, "missing_struct": [], "error": str(exc)}


def _library():
    state = _readiness()
    if "error" in state:
        return _item("library", False, state["error"], _SETUP, "build / sim / parts")
    detail = (f"{CONFIG['library_dir']}：{state['count']} 种元件"
              + ("" if not state["missing_struct"] else "，缺结构模板"))
    return _item("library", state["ok"], detail, _SETUP, "build / sim / parts")


def _node():
    node, decoder = shutil.which("node"), Path(CONFIG["node_decoder"])
    ok = bool(node) and (decoder / "dist" / "index.cjs").is_file()
    detail = f"node：{node or '未找到'}；decoder：{decoder}" + ("" if decoder.is_dir() else "（不存在）")
    return _item("node_decoder", ok, detail, "npm install -g electronics-workbench-decoder", "parts fetch（可选）",
                 required=False)


def _do(steps, name, argv):
    r = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace")
    steps.append({"step": name, "command": argv, "ok": r.returncode == 0,
                  "detail": (r.stderr or r.stdout).strip()[-300:]})
    return r.returncode == 0


def _init_library(steps) -> bool:
    """在进程内建库，结果或异常写进 steps；不再绕道本包 CLI 的子进程。"""
    try:
        lib = parts.Library()
        r = parts.init_library(lib)
    except Exception as exc:
        steps.append({"step": "parts init", "ok": False, "detail": f"{type(exc).__name__}: {exc}"[-300:]})
        return False
    detail = f"{lib.path}：新增 {len(r['added'])} 种元件，跳过 {r['skipped']}"
    if r["failed"]:
        detail += f"，{len(r['failed'])} 个采集失败（{r['failed'][0]}）"
    steps.append({"step": "parts init", "ok": True, "detail": detail[:300]})
    return True


def _fail(steps, hints, *msgs):
    return {"ok": False, "steps": steps, "hints": hints + list(msgs)}


def _find_uv():
    """uv 可能刚装好、还没进这个进程的 PATH：在 winget 的链接目录里再找一下。"""
    if which := shutil.which("uv"):
        return which
    links = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / "uv.exe"
    return str(links) if links.is_file() else None


def setup(capture=False) -> dict:
    """本机环境搭建：32 位 Python + pywin32、（--capture）截图依赖、元件库。

    缺少 uv 时通过 winget 安装；32 位 Python 由 uv 管理，默认虚拟环境在 HOME 下。
    """
    steps, hints = [], []
    if os.name != "nt":
        return _fail(steps, hints, "setup 只能在 Windows 上运行（Multisim 只有 Windows 版）；"
                                   "在本机上开发只需要 Python 3.10+ 和 uv sync")
    uv = _find_uv()
    if uv is None:
        if not shutil.which("winget"):
            return _fail(steps, hints, "找不到 uv 和 winget；先装 uv：https://docs.astral.sh/uv/")
        if not _do(steps, "install uv", ["winget", "install", "-e", "--id", "astral-sh.uv",
                                         "--accept-source-agreements", "--accept-package-agreements"]):
            return _fail(steps, hints, "winget 安装 uv 失败；手动装 uv 后重试")
        uv = _find_uv()
        if uv is None:
            return _fail(steps, hints, "uv 装好了但 PATH 还没刷新，重开一个终端再跑一次 setup")
    if not _do(steps, "install 32-bit python", [uv, "python", "install", _UV32]):
        return _fail(steps, hints, "安装 32 位 Python 失败")
    exe = CONFIG["python32"]
    default_venv = HOME / ".venv32"
    if Path(exe).parent != default_venv / "Scripts":
        hints.append(f"python32 指向自定义路径 {exe}，setup 不会动它；请确认它是 32 位且装了 pywin32")
    elif _python32()["ok"]:
        steps.append({"step": "python32", "ok": True, "detail": f"{exe} 已可用，跳过重建"})
    else:
        ok = _do(steps, "create .venv32", [uv, "venv", "--clear", "--python", _UV32, str(default_venv)]) \
             and _do(steps, "install pywin32", [uv, "pip", "install", "--python", exe, "pywin32"])
        if not ok:
            return _fail(steps, hints, "创建 .venv32 或安装 pywin32 失败")
    if capture:
        pip = [uv, "pip", "install", "--python", sys.executable]
        _do(steps, "capture deps", [*pip, *_CAPTURE_DEPS.values()])
    else:
        hints.append("截图命令 capture 的依赖没有装；需要截图时跑一次 `setup --capture`")
    if not _readiness()["ok"]:
        if not _init_library(steps):
            return _fail(steps, hints, "元件库初始化失败：确认 Multisim 可用后重试，或用 parts harvest 手工建库")
    report = run()
    return {"ok": report["ok"], "steps": steps, "hints": hints, "doctor": report}


def run() -> dict:
    paths = [_item(key, Path(CONFIG[key]).exists(), CONFIG[key], f"在 {CONFIG_PATH} 里设置 {key}", need)
             for key, need in (("multisim_exe", "preview / sim / capture"), ("samples_dir", "parts init"),
                               ("master_db", "parts fetch"))]
    work = CONFIG["work_dir"]
    checks = paths + [
        _item("work_dir", " " not in work, work, f"在 {CONFIG_PATH} 里把 work_dir 设为不含空格的路径", "sim / spice"),
        _registration(), _python32(), _capture_deps(), _library(), _node(),
    ]
    return {"ok": all(c["ok"] for c in checks if c["required"]), "home": str(HOME), "config": str(CONFIG_PATH),
            "config_exists": CONFIG_PATH.is_file(), "checks": checks}
