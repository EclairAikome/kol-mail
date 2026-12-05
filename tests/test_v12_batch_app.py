"""v1.2 phase 3 in app.py: a conversation's bodies, the history of a draft and the background prefetch read several
mails of a folder with one login (kolmail_get_emails); what the batch could not read goes to the single reads as
before; KOL_BATCH_READ=0, an older mail server or a single mail read one by one exactly as v1.1.2 did."""

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402


def mail(uid, box="INBOX"):
    return {"email_id": str(uid), "message_id": f"<{uid}@x>", "sender": "Kol <kol@kol.example.com>",
            "recipients": ["me@example.com"], "subject": "Collab", "body": f"body {uid}", "date": "2026-12-01",
            "kolmail": {}}


class Server(app.MailBridge):
    """A MailBridge whose calls are answered here: batch = what kolmail_get_emails does with a list of UIDs."""

    def __init__(self, batch=None, missing=False):
        super().__init__("fake")
        self.calls = []
        self.batch = batch or (lambda uids: {"emails": [mail(u) for u in uids], "failed_ids": [], "too_big_ids": [],
                                             "gone_ids": []})
        self.missing = missing

    async def call(self, tool, timeout=180, raw=False, **args):
        self.calls.append((tool, tuple(args.get("email_ids") or [args.get("email_id")])))
        if tool == "kolmail_get_emails":
            if self.missing:
                raise app.MailError("Unknown tool: kolmail_get_emails")
            return self.batch(list(args["email_ids"]))
        if tool == "kolmail_get_email":
            return {"emails": [mail(args["email_id"])]}
        raise AssertionError(tool)


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(app, "HTML_MAIL", True)
    monkeypatch.setattr(app, "BATCH_READ", True)
    monkeypatch.setattr(app.MailBridge, "batch_missing", False)
    monkeypatch.setattr(app.MailBridge, "whole_missing", False)
    monkeypatch.setattr(app, "bodies", app.collections.OrderedDict())
    monkeypatch.setattr(app, "learn_person", lambda m: None)


def tools(server):
    return [t for t, _ in server.calls]


def test_a_conversation_reads_its_bodies_with_one_call_per_folder(monkeypatch):
    server = Server()
    monkeypatch.setattr(app, "finder", server)
    members = [("INBOX", {"email_id": str(u)}) for u in (1, 2, 3)] + [("Sent Items", {"email_id": "9"})]
    got = asyncio.run(app.thread_bodies(members))
    assert sorted(got) == [("INBOX", "1"), ("INBOX", "2"), ("INBOX", "3"), ("Sent Items", "9")]
    assert tools(server).count("kolmail_get_emails") == 1  # INBOX in one call
    assert tools(server).count("kolmail_get_email") == 1   # Sent Items had one mail: the single read, as before


def test_what_the_batch_could_not_read_is_read_one_by_one_and_gone_ones_are_left_out(monkeypatch):
    server = Server(batch=lambda uids: {"emails": [mail("1")], "failed_ids": ["2"], "too_big_ids": ["3"],
                                        "gone_ids": ["4"]})
    monkeypatch.setattr(app, "finder", server)
    got = asyncio.run(app.thread_bodies([("INBOX", {"email_id": str(u)}) for u in (1, 2, 3, 4)]))
    assert sorted(got) == [("INBOX", "1"), ("INBOX", "2"), ("INBOX", "3")]
    singles = [ids for t, ids in server.calls if t == "kolmail_get_email"]
    assert sorted(singles) == [("2",), ("3",)]  # never 4 (gone), never 1 (read)


def test_off_or_on_an_older_mail_server_everything_is_read_one_by_one(monkeypatch):
    for setup in ({"BATCH_READ": False}, {"BATCH_READ": True}):
        server = Server(missing=setup["BATCH_READ"])
        monkeypatch.setattr(app, "finder", server)
        monkeypatch.setattr(app, "bodies", app.collections.OrderedDict())
        for k, v in setup.items():
            monkeypatch.setattr(app, k, v)
        got = asyncio.run(app.thread_bodies([("INBOX", {"email_id": str(u)}) for u in (1, 2, 3)]))
        assert len(got) == 3
        assert tools(server).count("kolmail_get_email") == 3
    assert app.MailBridge.batch_missing is True  # asked once, then never again


def test_a_failed_batch_call_leaves_everything_to_the_single_reads(monkeypatch):
    def broken(uids):
        raise app.MailError("邮件后端 150 秒没有响应")
    server = Server(batch=broken)
    monkeypatch.setattr(app, "finder", server)
    got = asyncio.run(app.thread_bodies([("INBOX", {"email_id": str(u)}) for u in (1, 2)]))
    assert len(got) == 2 and tools(server).count("kolmail_get_email") == 2
    assert app.MailBridge.batch_missing is False  # a failure is not a missing tool


def test_the_prefetch_reads_with_one_login_too(monkeypatch):
    server = Server()
    got = asyncio.run(app.load_bodies(server, "INBOX", ["1", "2", "3"]))
    assert sorted(got) == ["1", "2", "3"] and tools(server) == ["kolmail_get_emails"]
    assert app.cached_body(("INBOX", "2"))["body"] == "body 2"


def test_cached_bodies_are_never_read_again(monkeypatch):
    server = Server()
    app.remember_body(("INBOX", "1"), mail(1))
    app.remember_body(("INBOX", "2"), mail(2))
    asyncio.run(app.load_bodies(server, "INBOX", ["1", "2", "3"]))
    assert server.calls == [("kolmail_get_email", ("3",))]


def test_a_batch_answer_for_a_uid_not_asked_is_ignored(monkeypatch):
    server = Server(batch=lambda uids: {"emails": [mail("1"), mail("77")], "failed_ids": ["2"], "gone_ids": []})
    got, rest, gone = asyncio.run(server.get_messages("INBOX", ["1", "2"]))
    assert list(got) == ["1"] and rest == ["2"] and gone == set()


def test_an_old_index_is_used_as_it_is_and_refreshed_behind(monkeypatch):
    """v1.2: past INDEX_FRESH an index still serves a click at once; it is read again in the background. A dropped
    one (sent_changed after a send) is read live, so a reply just sent always shows."""
    boxes = ("INBOX", "Sent Items")
    monkeypatch.setattr(app, "index_boxes", lambda: boxes)
    monkeypatch.setattr(app, "STALE_INDEX_OK", True)
    live, warmed = [], []

    async def fetch(missing):
        live.append(tuple(missing))
        return [[{"email_id": "9"}] for _ in missing]

    async def warm(old):
        warmed.append(tuple(old))
    monkeypatch.setattr(app, "fetch_indexes", fetch)
    monkeypatch.setattr(app, "warm_indexes", warm)
    old = app.time.time() - app.INDEX_FRESH - 60
    monkeypatch.setattr(app, "folder_index", {"INBOX": (old, [{"email_id": "1"}]), "Sent Items": (old, [{"email_id": "2"}])})

    async def go():
        got = await app.indexed_entries()
        await asyncio.sleep(0.05)
        return got
    got = asyncio.run(go())
    assert [e["email_id"] for _, e in got] == ["1", "2"] and live == [] and warmed == [boxes]
    app.folder_index.pop("Sent Items")  # what sent_changed does
    got = asyncio.run(go())
    assert live == [("Sent Items",)] and ("Sent Items", {"email_id": "9"}) in got


def test_with_batch_reading_off_an_old_index_is_read_again_first(monkeypatch):
    monkeypatch.setattr(app, "index_boxes", lambda: ("INBOX",))
    monkeypatch.setattr(app, "STALE_INDEX_OK", False)
    live = []

    async def fetch(missing):
        live.append(tuple(missing))
        return [[{"email_id": "5"}]]
    monkeypatch.setattr(app, "fetch_indexes", fetch)
    monkeypatch.setattr(app, "folder_index", {"INBOX": (app.time.time() - app.INDEX_FRESH - 60, [{"email_id": "1"}])})
    got = asyncio.run(app.indexed_entries())
    assert live == [("INBOX",)] and [e["email_id"] for _, e in got] == ["5"]
