"""v1.2: a to-do names a KOL by its KOL总表 ID; /api/kol/locate finds the newest mail of their conversation (any
mailbox signed in) and their private chats, from the ID's addresses kept on disk each time the sheet is read."""

import sys
from pathlib import Path

import pytest
from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402

HEAD = {"X-KOL-Mail": "1"}


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "KOL_IDS", tmp_path / "kol_ids.json")
    monkeypatch.setattr(app, "LOGGED_OUT", False)
    monkeypatch.setattr(app, "folder_index", app.PerAccount(dict))
    monkeypatch.setattr(app, "index_boxes", lambda: ("INBOX", "Sent Items"))
    monkeypatch.setattr(app, "sheet_enabled", lambda: False)

    class Chats:
        def convs(self, ignored=False):
            return [{"key": "tg:1", "kol_id": "K7", "kol_email": "", "last_at": "2026-12-01"},
                    {"key": "dc:2", "kol_id": "", "kol_email": "kol@kol.example.com", "last_at": "2026-12-03"},
                    {"key": "tg:3", "kol_id": "K9", "kol_email": "other@x.example.com", "last_at": "2026-12-04"}]
    monkeypatch.setattr(app, "CHATS", Chats())
    return TestClient(app.app, base_url=f"http://127.0.0.1:{app.PORT}")


def meta(uid, sender, to, date):
    return {"email_id": str(uid), "sender": sender, "recipients": [to], "subject": "Collab", "date": date}


def test_the_newest_mail_and_the_chats_of_a_kol_are_found(world):
    app.save_kol_ids({"K7": {"kol": "Rowan Vale", "emails": ["kol@kol.example.com", "manager@agency.example.com"]}})
    with app.on_account(app.ACCOUNT):
        app.folder_index["INBOX"] = (0, [meta(5, "Kol <kol@kol.example.com>", "me@example.com", "2026-12-01T10:00:00Z")])
        app.folder_index["Sent Items"] = (0, [meta(9, "Me <me@example.com>", "manager@agency.example.com",
                                                   "2026-12-02T10:00:00Z")])
    r = world.get("/api/kol/locate?kol_id=K7", headers=HEAD).json()
    assert r["mail"] == {"account": app.ACCOUNT, "mailbox": "Sent Items", "email_id": "9"}  # every address counts
    assert r["chats"] == ["dc:2", "tg:1"] and r["kol"] == "Rowan Vale" and r["shared"] is False


def test_an_address_several_kols_share_is_not_guessed_between(world):
    app.save_kol_ids({"K7": {"kol": "A", "emails": ["desk@agency.example.com"]},
                      "K8": {"kol": "B", "emails": ["desk@agency.example.com"]}})
    r = world.get("/api/kol/locate?kol_id=K7", headers=HEAD).json()
    assert r["shared"] is True and r["mail"] is None


def test_an_unknown_kol_finds_nothing_and_a_malformed_id_is_refused(world):
    assert world.get("/api/kol/locate?kol_id=K1", headers=HEAD).json()["mail"] is None
    assert world.get("/api/kol/locate?kol_id=../x", headers=HEAD).status_code == 400


def test_reading_the_sheet_keeps_every_address_of_an_id(world, monkeypatch):
    monkeypatch.setattr(app, "sheet_enabled", lambda: True)
    monkeypatch.setattr(app, "chat_rows_cache", {"at": 0.0, "rows": [], "error": None})

    async def sheet_list(fields):
        return [{"ID": "K7", "KOL": "Rowan Vale", "邮箱": "kol@kol.example.com、manager@agency.example.com"}]
    monkeypatch.setattr(app, "sheet_list", sheet_list)
    import asyncio
    asyncio.run(app.chat_rows(force=True))
    assert app.kol_ids()["K7"]["emails"] == ["kol@kol.example.com", "manager@agency.example.com"]
