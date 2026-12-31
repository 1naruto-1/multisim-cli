"""本机路径配置：缺省值按注册表里的 Multisim 安装位置给出（14.x 都行），可用数据目录下的 config.json 覆盖。

skill 目录只放代码和文档（升级、重装时整体替换）；元件库、32 位 Python、config.json 都在数据目录 HOME，
默认 %LOCALAPPDATA%\\multisim-cli，可用环境变量 MULTISIM_CLI_HOME 改到别处。
"""
import json
import os
import re
from pathlib import Path, PureWindowsPath

PACKAGE_DIR = Path(__file__).resolve().parent


def _home() -> Path:
    if env := os.environ.get("MULTISIM_CLI_HOME"):
        return Path(env)
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "multisim-cli"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "multisim-cli"


HOME = _home()
CONFIG_PATH = HOME / "config.json"
_COM_CLSID = r"WOW6432Node\CLSID\{D9CBB7A1-6AD6-438B-AD1B-42FB2DB00CAE}\InprocServer32"   # MultisimApp


def com_registration(prog_id, registry=None):
    """仅检查 32 位 COM 注册链；不激活服务，也不据注册状态猜测授权。"""
    if registry is None:
        if os.name != "nt":
            return {"status": "unsupported"}
        import winreg as registry

    def read(key, view=registry.KEY_WOW64_32KEY):
        try:
            with registry.OpenKey(registry.HKEY_CLASSES_ROOT, key, 0, registry.KEY_READ | view) as h:
                value = registry.QueryValue(h, None)
                return value.strip() if isinstance(value, str) else ""
        except FileNotFoundError:
            return ""

    try:
        key = prog_id + r"\CLSID"
        clsid = read(key)
        if not clsid:
            cur = read(prog_id + r"\CurVer")
            if re.fullmatch(re.escape(prog_id) + r"\.\d{1,4}", cur, re.I):
                clsid = read(cur + r"\CLSID")
                if clsid and read(rf"CLSID\{clsid}\ProgID").casefold() != cur.casefold():
                    return {"status": "invalid_clsid"}
        if not clsid:
            return {"status": "wrong_view" if read(key, registry.KEY_WOW64_64KEY) else "missing"}
        if not re.fullmatch(r"\{[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}\}", clsid, re.I):
            return {"status": "invalid_clsid"}
        server = read(rf"CLSID\{clsid}\InprocServer32")
        if not server:
            return {"status": "missing_server"}
        dll = Path(os.path.expandvars(server.strip('"')))
        ok = (dll.is_absolute() and not str(dll).startswith(("\\\\", "//"))
              and dll.name.lower() == "msinterface.dll" and dll.is_file())
        return {"status": "registered" if ok else "missing_binary", "dll": str(dll), "clsid": clsid}
    except OSError:
        return {"status": "unreadable"}


def _install() -> tuple[str, str, str]:
    """multisim.exe、官方示例目录、主元件库的路径：按注册表里的安装目录和版本找，找不到时用 14.0 默认。"""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, _COM_CLSID) as key:
            exe = str(Path(winreg.QueryValue(key, None)).with_name("multisim.exe"))
    except (OSError, ImportError):          # 非 Windows 上没有 winreg 模块
        exe = r"C:\Program Files (x86)\National Instruments\Circuit Design Suite 14.0\multisim.exe"
    m = re.search(r"Circuit Design Suite ([\d.]+)", exe)
    version = m.group(1) if m else "14.0"
    # 这些是 Windows 路径，与宿主平台无关：必须用 PureWindowsPath 解析，否则 POSIX 上整串是单段文件名
    samples = PureWindowsPath(rf"C:\Users\Public\Documents\National Instruments\Circuit Design Suite {version}\samples")
    if not os.path.isdir(str(samples)):
        samples = samples.parent.with_name("Circuit Design Suite 14.0") / "samples"
    db = PureWindowsPath(rf"C:\ProgramData\National Instruments\Circuit Design Suite\{version}\database\MSCOMP_S.PRD")
    if not os.path.isfile(str(db)):
        db = db.parent.parent.with_name("14.0") / "database" / "MSCOMP_S.PRD"
    return exe, str(samples), str(db)


_EXE, _SAMPLES, _DB = _install()

_DEFAULTS = {
    "multisim_exe": _EXE,
    "samples_dir": _SAMPLES,
    "master_db": _DB,
    "node_decoder": str(Path(os.environ.get("APPDATA", "")) / "npm" / "node_modules" / "electronics-workbench-decoder"),
    "python32": str(HOME / ".venv32" / "Scripts" / "python.exe"),
    "library_dir": str(HOME / "parts"),
    "work_dir": r"C:\msim_work",          # DoCommandLine 的工作目录不能有空格
}


def _load() -> dict:
    # utf-8-sig：记事本和 PowerShell 5 写出的文件带 BOM
    try:
        user = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig")) if CONFIG_PATH.exists() else {}
    except json.JSONDecodeError as e:
        raise ValueError(f"{CONFIG_PATH} 不是合法 JSON：修一下或删掉它（删掉就用默认配置）") from e
    if not isinstance(user, dict) or not all(isinstance(v, str) and v.strip() for v in user.values()):
        raise ValueError(f"{CONFIG_PATH} 必须是由非空路径字符串组成的 JSON 对象")
    unknown = set(user) - set(_DEFAULTS)
    if unknown:
        raise ValueError(f"{CONFIG_PATH} 里有未知的键 {sorted(unknown)}，可用的键：{sorted(_DEFAULTS)}")
    return {**_DEFAULTS, **user}


CONFIG = _load()


def library_dir() -> Path:
    return Path(CONFIG["library_dir"])
