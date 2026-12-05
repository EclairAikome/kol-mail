"""v1.2 phase 4 in app.py: bodies kept in the mail store and served from it only while the folder index still lists
that UID with the same Message-ID (and the store kept it whole, sanitized by the current rules); text-only rows feed
the search; a moved mail or a logged-out account leaves the store; the search finds body words on this computer and
says where; the backfill reads in the owner's order and waits while the owner works. KOL_MAILSTORE=0: none of it."""

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
import mailhtml  # noqa: E402
import mailstore  # noqa: E402

ME = app.ACCOUNT


def mail(uid, mid=None, body="Hello", sender="Kol <kol@kol.example.com>", whole=True, subject="Collab"):
    m = {"email_id": str(uid), "message_id": mid or f"<{uid}@x>", "date": "2026-12-01T10:00:00Z", "sender": sender,
         "recipients": ["me@example.com"], "subject": subject, "body": body, "attachments": []}
    if whole:
        m["kolmail"] = {"html": "<p>x</p>", "sanitized": True}
    return m


@pytest.fixture
def kept(tmp_path, monkeypatch):
    s = mailstore.Store(tmp_path / "mailstore.sqlite3")
    monkeypatch.setattr(app, "MAILSTORE", True)
    monkeypatch.setattr(app, "STORE", s)
    monkeypatch.setattr(app, "HTML_MAIL", True)
    monkeypatch.setattr(app.MailBridge, "whole_missing", False)
    monkeypatch.setattr(app, "bodies", app.PerAccount(app.collections.OrderedDict))
    monkeypatch.setattr(app, "learn_person", lambda m: None)
    monkeypatch.setattr(app, "folder_index", app.PerAccount(dict))
    monkeypatch.setattr(app, "lists", app.PerAccount(dict))

    async def known():
        return None
    monkeypatch.setattr(app, "folders_known", known)
    return s


def index(box, *mails):
    app.folder_index[box] = (app.time.time(), [{k: m[k] for k in ("email_id", "message_id", "sender", "recipients",
                                                                  "subject", "date")} for m in mails])


def test_a_body_read_once_opens_from_the_store_after_a_restart(kept):
    m = mail(5)
    index("INBOX", m)
    app.remember_body(("INBOX", "5"), m)
    app.bodies.clear()  # a restart empties the memory
    got = app.cached_body(("INBOX", "5"))
    assert got is not None and got["kolmail"]["html"] == "<p>x</p>"


def test_a_moved_mail_a_reused_uid_or_older_sanitizing_is_read_again(kept, monkeypatch):
    app.remember_body(("INBOX", "5"), mail(5))
    app.bodies.clear()
    assert app.cached_body(("INBOX", "5")) is None             # not in the folder index: moved or deleted
    index("INBOX", mail(5, mid="<another@x>"))
    assert app.cached_body(("INBOX", "5")) is None             # the UID now holds another mail
    index("INBOX", mail(5))
    monkeypatch.setattr(mailhtml, "SANITIZER_VERSION", mailhtml.SANITIZER_VERSION + 1)
    assert app.cached_body(("INBOX", "5")) is None             # sanitized by older rules


def test_a_text_only_row_feeds_search_but_never_the_reader(kept):
    m = mail(6, whole=False, body="our rate card is attached")
    index("INBOX", m)
    kept.put(ME, "INBOX", m, mailhtml.SANITIZER_VERSION)
    assert app.cached_body(("INBOX", "6")) is None
    assert app.known_text(("INBOX", "6")) == "our rate card is attached"


def test_a_mail_that_left_the_folder_leaves_the_store(kept):
    app.remember_body(("INBOX", "7"), mail(7))
    app.forget_moved("INBOX", ["7"])
    assert kept.keys(ME) == set()


def test_a_complete_folder_index_prunes_what_is_gone(kept, tmp_path, monkeypatch):
    monkeypatch.setattr(app, "INDEX_DIR", tmp_path / "index")
    monkeypatch.setattr(app, "known_index", {})
    for uid in (1, 2):
        app.remember_body(("INBOX", str(uid)), mail(uid))
    app.store_index("INBOX", [{"email_id": "2"}], complete=False)
    assert len(kept.keys(ME)) == 2  # a partial index says nothing about the rest
    app.store_index("INBOX", [{"email_id": "2"}], complete=True)
    assert kept.keys(ME) == {("INBOX", "2")}


def test_a_logged_out_mailbox_takes_its_mail_along(kept):
    app.remember_body(("INBOX", "1"), mail(1))
    app.forget_account(ME)
    assert kept.count(ME) == 0


def test_body_words_are_found_on_this_computer_with_a_line_around_them(kept, monkeypatch):
    monkeypatch.setattr(app, "search_boxes", lambda: ("INBOX",))
    monkeypatch.setattr(app, "index_boxes", lambda: ("INBOX",))
    a = mail(1, body="Hi! Our invoice for November is attached, please check.")
    b = mail(2, body="Nothing to see here.")
    c = mail(3, body="")  # never read: only the server could vouch for it
    index("INBOX", a, b, c)
    kept.put(ME, "INBOX", a, 1)
    kept.put(ME, "INBOX", b, 1)
    from starlette.testclient import TestClient
    monkeypatch.setattr(app, "LOGGED_OUT", False)
    http = TestClient(app.app, base_url=f"http://127.0.0.1:{app.PORT}")
    r = http.get("/api/search?q=invoice&scope=local", headers={"X-KOL-Mail": "1"}).json()
    assert [e["email_id"] for e in r["emails"]] == ["1"]
    assert "invoice for November" in r["emails"][0]["snippet"]
    assert r["server_auto"] is False and r["stored"] == {"stored": 2, "total": 3}
    monkeypatch.setattr(app, "MAILSTORE", False)
    r = http.get("/api/search?q=invoice&scope=local", headers={"X-KOL-Mail": "1"}).json()
    assert r["server_auto"] is True and r["emails"] == []  # off: as v1.1.2, the server search follows


def test_the_backfill_reads_people_who_wrote_back_first_and_never_bounces(kept, monkeypatch):
    me = app.self_address()
    entries = [("INBOX", mail(1, sender="Kol <kol@kol.example.com>")),
               ("Sent Items", {**mail(2, sender=f"Me <{me}>"), "recipients": ["kol@kol.example.com"]}),
               ("Sent Items", {**mail(3, sender=f"Me <{me}>"), "recipients": ["cold@lead.example.com"]}),
               ("INBOX", mail(4, sender="MAILER-DAEMON@amazonses.com", subject="Undelivered Mail Returned to Sender")),
               ("INBOX", mail(5, sender="news@shop.example.com"))]
    plan = app.backfill_plan(entries, {("INBOX", "5")})
    assert plan[:2] == [("INBOX", "1"), ("Sent Items", "2")] and plan[-1] == ("Sent Items", "3")
    assert ("INBOX", "4") not in plan and ("INBOX", "5") not in plan


class Finder:
    """The search session's batch read, answered here."""

    def __init__(self, answer):
        self.answer, self.asked = answer, []

    async def get_messages(self, box, uids, max_body=30000):
        self.asked.append((box, list(uids)))
        return self.answer(uids)


def test_a_backfill_batch_reads_on_the_search_session_and_remembers_failures(kept, monkeypatch):
    monkeypatch.setattr(app, "index_boxes", lambda: ("INBOX",))
    monkeypatch.setattr(app, "BATCH_READ", True)
    index("INBOX", mail(1), mail(2))
    finder = Finder(lambda uids: ({"1": mail(1)}, ["2"], set()))
    monkeypatch.setattr(app, "finder", finder)
    monkeypatch.setattr(app, "backfill_failed", {})
    assert asyncio.run(app.backfill_step()) is True
    assert [sorted(u) for _, u in finder.asked] == [["1", "2"]] and ("INBOX", "1") in kept.keys(ME)
    assert ("INBOX", "2") in app.backfill_failed
    assert asyncio.run(app.backfill_step()) is False  # 1 stored, 2 failed today: nothing more for now


def test_a_batch_that_reads_nothing_backs_off_instead_of_marking_every_mail(kept, monkeypatch):
    monkeypatch.setattr(app, "index_boxes", lambda: ("INBOX",))
    monkeypatch.setattr(app, "BATCH_READ", True)
    index("INBOX", mail(1), mail(2))
    monkeypatch.setattr(app, "finder", Finder(lambda uids: ({}, list(uids), set())))
    monkeypatch.setattr(app, "backfill_failed", {})
    with pytest.raises(app.BackfillStalled):
        asyncio.run(app.backfill_step())
    assert app.backfill_failed == {}


def test_the_page_polling_its_list_never_counts_as_the_owner(monkeypatch):
    monkeypatch.setattr(app, "owner_active_at", 0.0)
    for poll in ("/api/messages", "/api/status", "/api/chat/list", "/api/translation", "/api/todo"):
        app.note_owner(poll)
    assert app.owner_active_at == 0.0


def test_the_owner_working_holds_the_backfill(monkeypatch):
    monkeypatch.setattr(app, "owner_active_at", 0.0)
    app.note_owner("/api/status")
    assert app.owner_active_at == 0.0
    app.note_owner("/api/thread")
    assert app.owner_active_at > 0


def test_with_the_store_off_nothing_is_written(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "MAILSTORE", False)
    monkeypatch.setattr(app, "STORE", None)
    monkeypatch.setattr(app, "bodies", app.collections.OrderedDict())
    monkeypatch.setattr(app, "learn_person", lambda m: None)
    app.remember_body(("INBOX", "1"), mail(1))
    assert app.store() is None and app.STORE is None
