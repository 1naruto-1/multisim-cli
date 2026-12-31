"""COM worker reliability: ownership, binding, retry, diagnostics, PNG staging, single-frequency AC.

All Multisim interactions are mocked; GDI+ checks run locally without COM.
"""
import base64
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, PropertyMock

import pytest

from multisim_cli import com
from multisim_cli.config import CONFIG

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
SECRET = "private-design-marker-C:\\Users\\alice\\secret.ms14"


def _com_exc(hresult=None, text=SECRET):
    exc = RuntimeError(text)
    if hresult is not None:
        exc.hresult = hresult
    return exc


@pytest.fixture
def bstrs(monkeypatch):
    monkeypatch.setattr(com, "_bstrs", lambda values: list(values))
    monkeypatch.setitem(sys.modules, "pythoncom", SimpleNamespace(Missing=None))


def _circuit(path, **overrides):
    c = Mock()
    c.FileName = str(path)
    c.SimulationState = 0
    c.LastErrorMessage = ""
    c.EnumOutputs.return_value = ["V(out)"]
    c.EnumComponents.return_value = ["R1"]
    c.OutputReady.return_value = True
    c.GetOutputData.return_value = ([[1.0, 2.0, 3.0]], None)
    for key, value in overrides.items():
        setattr(c, key, value)
    return c


def _busy():
    return _com_exc(-2147417846)  # RPC_E_SERVERCALL_RETRYLATER 0x8001010A


def test_connect_rechecks_is_connected_after_connect(monkeypatch):
    app = Mock()
    type(app).IsConnected = PropertyMock(side_effect=[False, False])
    monkeypatch.setitem(sys.modules, "pythoncom", Mock())
    client = Mock()
    client.gencache.EnsureDispatch.return_value = app
    monkeypatch.setitem(sys.modules, "win32com", SimpleNamespace(client=client))
    monkeypatch.setattr(com, "_cache_in_progress", lambda: None)

    with pytest.raises(com.ComError) as caught:
        com._connect()
    assert app.Connect.call_count == 1
    assert app.Disconnect.call_count == 0
    assert caught.value.diagnostic["reason"] == "connection_failed"


def test_connect_retries_busy_isconnected_read(monkeypatch):
    app = Mock()
    type(app).IsConnected = PropertyMock(side_effect=[_busy(), False, True])
    monkeypatch.setitem(sys.modules, "pythoncom", Mock())
    client = Mock()
    client.gencache.EnsureDispatch.return_value = app
    monkeypatch.setitem(sys.modules, "win32com", SimpleNamespace(client=client))
    monkeypatch.setattr(com, "_cache_in_progress", lambda: None)

    connected_app, owned = com._connect()
    assert connected_app is app and owned is True
    assert app.Connect.call_count == 1 and app.Disconnect.call_count == 0


def test_preexisting_connection_never_disconnected_even_on_error(monkeypatch, bstrs):
    ms14 = Path(os.path.abspath("x.ms14"))
    app = Mock(IsConnected=True)
    circuit = _circuit(ms14)
    circuit.DoACSweep.side_effect = RuntimeError("sim failed")
    monkeypatch.setattr(com, "_connect", lambda: (app, False))
    monkeypatch.setattr(com, "_open", lambda a, p: circuit)
    monkeypatch.setattr(com, "_verify_file_binding", lambda *a, **k: None)
    with pytest.raises(Exception):
        com._run({"op": "analyze", "ms14": str(ms14), "analyses": [{"type": "ac", "start": 1, "stop": 10}]})
    assert app.Disconnect.call_count == 0


def test_open_verifies_samefile(tmp_path):
    target = tmp_path / "target.ms14"
    other = tmp_path / "other.ms14"
    target.touch()
    other.touch()

    wrong = Mock(FileName=str(other))
    app = Mock()
    app.OpenFile.return_value = wrong
    with pytest.raises(Exception) as caught:
        com._open(app, str(target))
    diag = caught.value.native_diagnostic if hasattr(caught.value, "native_diagnostic") else caught.value.diagnostic
    assert diag["reason"] == "wrong_circuit"
    assert app.OpenFile.call_count == 1

    # FileName may be empty briefly on the valid proxy; poll it, never re-OpenFile.
    app.OpenFile.reset_mock()
    delayed = Mock()
    type(delayed).FileName = PropertyMock(side_effect=["", str(target)])
    app.OpenFile.return_value = delayed
    assert com._open(app, str(target)) is delayed
    assert app.OpenFile.call_count == 1


def test_open_relative_filename_rejected(tmp_path, monkeypatch):
    target = tmp_path / "target.ms14"
    target.touch()
    monkeypatch.chdir(tmp_path)
    app = Mock()
    app.OpenFile.return_value = Mock(FileName="target.ms14")
    with pytest.raises(Exception):
        com._open(app, str(target))
    assert app.OpenFile.call_count == 1


def test_binding_checked_before_mutations(tmp_path, bstrs):
    target = tmp_path / "target.ms14"
    other = tmp_path / "other.ms14"
    target.touch()
    other.touch()
    c = _circuit(target)

    def enum_then_switch(kind):
        c.FileName = str(other)
        return ["V(out)"]

    c.EnumOutputs.side_effect = enum_then_switch
    with pytest.raises(Exception) as caught:
        com._analyze(_app_opening(c), {"ms14": str(target), "analyses": [{"type": "ac", "frequency": 100}]})
    assert _reason(caught.value) == "wrong_circuit"
    assert c.DoACSingleFrequency.call_count == 0
    assert c.DoACSweep.call_count == 0


def _app_opening(circuit):
    app = Mock()
    app.OpenFile.return_value = circuit
    return app


def _reason(exc):
    diag = getattr(exc, "native_diagnostic", None) or getattr(exc, "diagnostic", None)
    assert diag, f"missing diagnostic on {exc!r}"
    return diag["reason"]


def test_binding_checked_before_publishing_results(tmp_path, bstrs):
    target = tmp_path / "target.ms14"
    other = tmp_path / "other.ms14"
    target.touch()
    other.touch()
    c = _circuit(target)

    def ready_then_switch(name):
        c.FileName = str(other)
        return True

    c.OutputReady.side_effect = ready_then_switch
    with pytest.raises(Exception) as caught:
        com._analyze(_app_opening(c), {
            "ms14": str(target),
            "analyses": [{"type": "ac", "frequency": 100, "outputs": ["V(out)"], "timeout": 1}],
        })
    assert _reason(caught.value) == "wrong_circuit"
    assert c.GetOutputData.call_count == 0


def test_preexisting_simulation_not_stopped_or_replaced(tmp_path, bstrs):
    target = tmp_path / "target.ms14"
    target.touch()
    c = _circuit(target, SimulationState=1)
    with pytest.raises(Exception) as caught:
        com._analyze(_app_opening(c), {
            "ms14": str(target),
            "analyses": [{"type": "tran", "time": 0.01, "outputs": ["V(out)"], "timeout": 0.1}],
        })
    assert _reason(caught.value) in ("busy", "running")
    assert c.RunSimulation.call_count == 0
    assert c.StopSimulation.call_count == 0
    assert c.SetOutputRequest.call_count == 0


def test_own_simulation_stopped_once_on_timeout(tmp_path, bstrs):
    target = tmp_path / "target.ms14"
    target.touch()
    c = _circuit(target, SimulationState=0)
    c.OutputReady.return_value = False
    c.RunSimulation.side_effect = lambda *args: setattr(c, "SimulationState", 1)
    result = com._analyze(_app_opening(c), {
        "ms14": str(target),
        "analyses": [{"type": "tran", "time": 0.01, "outputs": ["V(out)"], "timeout": 0}],
    })
    assert result["results"][0]["missing"] == ["V(out)"]
    assert result["results"][0]["type"] == "tran"
    assert c.StopSimulation.call_count == 1
    assert c.RunSimulation.call_count == 1


def test_cleanup_revalidates_binding_and_never_stops_other_circuit(tmp_path, bstrs):
    target = tmp_path / "target.ms14"
    other = tmp_path / "other.ms14"
    target.touch()
    other.touch()
    c = _circuit(target, SimulationState=0)

    def switch_after_start(duration, flag):
        c.SimulationState = 1
        c.FileName = str(other)

    c.RunSimulation.side_effect = switch_after_start
    c.OutputReady.side_effect = RuntimeError("boom")
    with pytest.raises(Exception):
        com._analyze(_app_opening(c), {
            "ms14": str(target),
            "analyses": [{"type": "tran", "time": 0.01, "outputs": ["V(out)"], "timeout": 1}],
        })
    assert c.StopSimulation.call_count == 0


def test_refuse_busy_clear_before_run(tmp_path, bstrs):
    target = tmp_path / "test.ms14"
    target.touch()
    c = _circuit(target)
    c.ClearOutputRequest.side_effect = _busy()
    with pytest.raises(Exception) as failure:
        com._analyze(_app_opening(c), {
            "ms14": str(target), "analyses": [{"type": "tran", "time": .01, "outputs": ["V(out)"]}],
        })
    assert _reason(failure.value) == "busy"
    c.ClearOutputRequest.assert_called_once()
    c.RunSimulation.assert_not_called()
    c.StopSimulation.assert_not_called()


def test_worker_reports_output_timeout_as_such(tmp_path, bstrs, monkeypatch):
    target = tmp_path / "test.ms14"
    target.touch()
    c = _circuit(target)
    monkeypatch.setattr(com, "_connect", lambda: (_app_opening(c), True))
    with pytest.raises(com.ComError) as failure:
        com._run({"op": "analyze", "ms14": str(target), "analyses": [
            {"type": "op", "outputs": ["V(out)"], "timeout": 0}]})
    assert failure.value.diagnostic["stage"] == "OutputReady" and _reason(failure.value) == "timeout"
    c.DoDCOperatingPoint.assert_called_once()


def test_busy_retry_on_output_reads_not_analysis_calls(tmp_path, bstrs):
    target = tmp_path / "target.ms14"
    target.touch()
    c = _circuit(target)
    c.OutputReady.side_effect = [_busy(), _busy(), True]
    c.GetOutputData.side_effect = [_busy(), ([[1.0, 2.0]], None)]
    result = com._analyze(_app_opening(c), {
        "ms14": str(target),
        "analyses": [{"type": "ac", "frequency": 1000, "outputs": ["V(out)"], "timeout": 5}],
    })
    assert result["results"][0]["data"] == {"V(out)": [[1.0, 2.0]]}
    assert c.DoACSingleFrequency.call_count == 1
    assert c.GetOutputData.call_count == 2


@pytest.mark.parametrize("method", ["OpenFile"])
def test_busy_never_replays_openfile(method):
    busy = _busy()
    app = Mock()
    getattr(app, method).side_effect = busy
    with pytest.raises(Exception) as caught:
        com._open(app, __file__)
    assert _reason(caught.value) == "busy"
    assert getattr(app, method).call_count == 1


@pytest.mark.parametrize("method", ["DoACSingleFrequency", "DoACSweep", "DoDCOperatingPoint"])
def test_busy_never_replays_analysis_dispatch(tmp_path, bstrs, method):
    target = tmp_path / "target.ms14"
    target.touch()
    c = _circuit(target)
    getattr(c, method).side_effect = _busy()
    a = {"type": "ac", "frequency": 100, "outputs": ["V(out)"]}
    if method == "DoACSweep":
        a = {"type": "ac", "start": 10, "stop": 100, "outputs": ["V(out)"]}
    if method == "DoDCOperatingPoint":
        a = {"type": "op", "outputs": ["V(out)"]}
    with pytest.raises(Exception) as caught:
        com._analyze(_app_opening(c), {"ms14": str(target), "analyses": [a]})
    assert _reason(caught.value) == "busy"
    assert getattr(c, method).call_count == 1
    assert c.StopSimulation.call_count == 0


def test_busy_never_replays_runsimulation(tmp_path, bstrs):
    target = tmp_path / "target.ms14"
    target.touch()
    c = _circuit(target)
    c.RunSimulation.side_effect = _busy()
    with pytest.raises(Exception) as caught:
        com._analyze(_app_opening(c), {
            "ms14": str(target),
            "analyses": [{"type": "tran", "time": 0.1, "outputs": ["V(out)"], "timeout": 1}],
        })
    assert _reason(caught.value) == "busy"
    assert c.RunSimulation.call_count == 1
    assert c.StopSimulation.call_count == 0


@pytest.mark.parametrize("code,reason", [
    (0x8001010A, "busy"),
    (0x80010108, "com_disconnected"),
    (0x800706BA, "com_disconnected"),
    (0x80040112, "license_rejected"),
    (0x80040154, "com_unregistered"),
    (0x80070005, "access_denied"),
])
def test_hresult_diagnostics_sanitized(code, reason):
    diag = com._diagnostic("DoACSingleFrequency", "failed", _com_exc(code))
    assert diag["stage"] == "DoACSingleFrequency" and diag["reason"] == reason
    assert diag["hresult"] == f"0x{code:08X}"
    assert isinstance(diag["fix"], str) and diag["fix"]
    assert SECRET not in json.dumps(diag)
    assert set(diag) <= {"stage", "reason", "hresult", "fix"}


def test_license_nested_in_excepinfo_and_permission_error():
    outer = _com_exc(0x80020009)
    outer.excepinfo = (0, None, SECRET, None, 0, 0x80040112 - 0x100000000)
    assert com._diagnostic("Connect", "failed", outer)["reason"] == "license_rejected"
    denied = PermissionError(13, SECRET)
    diag = com._diagnostic("OpenFile", "failed", denied)
    assert diag["reason"] == "access_denied" and SECRET not in json.dumps(diag)


def test_com_error_exposes_diagnostic_and_preserves_message():
    info = {"stage": "Connect", "reason": "busy", "hresult": "0x8001010A", "fix": "later"}
    exc = com.ComError("legacy message", diagnostic=info)
    assert isinstance(exc, RuntimeError)
    assert str(exc) == "legacy message"
    assert exc.diagnostic == info


def test_call_propagates_sanitized_worker_diagnostic(monkeypatch):
    monkeypatch.setitem(CONFIG, "python32", sys.executable)
    payload = {"error": "RuntimeError: worker failed",
               "diagnostic": {"stage": "Connect", "reason": "com_unregistered",
                              "hresult": "0x80040154", "fix": SECRET, "extra": SECRET}}
    monkeypatch.setattr(com.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a[0], 0, json.dumps(payload), ""))
    with pytest.raises(com.ComError) as caught:
        com.call({"op": "image"})
    assert str(caught.value) == "RuntimeError: worker failed"
    assert caught.value.diagnostic["reason"] == "com_unregistered"
    assert caught.value.diagnostic["hresult"] == "0x80040154"
    assert SECRET not in json.dumps(caught.value.diagnostic)
    assert "extra" not in caught.value.diagnostic
    assert caught.value.diagnostic.get("fix")


def test_call_timeout_and_crash_have_diagnostics(monkeypatch):
    monkeypatch.setitem(CONFIG, "python32", sys.executable)

    def timeout(*a, **k):
        raise subprocess.TimeoutExpired(a[0], 1)
    monkeypatch.setattr(com.subprocess, "run", timeout)
    with pytest.raises(com.ComError) as caught:
        com.call({"op": "image"}, timeout=1)
    assert "秒超时" in str(caught.value)
    assert caught.value.diagnostic["reason"] in ("timeout", "worker_timeout")

    monkeypatch.setattr(com.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a[0], 3, "", "crash"))
    with pytest.raises(com.ComError) as caught:
        com.call({"op": "image"})
    assert "退出码 3" in str(caught.value)
    assert caught.value.diagnostic.get("reason")


def test_error_result_payload_keeps_legacy_string_and_clean_diag():
    exc = _com_exc(0x80070005)
    payload = com._error_result(exc)
    assert payload["error"].startswith("RuntimeError: ")
    assert set(payload["diagnostic"]) <= {"stage", "reason", "hresult", "fix"}
    assert SECRET not in json.dumps(payload["diagnostic"])


def test_image_success_valid_decodable_png(tmp_path, monkeypatch):
    ms14 = tmp_path / "a.ms14"
    ms14.touch()
    target = tmp_path / "out.png"
    c = _circuit(ms14)
    c.GetCircuitImage.side_effect = lambda fmt, path: Path(path).write_bytes(PNG)
    app = Mock()
    app.OpenFile.return_value = c
    monkeypatch.setattr(com, "_connect", lambda: (app, True))

    result = com._run({"op": "image", "ms14": str(ms14), "out": str(target)})
    assert result["out"] == str(target)
    assert target.read_bytes() == PNG
    assert c.GetCircuitImage.call_count == 1
    assert c.GetCircuitImage.call_args[0][0] == 0
    assert app.Disconnect.call_count == 1


def test_image_waits_for_async_writer_without_redispatch(tmp_path, monkeypatch):
    ms14 = tmp_path / "a.ms14"
    ms14.touch()
    target = tmp_path / "out.png"
    c = _circuit(ms14)
    c.GetCircuitImage.return_value = None  # writer flushes later
    staged_box = []

    def fake_sleep(delay):
        # Find the staged file path from the single GetCircuitImage call.
        staged = Path(c.GetCircuitImage.call_args[0][1])
        if not staged.exists():
            staged.write_bytes(PNG)

    c.GetCircuitImage.side_effect = lambda fmt, path: staged_box.append(path)
    monkeypatch.setattr(com.time, "sleep", fake_sleep)
    app = Mock()
    app.OpenFile.return_value = c
    monkeypatch.setattr(com, "_connect", lambda: (app, True))

    com._run({"op": "image", "ms14": str(ms14), "out": str(target)})
    assert target.read_bytes() == PNG
    assert c.GetCircuitImage.call_count == 1


@pytest.mark.parametrize("payload", [None, b"", b"invalid", PNG[:35],
                                     b"\x89PNG\r\n\x1a\n" + b"\x00" * 30 + b"IEND\xaeB\x60\x82",
                                     b"\xff\xd8\xff\xe0jpeg"])
def test_image_failure_leaves_previous_target_and_no_leftovers(tmp_path, monkeypatch, payload):
    ms14 = tmp_path / "a.ms14"
    ms14.touch()
    target = tmp_path / "out.png"
    previous = b"previous-good-png"
    target.write_bytes(previous)
    c = _circuit(ms14)

    def export(fmt, path):
        if payload is not None:
            Path(path).write_bytes(payload)

    c.GetCircuitImage.side_effect = export
    app = Mock()
    app.OpenFile.return_value = c
    monkeypatch.setattr(com, "_connect", lambda: (app, True))
    monkeypatch.setattr(com.time, "sleep", lambda s: None)  # do not slow invalid-payload tests

    with pytest.raises(Exception):
        com._run({"op": "image", "ms14": str(ms14), "out": str(target)})
    assert target.read_bytes() == previous
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(["a.ms14", "out.png"])
    assert c.GetCircuitImage.call_count == 1


@pytest.mark.skipif(os.name != "nt", reason="GDI+ decoder runs on Windows")
def test_image_complete_container_but_not_decodable_rejected(tmp_path):
    target = tmp_path / "bad.png"
    fake = b"\x89PNG\r\n\x1a\n" + (13).to_bytes(4, "big") + b"IHDR" + b"\x00" * 13 + b"\x00" * 4 + b"IEND\xaeB\x60\x82"
    target.write_bytes(fake)
    c = Mock()
    c.GetCircuitImage.side_effect = lambda fmt, path: Path(path).write_bytes(fake)
    with pytest.raises(Exception):
        com._export_png(c, target, lambda: None)
    assert target.read_bytes() == fake


def test_image_busy_not_redispatched(tmp_path, monkeypatch):
    ms14 = tmp_path / "a.ms14"
    ms14.touch()
    target = tmp_path / "out.png"
    target.write_bytes(b"old")
    c = _circuit(ms14)
    c.GetCircuitImage.side_effect = _busy()
    app = Mock()
    app.OpenFile.return_value = c
    monkeypatch.setattr(com, "_connect", lambda: (app, True))

    with pytest.raises(Exception):
        com._run({"op": "image", "ms14": str(ms14), "out": str(target)})
    assert target.read_bytes() == b"old"
    assert c.GetCircuitImage.call_count == 1


def test_ac_single_frequency_and_sweep_shapes(tmp_path, bstrs):
    target = tmp_path / "target.ms14"
    target.touch()
    c = _circuit(target)
    rows = [[1000.0, 1.5, -45.0]]
    c.GetOutputData.return_value = (rows, None)
    result = com._analyze(_app_opening(c), {
        "ms14": str(target),
        "analyses": [
            {"type": "ac", "frequency": 2500, "outputs": ["V(out)"], "timeout": 5},
            {"type": "ac", "start": 10, "stop": 10000, "points": 25, "sweep": "oct", "outputs": ["V(out)"]},
        ],
    })
    assert c.DoACSingleFrequency.call_count == 1
    assert c.DoACSingleFrequency.call_args[0] == (2500.0, ["V(out)"])
    assert c.DoACSweep.call_count == 1
    assert c.DoACSweep.call_args[0] == (1, 25, 10.0, 10000.0, ["V(out)"])
    single, sweep = result["results"]
    assert single["type"] == "ac" and single["data"] == {"V(out)": rows} and single["missing"] == []
    assert sweep["type"] == "ac"


def test_new_file_binding_tolerates_empty_filename(tmp_path, monkeypatch):
    out = tmp_path / "blank.ms14"
    app = Mock()
    c = Mock()
    c.FileName = ""
    app.NewFile.return_value = c
    monkeypatch.setattr(com, "_connect", lambda: (app, True))
    result = com._run({"op": "blank", "out": str(out)})
    assert result == {"out": str(out)}
    assert c.SaveAs.call_count == 1
