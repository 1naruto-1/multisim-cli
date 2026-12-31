"""capture 的资源所有权测试：不启动真的 Multisim，不装截图依赖。

dev 环境没有 pywin32/Pillow/numpy/scipy，而 capture 顶部硬性导入它们：先在 sys.modules 里
塞入空壳模块让 import 通过，测试真正用到的窗口/进程/时间行为再用 monkeypatch 全部换成假实现。
"""
import importlib
import os
import subprocess
import sys
import types

import pytest


def _shell_module(name):
    """空壳模块：属性访问现造占位对象，顶住 capture 里 Image.Image 这类导入期求值的类型注解。"""
    mod = types.ModuleType(name)

    def _getattr(attr):
        if attr.startswith("_"):
            raise AttributeError(attr)
        stub = type(attr, (), {})
        setattr(mod, attr, stub)
        return stub
    mod.__getattr__ = _getattr
    return mod


def _build_stubs():
    """给缺失的依赖造空壳模块。只报缺失的；装了的就用真的。"""
    stubs = {}
    for name in ("numpy", "win32api", "win32con", "win32gui", "win32process", "win32ui"):
        try:
            importlib.import_module(name)
        except ImportError:
            stubs[name] = _shell_module(name)
    try:
        importlib.import_module("PIL.Image")
    except ImportError:
        # PIL 本身不能是空壳：否则 from PIL import Image 拿到的是现造占位而不是子模块
        pil = types.ModuleType("PIL")
        pil.Image = _shell_module("PIL.Image")
        pil.ImageGrab = _shell_module("PIL.ImageGrab")
        pil.__path__ = []       # 冒充包，让 from PIL import Image 能解析子模块
        stubs.update({"PIL": pil, "PIL.Image": pil.Image, "PIL.ImageGrab": pil.ImageGrab})
    try:
        importlib.import_module("scipy.ndimage")
    except ImportError:
        scipy = types.ModuleType("scipy")
        scipy.ndimage = _shell_module("scipy.ndimage")
        scipy.__path__ = []
        stubs.update({"scipy": scipy, "scipy.ndimage": scipy.ndimage})
    return stubs

if os.name != "nt":             # capture 模块级就用 ctypes.windll，非 Windows 根本导入不了
    pytest.skip("capture 只在 Windows 上运行", allow_module_level=True)

# 空壳只在 capture 导入这一刻占用 sys.modules，导入完成立刻撤出：capture 自己持有模块引用，
# 不再需要 sys.modules；留着会被 pytest.approx 这类按 sys.modules 探测 numpy 的代码当真
_stubs = _build_stubs()
sys.modules.update(_stubs)
try:
    from multisim_cli import capture
finally:
    for _name in _stubs:
        sys.modules.pop(_name, None)


class _FakeProc:
    """subprocess.Popen 的假句柄：kill 后 poll 返回退出码，表现和真进程一致。"""

    def __init__(self, pid):
        self.pid = pid
        self.killed = False
        self.exited = False
        self.wait_calls = 0

    def poll(self):
        return 0 if self.exited else None

    def kill(self):
        self.killed = True
        self.exited = True

    def wait(self, timeout=None):
        self.wait_calls += 1
        self.exited = True
        return 0


class _Harness:
    """把 capture 碰到的外部世界全部换成可观测的假实现：窗口枚举、Popen、taskkill、ShowWindow、时钟。"""

    def __init__(self, monkeypatch):
        self.procs = []
        self.taskkills = []
        self.show_calls = []
        self.now = 1000.0
        self._monkeypatch = monkeypatch
        monkeypatch.setattr(capture, "time", types.SimpleNamespace(time=self._time, sleep=self._sleep))
        monkeypatch.setattr(capture, "zoom_fit", lambda main: None)
        monkeypatch.setattr(capture, "win32api", types.SimpleNamespace(PostMessage=lambda *a: None))
        monkeypatch.setattr(capture, "win32con", types.SimpleNamespace(
            SW_HIDE=0, SW_SHOW=5, SW_MAXIMIZE=3, VK_F5=0x74, VK_F6=0x75, WM_KEYDOWN=0x100, WM_KEYUP=0x101))
        monkeypatch.setattr(capture, "win32gui", types.SimpleNamespace(
            ShowWindow=self._show_window,
            GetWindowRect=lambda hwnd: (0, 0, 800, 600),
            EnumChildWindows=lambda hwnd, cb, arg: None))
        monkeypatch.setattr(capture, "subprocess", types.SimpleNamespace(
            Popen=self._popen, run=self._run, TimeoutExpired=subprocess.TimeoutExpired))

    def _time(self):
        return self.now

    def _sleep(self, seconds):
        self.now += seconds          # 假时钟随 sleep 前进：超时循环立刻走完，不等真时间

    def _show_window(self, hwnd, cmd):
        self.show_calls.append((hwnd, cmd))

    def _popen(self, cmd, **kw):
        proc = _FakeProc(4000 + len(self.procs))
        self.procs.append(proc)
        return proc

    def _run(self, cmd, **kw):
        if cmd[0] == "taskkill":
            self.taskkills.append(int(cmd[2]))
        return types.SimpleNamespace(returncode=0)

    def launch_fresh(self):
        """没有已打开的窗口：capture 自己 Popen 之后，窗口出现在最新存活的自有进程里。"""
        def find(stem):
            live = [p for p in self.procs if p.poll() is None]
            return (777, live[-1].pid) if live else (None, None)
        self._monkeypatch.setattr(capture, "find_main", find)

    def launch_handed_off(self, pid=9999):
        """启动的 multisim.exe 把文档转交给已在运行的实例：窗口 pid 不是 Popen pid。"""
        def find(stem):
            return (777, pid) if self.procs else (None, None)
        self._monkeypatch.setattr(capture, "find_main", find)
        return pid

    def reuse_existing(self, hwnd=777, pid=9999):
        """用户已经自己打开了这份设计：capture 复用窗口，绝不拥有进程。"""
        self._monkeypatch.setattr(capture, "find_main", lambda stem: (hwnd, pid))
        return hwnd, pid

    def window_never_appears(self):
        self._monkeypatch.setattr(capture, "find_main", lambda stem: (None, None))


@pytest.fixture
def harness(monkeypatch):
    return _Harness(monkeypatch)


def _fake_run_once(monkeypatch, outcomes):
    """run_once 换成按轮次给结果的假实现；capture 若超额多跑一轮，索引越界直接翻车。"""
    sessions = []

    def run(session, out, wait, timeout):
        sessions.append(session)
        outcome = outcomes[len(sessions) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        warnings, worst = outcome
        return {"ms14": str(session.ms14), "images": {}, "warnings": list(warnings)}, worst
    monkeypatch.setattr(capture, "run_once", run)
    return sessions


def _spy_set_sim_time(monkeypatch):
    calls = []
    monkeypatch.setattr("multisim_cli.capture.set_sim_time", lambda ms14, t: calls.append((ms14, t)))
    return calls


def test_session_close_kills_owned_process_once(harness):
    s = capture.DesignSession("x.ms14")
    s.launched = True
    s.proc = _FakeProc(4000)
    s.pid = s.proc.pid             # 句柄和窗口同一进程：杀句柄就够，不该再 taskkill
    s.close()
    s.close()                      # 幂等：第二次不再动手
    assert s.proc.killed and s.proc.wait_calls == 1
    assert harness.taskkills == []


def test_session_close_never_taskkills_when_window_pid_differs(harness):
    """multisim.exe 把文档转交给已在运行的实例时，窗口 pid 属于用户进程，不能当成自己的资源杀掉。"""
    s = capture.DesignSession("x.ms14")
    s.launched = True
    s.proc, s.pid = _FakeProc(4000), 9999
    assert s.handed_off and not s.owns_window_process
    s.close()
    assert s.proc.killed and harness.taskkills == []


def test_session_detach_releases_ownership(harness):
    s = capture.DesignSession("x.ms14")
    s.launched = True
    s.proc = _FakeProc(4000)
    s.pid = s.proc.pid
    s.detach()
    s.close()
    assert not s.proc.killed and harness.taskkills == []
    assert s.closed and s.detached


def test_session_close_taskkill_fallback_uses_owned_popen_pid(harness):
    """转交后 kill/wait 失败时，兜底也只能杀本次 Popen 的 pid，绝不能碰窗口所属的用户 pid。"""

    class StuckProc(_FakeProc):
        def kill(self):
            self.killed = True

        def wait(self, timeout=None):
            raise subprocess.TimeoutExpired(["multisim"], timeout)

    s = capture.DesignSession("x.ms14")
    s.launched = True
    s.proc, s.pid = StuckProc(4000), 9999
    s.close()
    assert harness.taskkills == [4000]


def test_session_close_reused_process_is_noop(harness):
    s = capture.DesignSession("x.ms14")
    s.launched = False
    s.main, s.pid = 777, 9999
    s.close()
    assert harness.taskkills == [] and harness.procs == []


def test_owned_process_closed_when_run_once_fails(harness, monkeypatch, tmp_path):
    harness.launch_fresh()
    monkeypatch.setattr(capture, "sweep_info", lambda p: (None, None))
    _fake_run_once(monkeypatch, [RuntimeError("截图中途爆炸")])
    with pytest.raises(RuntimeError, match="截图中途爆炸"):
        capture.capture(tmp_path / "x.ms14", tmp_path / "out")
    assert harness.procs[0].killed and harness.taskkills == []


def test_owned_process_closed_when_window_times_out(harness, monkeypatch, tmp_path):
    """启动后一直等不到窗口：open 抛超时异常，已启动的进程仍要被关掉。"""
    harness.window_never_appears()
    monkeypatch.setattr(capture, "sweep_info", lambda p: (None, None))
    monkeypatch.setattr(capture, "run_once", lambda *a: pytest.fail("不该走到运行阶段"))
    with pytest.raises(RuntimeError, match="超时"):
        capture.capture(tmp_path / "x.ms14", tmp_path / "out")
    assert harness.procs[0].killed and harness.taskkills == []


@pytest.mark.parametrize("raises", [True, False])
def test_reused_process_never_closed(harness, monkeypatch, tmp_path, raises):
    harness.reuse_existing()
    monkeypatch.setattr(capture, "sweep_info", lambda p: (None, None))
    outcome = RuntimeError("截图中途爆炸") if raises else ([], 1.0)
    _fake_run_once(monkeypatch, [outcome])
    if raises:
        with pytest.raises(RuntimeError):
            capture.capture(tmp_path / "x.ms14", tmp_path / "out")
    else:
        capture.capture(tmp_path / "x.ms14", tmp_path / "out")
    assert harness.procs == [] and harness.taskkills == []


@pytest.mark.parametrize("keep_open,expect_alive", [(True, True), (False, False)])
def test_keep_open_controls_final_session(harness, monkeypatch, tmp_path, keep_open, expect_alive):
    harness.launch_fresh()
    monkeypatch.setattr(capture, "sweep_info", lambda p: (None, None))
    _fake_run_once(monkeypatch, [([], 0.95)])
    result = capture.capture(tmp_path / "x.ms14", tmp_path / "out", keep_open=keep_open)
    assert harness.procs[0].killed != expect_alive
    assert harness.taskkills == []
    assert result["warnings"] == []        # 覆盖率 0.95 ≥ 0.9，不该有警告


def test_low_coverage_owned_retries_at_most_once(harness, monkeypatch, tmp_path):
    harness.launch_fresh()
    monkeypatch.setitem(capture.CONFIG, "work_dir", str(tmp_path / "work"))
    (tmp_path / "x.ms14").write_bytes(b"original")
    monkeypatch.setattr(capture, "sweep_info", lambda p: (0.5, 0.01))
    sessions = _fake_run_once(monkeypatch, [(["第一轮警告"], 0.5), (["第二轮警告"], 0.4)])
    sim_time_calls = _spy_set_sim_time(monkeypatch)
    result = capture.capture(tmp_path / "x.ms14", tmp_path / "out", keep_open=True)
    assert len(sessions) == 2              # 第二轮覆盖率仍然低，也不会再有第三轮
    assert len(sim_time_calls) == 1
    new_time = 0.5 + (0.99 - 0.5) * 0.01
    assert sim_time_calls[0][1] == pytest.approx(new_time)
    assert result["sim_time_adjusted"] == pytest.approx(new_time)
    assert result["ms14"] == str(tmp_path / "x.ms14")
    assert sessions[1].ms14 != sessions[0].ms14
    assert sessions[1].ms14 == sim_time_calls[0][0]
    assert result["working_copy"] == str(sessions[1].ms14)
    assert sessions[1].ms14.is_file() and sessions[1].ms14.name == "x.ms14"
    assert result["warnings"][:2] == ["第一轮警告", "第二轮警告"]
    assert any("40%" in w for w in result["warnings"])
    # keep_open 只保留最终成功的会话：第一轮的重试进程即使 keep_open 也被关掉，第二轮 detach 留下
    assert harness.procs[0].killed
    assert not harness.procs[1].killed
    assert harness.taskkills == []
    assert sessions[0] is not sessions[1] and sessions[0].closed


@pytest.mark.parametrize("failed", [False, True])
def test_retry_preserves_input_even_on_failure(harness, monkeypatch, tmp_path, failed):
    import xml.etree.ElementTree as ET

    harness.launch_fresh()
    monkeypatch.setitem(capture.CONFIG, "work_dir", str(tmp_path / "work"))
    source = tmp_path / "x.ms14"
    capture.xmlio.save(ET.Element("CIITDiagram", SimState="DEFAULT_INST_SETTINGS TSTOP:double{0.5}"), source)
    original = source.read_bytes()
    monkeypatch.setattr(capture, "sweep_info", lambda p: (0.5, 0.01))
    sessions = _fake_run_once(monkeypatch, [([], 0.5), RuntimeError("重试失败") if failed else ([], 1)])
    if failed:
        with pytest.raises(RuntimeError, match="重试失败"):
            capture.capture(source, tmp_path / "out")
    else:
        result = capture.capture(source, tmp_path / "out")
        assert result["ms14"] == str(source) and "working_copy" not in result
    assert source.read_bytes() == original
    assert not sessions[1].ms14.parent.exists()


def test_low_coverage_reused_never_retries(harness, monkeypatch, tmp_path):
    harness.reuse_existing()
    monkeypatch.setattr(capture, "sweep_info", lambda p: (0.5, 0.01))
    sessions = _fake_run_once(monkeypatch, [(["w"], 0.4)])
    sim_time_calls = _spy_set_sim_time(monkeypatch)
    result = capture.capture(tmp_path / "x.ms14", tmp_path / "out")
    assert len(sessions) == 1 and sim_time_calls == []
    assert "sim_time_adjusted" not in result
    assert any("40%" in w for w in result["warnings"])
    assert harness.procs == [] and harness.taskkills == []


def test_handed_off_process_never_retries_or_taskkills(harness, monkeypatch, tmp_path):
    """转交给已运行实例时窗口不属于本次启动：既不能重试杀它，也要如实警告没有自动关闭。"""
    harness.launch_handed_off(pid=9999)
    monkeypatch.setattr(capture, "sweep_info", lambda p: (0.5, 0.01))
    sessions = _fake_run_once(monkeypatch, [(["w"], 0.4)])
    sim_time_calls = _spy_set_sim_time(monkeypatch)
    result = capture.capture(tmp_path / "x.ms14", tmp_path / "out")
    assert len(sessions) == 1 and sim_time_calls == []
    assert "sim_time_adjusted" not in result
    assert harness.taskkills == []
    assert any("已在运行的实例" in w for w in result["warnings"])


@pytest.mark.parametrize("sim_time,sweep", [(None, 0.01), (0.5, None), (1e21, 0.01), (0.0, 0.01)])
def test_no_retry_without_finite_sim_time(harness, monkeypatch, tmp_path, sim_time, sweep):
    """sim_time 缺失/无限/为零或 sweep 缺失时没法推算该加多久：覆盖率再低也不重试。"""
    harness.launch_fresh()
    monkeypatch.setattr(capture, "sweep_info", lambda p: (sim_time, sweep))
    sessions = _fake_run_once(monkeypatch, [([], 0.3)])
    sim_time_calls = _spy_set_sim_time(monkeypatch)
    capture.capture(tmp_path / "x.ms14", tmp_path / "out")
    assert len(sessions) == 1 and sim_time_calls == []


def test_panels_come_from_instrument_registry(harness, monkeypatch):
    """面板识别不能再靠 capture 里的平行硬编码：注册表换成什么，窗口识别就用什么。"""
    monkeypatch.setattr(capture.instruments, "panel_hints", lambda: ("ZZZ",))
    monkeypatch.setattr(capture, "top_windows", lambda pid: [
        (11, "ZZZ 面板", "#32770", 9999),
        (22, "XSC1-示波器", "#32770", 9999),
        (33, "ZZZ 主窗口", "Multisim", 9999),
    ])
    assert capture.panels(9999, 777) == [(11, "ZZZ 面板")]


def test_hidden_panels_restored_on_exception(harness, monkeypatch):
    monkeypatch.setattr(capture, "panels", lambda pid, main: [(11, "XSC1-示波器"), (22, "XBP1-波特")])
    with pytest.raises(RuntimeError, match="截图中途爆炸"):
        with capture.hidden_panels(9999, 777):
            raise RuntimeError("截图中途爆炸")
    assert harness.show_calls == [(11, 0), (22, 0), (11, 5), (22, 5)]     # SW_HIDE=0, SW_SHOW=5


def test_hidden_panels_restored_on_success(harness, monkeypatch):
    monkeypatch.setattr(capture, "panels", lambda pid, main: [(11, "XSC1-示波器")])
    with capture.hidden_panels(9999, 777):
        pass
    assert harness.show_calls == [(11, 0), (11, 5)]


def test_hidden_panels_restore_failure_does_not_mask(harness, monkeypatch):
    """恢复时某个面板已经没了：其余面板照样恢复，正文的异常不被掩盖。"""
    monkeypatch.setattr(capture, "panels", lambda pid, main: [(11, "XSC1"), (22, "XBP1")])

    def show_window(hwnd, cmd):
        if hwnd == 11 and cmd == 5:
            raise RuntimeError("面板已被用户关掉")
        harness.show_calls.append((hwnd, cmd))
    monkeypatch.setattr(capture, "win32gui", types.SimpleNamespace(ShowWindow=show_window))
    with pytest.raises(RuntimeError, match="正文异常"):
        with capture.hidden_panels(9999, 777):
            raise RuntimeError("正文异常")
    assert (22, 5) in harness.show_calls


def test_hidden_panels_restores_panels_hidden_before_hide_failure(harness, monkeypatch):
    """隐藏到一半失败时，已经藏掉的面板也要恢复，不能半藏半露。"""
    monkeypatch.setattr(capture, "panels", lambda pid, main: [(11, "XSC1"), (22, "XBP1")])

    def show_window(hwnd, cmd):
        if hwnd == 22 and cmd == 0:
            raise RuntimeError("隐藏失败")
        harness.show_calls.append((hwnd, cmd))
    monkeypatch.setattr(capture, "win32gui", types.SimpleNamespace(ShowWindow=show_window))
    with pytest.raises(RuntimeError, match="隐藏失败"):
        with capture.hidden_panels(9999, 777):
            pass
    assert harness.show_calls == [(11, 0), (11, 5)]


class _FakeImage:
    def __init__(self):
        self.saved = []

    def save(self, path):
        self.saved.append(str(path))


def test_run_once_returns_result_and_worst(harness, monkeypatch, tmp_path):
    harness.launch_fresh()
    monkeypatch.setattr(capture, "panels", lambda pid, main: [])
    monkeypatch.setattr(capture, "grab", lambda hwnd: _FakeImage())
    monkeypatch.setattr(capture, "crop_ink", lambda img: img)
    monkeypatch.setattr(capture, "bring_to_front", lambda hwnd: False)
    monkeypatch.setattr("multisim_cli.com.call",
                        lambda job, **kw: (_ for _ in ()).throw(RuntimeError("没有 32 位 Python")))
    with capture.design_session(tmp_path / "x.ms14") as session:
        assert session.launched and session.main == 777
        result, worst = capture.run_once(session, tmp_path, wait=0, timeout=5)
    assert worst == 1.0
    assert result["images"]["circuit"].endswith("x_circuit.png")
    assert any("没有仪器面板弹出" in w for w in result["warnings"])
    assert any("ExportImage 导出电路图失败" in w for w in result["warnings"])
    assert any("切到前台" in w for w in result["warnings"])
    assert harness.procs[0].killed         # with 退出即收尾，不靠 capture 层兜底
