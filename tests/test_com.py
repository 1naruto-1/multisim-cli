"""COM 调用端只拥有隔离的 Python 子进程，不拥有任务期间新出现的进程。"""
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from multisim_cli import com
from multisim_cli.config import CONFIG


@pytest.mark.parametrize("failure", ["timeout", "crash", "error", "invalid", "bad_exit"])
def test_failed_call_never_kills_unrelated_processes(monkeypatch, failure):
    monkeypatch.setitem(CONFIG, "python32", sys.executable)
    commands = []
    snapshots = iter(['"multisim.exe","11"', '"multisim.exe","11"\n"multisim.exe","22"'])

    def run(cmd, **kwargs):
        commands.append(cmd)
        if cmd[0] == "tasklist":
            return SimpleNamespace(stdout=next(snapshots))
        if cmd[0] == "taskkill":
            return
        assert cmd[:2] == [sys.executable, "-I"]
        if failure == "timeout":
            raise subprocess.TimeoutExpired(cmd, 5)
        output = {"crash": "", "error": '{"error":"failed"}', "invalid": "[]", "bad_exit": "{}"}
        return subprocess.CompletedProcess(cmd, int(failure in ("crash", "bad_exit")), output[failure], "")

    monkeypatch.setattr(com.subprocess, "run", run)
    with pytest.raises(com.ComError):
        com.call({"op": "image"})
    assert [cmd[0] for cmd in commands] == [sys.executable]


@pytest.mark.parametrize("connected", [True, False])
def test_disconnect_only_own_connection(monkeypatch, connected):
    app = Mock(IsConnected=connected)
    monkeypatch.setitem(sys.modules, "pythoncom", Mock())
    monkeypatch.setitem(sys.modules, "win32com", SimpleNamespace(client=Mock()))
    sys.modules["win32com"].client.gencache.EnsureDispatch.return_value = app
    monkeypatch.setattr(com, "_repair_gen_py", lambda: None)
    with pytest.raises(ValueError, match="未知任务"):
        com._run({"op": "invalid"})
    assert app.Connect.call_count == app.Disconnect.call_count == int(not connected)


def test_spice_timeout_does_not_publish_partial_raw(tmp_path):
    app = Mock()
    circuit = app.NewFile.return_value
    circuit.SimulationState = True
    circuit.DoCommandLine.side_effect = lambda *_: (tmp_path / "result.raw").write_bytes(b"partial")
    with pytest.raises(TimeoutError, match="超时"):
        com._spice(app, {"work": str(tmp_path), "timeout": 0, "commands": [], "netlist": "test"})
    circuit.StopSimulation.assert_called_once()
