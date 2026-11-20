"""skill 作为分发单元的约束：结构合规、免安装可运行、COM 执行端自包含。"""
import ast
import importlib.util
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "multisim-cli"
ENTRY = SKILL / "scripts" / "msim.py"


def _package_tool():
    spec = importlib.util.spec_from_file_location("package_tool", ROOT / "tools" / "package.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run(*args, home=None):
    """用干净的环境运行入口脚本：不带 PYTHONPATH，cwd 不在仓库里，模拟装好的 skill。"""
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    if home:
        env["MULTISIM_CLI_HOME"] = str(home)
    return subprocess.run([sys.executable, str(ENTRY), *args], capture_output=True, text=True,
                          encoding="utf-8", env=env, cwd=Path.home(), timeout=120)


def test_skill_valid():
    assert _package_tool().validate() == []


def test_package_zip(tmp_path):
    tool = _package_tool()
    names = zipfile.ZipFile(tool.build(tmp_path)).namelist()
    assert "multisim-cli/SKILL.md" in names and "multisim-cli/scripts/msim.py" in names
    assert not [n for n in names if "__pycache__" in n or n.endswith(".pyc") or n.endswith("config.json")]


def test_entry_runs_without_install(tmp_path):
    r = _run("--version", home=tmp_path)
    assert r.returncode == 0 and r.stdout.startswith("multisim-cli ")


def test_doctor_reports(tmp_path):
    r = _run("doctor", home=tmp_path)
    report = json.loads(r.stdout)
    assert report["home"] == str(tmp_path) and not report["ok"]        # 空的数据目录：没有元件库
    lib = next(c for c in report["checks"] if c["name"] == "library")
    assert not lib["ok"] and "setup" in lib["fix"]


def test_config_unknown_key(tmp_path):
    (tmp_path / "config.json").write_text('{"python_32": "x"}', encoding="utf-8")
    r = _run("check", "nothing.ms14", home=tmp_path)
    assert r.returncode == 1 and "python_32" in json.loads(r.stdout)["error"]


def test_usage_error_is_json(tmp_path):
    """参数错误也要走 stdout 的 JSON 通道，agent 只看 stdout 就能拿到错误。"""
    r = _run("parts", "fetch", home=tmp_path)
    assert r.returncode == 1 and "需要一个参数" in json.loads(r.stdout)["error"]
    r = _run("sim", "x.ms14", home=tmp_path)
    assert r.returncode == 1 and "至少选一种分析" in json.loads(r.stdout)["error"]


def test_com_executor_self_contained():
    """com.py 在 32 位解释器里按文件路径运行，不能相对导入包内其他模块。"""
    tree = ast.parse((SKILL / "scripts" / "multisim_cli" / "com.py").read_text(encoding="utf-8"))
    relative = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.level]
    # 只有调用端的 call() 可以相对导入 config
    allowed = {n.lineno for f in tree.body if isinstance(f, ast.FunctionDef) and f.name == "call"
               for n in ast.walk(f) if isinstance(n, ast.ImportFrom)}
    assert set(relative) <= allowed
