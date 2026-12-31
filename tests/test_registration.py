import json
from contextlib import nullcontext

import pytest

from multisim_cli import cli, com, config, doctor


class Registry:
    KEY_WOW64_32KEY, KEY_WOW64_64KEY, KEY_READ, HKEY_CLASSES_ROOT = 1, 2, 4, 8

    def __init__(self):
        self.entries = {}

    def OpenKey(self, root, name, _, flags):
        item = self.entries.get((flags, name))
        if item is None:
            raise FileNotFoundError(name)
        return nullcontext(item)

    def QueryValue(self, handle, _):
        return handle


def test_readonly_registration_chain(tmp_path):
    reg = Registry()

    def inspect(registry):
        return config.com_registration(com.PROG_ID, registry)

    clsid = "{D9CBB7A1-6AD6-438B-AD1B-42FB2DB00CAE}"
    key = com.PROG_ID + r"\CLSID"
    assert inspect(reg)["status"] == "missing"
    reg.entries[6, key] = clsid
    assert inspect(reg)["status"] == "wrong_view"
    reg.entries[5, key] = "not-a-guid"
    assert inspect(reg)["status"] == "invalid_clsid"
    reg.entries[5, key] = clsid
    assert inspect(reg)["status"] == "missing_server"
    dll = tmp_path / "MSInterface.dll"
    reg.entries[5, rf"CLSID\{clsid}\InprocServer32"] = f'"{dll}"'
    assert inspect(reg)["status"] == "missing_binary"
    dll.touch()
    assert inspect(reg)["status"] == "registered"


def test_registration_report_contains_repair_hint(monkeypatch):
    monkeypatch.setattr(doctor, "com_registration", lambda _: {"status": "wrong_view"})
    row = doctor._registration()
    assert not row["ok"] and "32" in row["fix"] and row["required"]


def test_cli_propagates_com_diagnostics(monkeypatch, capsys):
    def fail(*a, **kw):
        raise com.ComError("failed", com._diagnostic("OpenFile", "busy"))
    monkeypatch.setattr(com, "call", fail)
    with pytest.raises(SystemExit) as ex:
        cli.main(["preview", "a.ms14", "out.png"])
    doc = json.loads(capsys.readouterr().out)
    assert ex.value.code == 1 and doc["diagnostic"]["stage"] == "OpenFile"
    assert doc["diagnostic"]["reason"] == "busy" and doc["error"].endswith("failed")
