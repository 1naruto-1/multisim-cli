"""环境自检：逐项检查本机条件，不满足的给出修复命令。只读，不改动任何东西。"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from .config import CONFIG, CONFIG_PATH, HOME, PACKAGE_DIR

_UV32 = "cpython-3.12-windows-x86-none"


def _self_cmd() -> str:
    """调用本工具的命令：在 skill 目录里就是 scripts/msim.py，pip 安装的就是 multisim-cli。"""
    entry = PACKAGE_DIR.parent / "msim.py"
    return f'python "{entry}"' if entry.is_file() else "multisim-cli"


def _item(name, ok, detail, fix=None, needed_by=None):
    row = {"name": name, "ok": bool(ok), "detail": detail}
    if needed_by:
        row["needed_by"] = needed_by
    if fix and not ok:
        row["fix"] = fix
    return row


_SETUP = f"{_self_cmd()} setup"


def _python32():
    exe, need = CONFIG["python32"], "preview / sim / spice / parts init|fetch"
    if not Path(exe).is_file():
        return _item("python32", False, f"不存在：{exe}", _SETUP, need)
    probe = "import struct, win32com.client; print(struct.calcsize('P') * 8)"
    r = subprocess.run([exe, "-I", "-c", probe], capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        return _item("python32", False, f"{exe} 里导入 pywin32 失败：{r.stderr.strip()[-200:]}",
                     _SETUP, need)
    bits = r.stdout.strip()
    return _item("python32", bits == "32", f"{exe}（{bits} 位）", _SETUP, need)


def _capture_deps():
    # setup 可能刚把包装进 site-packages，先清掉 find_spec 的目录缓存
    importlib.invalidate_caches()
    mods = {"win32gui": "pywin32", "PIL": "pillow", "numpy": "numpy", "scipy": "scipy"}
    missing = [pkg for mod, pkg in mods.items() if importlib.util.find_spec(mod) is None]
    return _item("capture_deps", not missing, f"当前 Python {sys.executable}" + (f" 缺 {missing}" if missing else ""),
                 f"{_self_cmd()} setup --capture", "capture")


def _library():
    lib = Path(CONFIG["library_dir"])
    index = lib / "index.json"
    try:
        count = len(json.loads(index.read_text(encoding="utf-8"))) if index.is_file() else 0
    except json.JSONDecodeError:
        count = 0                                 # 损坏的索引当没建库处理，提示 setup 重建
    struct_ok = (lib / "_struct").is_dir()
    return _item("library", count > 0 and struct_ok, f"{lib}：{count} 种元件" + ("" if struct_ok else "，缺结构模板"),
                 f"{_self_cmd()} setup", "build / sim / parts")


def _node():
    node, decoder = shutil.which("node"), Path(CONFIG["node_decoder"])
    ok = bool(node) and (decoder / "dist" / "index.cjs").is_file()
    detail = f"node：{node or '未找到'}；decoder：{decoder}" + ("" if decoder.is_dir() else "（不存在）")
    return _item("node_decoder", ok, detail, "npm install -g electronics-workbench-decoder", "parts fetch（可选）")


# ---------------------------------------------------------------------------
# setup：执行 doctor 报告的修复步骤；只往数据目录 HOME 和（加 --capture 时）当前解释器里装东西
# ---------------------------------------------------------------------------
def _do(steps, name, argv, **kw):
    r = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", **kw)
    steps.append({"step": name, "command": argv, "ok": r.returncode == 0,
                  "detail": (r.stderr or r.stdout).strip()[-300:]})
    return r.returncode == 0


def _fail(steps, hints, *msgs):
    return {"ok": False, "steps": steps, "hints": hints + list(msgs)}


def _cli_argv(*args) -> list:
    """本工具自己的一次调用：有入口脚本就用它，否则 -m 调包。"""
    entry = PACKAGE_DIR.parent / "msim.py"
    if entry.is_file():
        return [sys.executable, str(entry), *args]
    return [sys.executable, "-m", "multisim_cli", *args]


def _find_uv():
    """uv 可能刚装好、还没进这个进程的 PATH：在 winget 的链接目录里再找一下。"""
    if which := shutil.which("uv"):
        return which
    links = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / "uv.exe"
    return str(links) if links.is_file() else None


def setup(capture=False) -> dict:
    """本机环境搭建：32 位 Python + pywin32、（--capture）截图依赖、元件库。

    全部写进数据目录 HOME 和该目录下的 .venv32，不动系统 Python。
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
        # uv pip 能装到任意解释器；系统 Python 没有 uv 时用自带的 pip
        pip = [uv, "pip", "install", "--python", sys.executable] if uv \
            else [sys.executable, "-m", "pip", "install"]
        _do(steps, "capture deps", [*pip, "pywin32", "pillow", "numpy", "scipy"])
    else:
        hints.append("截图命令 capture 的依赖没有装；需要截图时跑一次 `setup --capture`")
    if not (Path(CONFIG["library_dir"]) / "index.json").is_file():
        if not _do(steps, "parts init", _cli_argv("parts", "init"), env=os.environ.copy()):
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
        _python32(), _capture_deps(), _library(), _node(),
    ]
    required = [c for c in checks if c["name"] != "node_decoder"]
    return {"ok": all(c["ok"] for c in required), "home": str(HOME), "config": str(CONFIG_PATH),
            "config_exists": CONFIG_PATH.is_file(), "checks": checks}
