"""An open workbook in the Running Object Table that does not answer (2026-11-30: a stuck Excel made every write fail
with "AttributeError: <unknown>.Application" for an hour and a half, because win32com hid the COM error). Busy or
closed Excel must surface as those COM errors, anything else must queue, in kol.py and in usersheet.py alike. The ROT
is faked; pythoncom itself is real, so this runs on Windows only."""

import sys
from pathlib import Path

import pytest

if sys.platform != "win32":
    pytest.skip("COM is Windows only", allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sheet"))

import pythoncom  # noqa: E402
import pywintypes  # noqa: E402

import kol  # noqa: E402
import usersheet as us  # noqa: E402

BUSY = -2147418111      # RPC_E_CALL_REJECTED
GONE = -2147417848      # RPC_E_DISCONNECTED
E_FAIL = -2147467259    # 0x80004005


class FakeDisp:
    def __init__(self, hresult):
        self.hresult = hresult

    def GetIDsOfNames(self, name):
        raise pywintypes.com_error(self.hresult, "refused", None, None)


class FakeObj:
    def __init__(self, disp):
        self.disp = disp

    def QueryInterface(self, iid):
        return self.disp


class FakeMoniker:
    def __init__(self, path):
        self.path = path

    def GetDisplayName(self, ctx, other):
        return str(self.path.resolve())


class FakeRot:
    def __init__(self, path, hresult):
        self.path, self.hresult = path, hresult

    def __iter__(self):
        return iter([FakeMoniker(self.path)])

    def GetObject(self, moniker):
        return FakeObj(FakeDisp(self.hresult))


@pytest.fixture
def book(tmp_path):
    path = tmp_path / "KOL总表.xlsx"
    path.write_bytes(b"")
    return path


def stuck_excel(monkeypatch, path, hresult):
    monkeypatch.setattr(pythoncom, "GetRunningObjectTable", lambda: FakeRot(path, hresult))


def test_busy_excel_surfaces_as_busy_com_error(monkeypatch, book):
    stuck_excel(monkeypatch, book, BUSY)
    with pytest.raises(pywintypes.com_error) as info:
        kol.find_open_workbook(book)
    assert kol.is_com_error(info.value, kol.BUSY_HRESULTS)


def test_closed_excel_surfaces_as_gone_com_error(monkeypatch, book):
    stuck_excel(monkeypatch, book, GONE)
    with pytest.raises(pywintypes.com_error) as info:
        kol.find_open_workbook(book)
    assert kol.is_com_error(info.value, kol.GONE_HRESULTS)


def test_other_com_error_is_unavailable_not_a_failure(monkeypatch, book):
    stuck_excel(monkeypatch, book, E_FAIL)
    with pytest.raises(kol.Unavailable, match="0x80004005"):
        kol.find_open_workbook(book)


def test_usersheet_turns_it_into_its_own_unavailable(monkeypatch, book):
    stuck_excel(monkeypatch, book, E_FAIL)
    with pytest.raises(us.Unavailable, match="0x80004005"):
        with us.ExcelGrid(book):
            pass


def test_usersheet_busy_excel_stays_transient(monkeypatch, book):
    stuck_excel(monkeypatch, book, BUSY)
    with pytest.raises(pywintypes.com_error) as info:
        with us.ExcelGrid(book):
            pass
    assert us.is_transient(info.value)
