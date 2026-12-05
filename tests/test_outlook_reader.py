"""The Outlook-like reader (2026-11-29): a mail read whole (reader_view), files by index so files of the same name are
all there, the basic attachment check for what the owner opens, one read for all of a mail's files, 标为已读/未读 for
the list's multi-select, and 转发."""

import asyncio
import json
import sys
import types
from pathlib import Path

import pytest
from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 24


def whole(parts=None, html='<p>Hi</p><img src="cid:ii_1"><img src="cid:sig@x">', **extra) -> dict:
    """A mail as get_message returns it through the patched server."""
    parts = parts if parts is not None else [
        {"index": 0, "name": "image.png", "type": "image/png", "size": 30, "cid": "ii_1", "disposition": "inline"},
        {"index": 1, "name": "image.png", "type": "image/png", "size": 31, "cid": "ii_2", "disposition": "inline"},
        {"index": 2, "name": "signature-name.png", "type": "image/png", "size": 9, "cid": "sig@x", "disposition": "inline"},
        {"index": 3, "name": "report.pdf", "type": "application/pdf", "size": 40, "cid": "", "disposition": "attachment"},
        {"index": 4, "name": "tool.exe", "type": "application/octet-stream", "size": 5, "cid": "", "disposition": "attachment"},
    ]
    msg = {"email_id": "7", "message_id": "<m@x>", "subject": "Re: Skyforge", "sender": "Gus <g@example.org>",
           "recipients": ["jordan@x.com", "amy@example.org"], "date": "2026-11-29T11:39:00+01:00",
           "body": "Hi\n[image: image.png]", "attachments": [p["name"] for p in parts],
           "kolmail": {"to": ["Jordan <jordan@x.com>"], "cc": ["Amy <amy@example.org>"], "bcc": [],
                       "reply_to": [], "html": html, "parts": parts,
                       "details": {"from": "Gus <g@example.org>", "date": "Sun, 29 Nov 2026 11:39:00 +0100",
                                   "mailed_by": "example.org", "signed_by": ["example.org"], "tls": True, "auth": {}}}}
    msg.update(extra)
    return msg


def request(method: str, body: dict | None = None, query: str = ""):
    payload = json.dumps(body or {}).encode()

    async def receive():
        return {"type": "http.request", "body": payload, "more_body": False}
    return Request({"type": "http", "method": method, "path": "/", "headers": [],
                    "query_string": query.encode()}, receive)


def answer(resp) -> tuple[int, dict]:
    return resp.status_code, json.loads(resp.body)


@pytest.fixture
def mailbox(monkeypatch, tmp_path):
    for name in ("lists", "bodies", "marked_read", "unread", "unread_tried", "inflight", "folder_index", "box_gen"):
        monkeypatch.setattr(app, name, app.PerAccount(getattr(app, name)._factory))
    monkeypatch.setattr(app, "ATTACH_DIR", tmp_path / "attachments")
    monkeypatch.setattr(app, "spawn", lambda coro, what: coro.close())
    monkeypatch.setattr(app, "DEV", False)
    monkeypatch.setattr(app, "save_parts_missing", False)
    monkeypatch.setattr(app.attachdir, "safe_download_dir", lambda cache: Path(cache))
    monkeypatch.setattr(app.attachdir, "download_target", lambda cache: Path(cache) / "dl-target")
    calls, files = [], {}

    async def call(tool, **args):
        calls.append((tool, args))
        if tool == "kolmail_save_parts":
            saved = {}
            for i in args["indexes"]:
                if i in files:
                    (Path(args["folder"]) / f"{args['prefix']}-{i}.part").write_bytes(files[i])
                    saved[str(i)] = len(files[i])
            return {"saved": saved, "skipped": []}
        if tool == "download_attachment":
            name = args["attachment_name"]
            index = int(name.split(":")[1]) if name.startswith("kolmail-part:") else 0
            Path(args["save_path"]).parent.mkdir(parents=True, exist_ok=True)
            Path(args["save_path"]).write_bytes(files[index])
            return {"saved_path": args["save_path"]}
        if tool == "set_email_flags":
            return {"result": "Successfully updated flags"}
        if tool == "mark_emails_as_read":
            return {"result": "Successfully marked"}
        return {}
    for bridge in (app.mail, app.bg.primary, app.bg.others):
        monkeypatch.setattr(bridge, "call", call)
    msg = whole()
    app.bodies[("INBOX", "7")] = msg
    return types.SimpleNamespace(calls=calls, files=files, msg=msg)


# ---------------------------------------------------------------- reader_view

def test_reader_view_splits_pictures_shown_from_files():
    view = app.reader_view(whole())
    assert [p["index"] for p in view["inline"]] == [0, 2]  # what the HTML shows by cid (ii_2 is not in it)
    assert [p["index"] for p in view["files"]] == [1, 3, 4]  # the other image.png is a file of its own
    assert view["cc"] == ["Amy <amy@example.org>"] and view["whole"] is True
    assert 'data-cid="ii_1"' in view["html"] and "<script" not in view["html"]
    assert view["details"]["tls"] is True


def test_our_signature_quoted_back_is_never_a_file():
    view = app.reader_view(whole(html=""))  # a plain-text reply that still carries our signature's pictures
    names = [p["name"] for p in view["files"]]
    assert "signature-name.png" not in names and names.count("image.png") == 2


def test_reader_view_without_the_patched_server_is_empty():
    assert app.reader_view({"body": "x", "attachments": ["a.pdf"]}) == {}


def test_thread_entry_carries_the_reader_view(monkeypatch):
    monkeypatch.setattr(app, "self_address", lambda: "jordan@x.com")
    monkeypatch.setattr(app, "is_unread", lambda box, uid: False)
    monkeypatch.setattr(app, "is_flagged", lambda box, uid: False)
    monkeypatch.setattr(app, "is_skippable", lambda m: True)
    monkeypatch.setattr(app, "learn_person", lambda m: None)
    monkeypatch.setattr(app, "person_of", lambda m: "")
    monkeypatch.setattr(app, "person_how", lambda m: "")
    entry = app.thread_entry("INBOX", whole())
    assert entry["whole"] and len(entry["files"]) == 3 and "kolmail" not in entry


# ---------------------------------------------------------------- files by index, basic check

def test_same_named_files_are_two_files(mailbox):
    mailbox.files.update({0: PNG + b"a", 1: PNG + b"b", 3: b"%PDF-1.4"})
    p0, refused0, _ = asyncio.run(app.checked_attachment("INBOX", "7", "image.png", 0, deep=False))
    p1, refused1, _ = asyncio.run(app.checked_attachment("INBOX", "7", "image.png", 1, deep=False))
    assert not refused0 and not refused1 and p0 != p1
    assert p0.read_bytes() == PNG + b"a" and p1.read_bytes() == PNG + b"b"
    # one read of the mail filled every slot: the second file needed no download of its own
    tools = [t for t, _ in mailbox.calls]
    assert tools.count("kolmail_save_parts") == 1 and "download_attachment" not in tools


def test_a_part_must_carry_its_own_name(mailbox):
    with pytest.raises(LookupError):
        asyncio.run(app.checked_attachment("INBOX", "7", "report.pdf", 0, deep=False))
    with pytest.raises(LookupError):
        asyncio.run(app.checked_attachment("INBOX", "7", "image.png", 9, deep=False))


def test_basic_check_refuses_programs_only(mailbox):
    mailbox.files.update({0: PNG, 1: PNG, 3: b"MZ\x90\x00 really a program", 4: b"MZ"})
    _, refused, _ = asyncio.run(app.checked_attachment("INBOX", "7", "tool.exe", 4, deep=False))
    assert refused and ".exe" in refused
    path, refused, _ = asyncio.run(app.checked_attachment("INBOX", "7", "report.pdf", 3, deep=False))
    assert path is None and "程序" in refused  # a program renamed to .pdf
    assert app.basic_refusal("pack.rar") is None and app.basic_refusal("deck.pptx") is None
    assert app.basic_refusal("invoice.xlsm") and app.basic_refusal("x.lnk") and app.basic_refusal("disk.iso")


def test_save_parts_falls_back_to_one_file_at_a_time(mailbox):
    async def call(tool, **args):
        mailbox.calls.append((tool, args))
        if tool == "kolmail_save_parts":
            raise app.MailError("Unknown tool: kolmail_save_parts")
        Path(args["save_path"]).parent.mkdir(parents=True, exist_ok=True)
        Path(args["save_path"]).write_bytes(PNG)
        return {"saved_path": args["save_path"]}
    app.mail.call = call
    path, refused, _ = asyncio.run(app.checked_attachment("INBOX", "7", "image.png", 1, deep=False))
    assert path and not refused and app.save_parts_missing
    assert ("download_attachment", ) == tuple(t for t, a in mailbox.calls[-1:])
    assert mailbox.calls[-1][1]["attachment_name"] == "kolmail-part:1:image.png"


def test_attachment_api_takes_the_part(mailbox):
    mailbox.files.update({0: PNG + b"a", 1: PNG + b"b", 3: b"%PDF"})
    resp = asyncio.run(app.api_attachment(request("GET", query="mailbox=INBOX&id=7&name=image.png&part=1")))
    assert resp.status_code == 200 and Path(resp.path).read_bytes() == PNG + b"b"
    code, _ = answer(asyncio.run(app.api_attachment(request("GET", query="mailbox=INBOX&id=7&name=image.png&part=x"))))
    assert code == 400


# ---------------------------------------------------------------- 标为已读 / 未读

def test_mark_unread_then_read(mailbox, monkeypatch):
    monkeypatch.setattr(app, "known_meta", lambda box, uid: {"email_id": uid, "sender": "a@x.com", "subject": "s"})
    code, data = answer(asyncio.run(app.api_read(request("POST", {"mailbox": "INBOX", "email_ids": ["7", "8"],
                                                                  "unread": True}))))
    assert code == 200 and app.is_unread("INBOX", "7") and app.is_unread("INBOX", "8")
    assert mailbox.calls[-1] == ("set_email_flags", {"mailbox": "INBOX", "email_ids": ["7", "8"], "flags": ["\\Seen"],
                                                     "operation": "remove"})
    assert app.unread["INBOX"][2] == 2
    code, _ = answer(asyncio.run(app.api_read(request("POST", {"mailbox": "INBOX", "email_ids": ["7"]}))))
    assert code == 200 and not app.is_unread("INBOX", "7") and app.is_unread("INBOX", "8")
    code, _ = answer(asyncio.run(app.api_read(request("POST", {"mailbox": "INBOX", "email_ids": ["x"]}))))
    assert code == 400


# ---------------------------------------------------------------- 转发

def test_forward_subject_and_quote():
    assert app.forward_subject("Re: Skyforge") == "Fwd: Re: Skyforge"
    assert app.forward_subject("FW: x") == "FW: x" and app.forward_subject("转发：x") == "转发：x"
    quote = app.forward_quote(whole())
    assert quote.startswith("---------- Forwarded message ---------\nFrom: Gus <g@example.org>")
    assert "Cc: Amy <amy@example.org>" in quote and quote.endswith("Hi\n[image: image.png]")


def test_forward_args_put_the_quote_under_the_note(monkeypatch):
    monkeypatch.setattr(app, "mail_args", lambda text, files=None, pictures=None: {
        "body": app.mailserver.text_mark(text) + "<div>note</div>", "html": True, "attachments": list(files or [])})
    out = app.forward_args("note\n\nJordan", "---------- Forwarded message ---------\nFrom: a <b@c>", ["/x/a.pdf"])
    markup, text = app.mailserver.split_body(out["body"])
    assert text.startswith("note\n\nJordan\n\n---------- Forwarded") and "&lt;b@c&gt;" in markup
    assert out["attachments"] == ["/x/a.pdf"]
    monkeypatch.setattr(app, "mail_args", lambda text, files=None, pictures=None: {"body": text})
    assert app.forward_args("n", "Q", [])["body"] == "n\n\nQ"


def test_forward_send_takes_the_ticked_files_under_their_names(mailbox, monkeypatch):
    mailbox.files.update({0: PNG + b"a", 1: PNG + b"b", 3: b"%PDF"})
    monkeypatch.setattr(app, "self_address", lambda: "jordan@x.com")
    monkeypatch.setattr(app, "SIGNATURE", "Jordan")
    monkeypatch.setattr(app, "sent_changed", lambda: None)
    monkeypatch.setattr(app, "mail_args", lambda text, files=None, pictures=None: {"body": text, "attachments": list(files or [])})
    sent = {}

    async def get_message(box, uid, mark_read=False, max_body=30000):
        return mailbox.msg

    async def send(**kwargs):
        sent.update(kwargs)
        sent["files"] = [(Path(p).name, Path(p).read_bytes()) for p in kwargs.get("attachments", [])]
        return "Email sent successfully to a@x.com"
    monkeypatch.setattr(app.mail, "get_message", get_message)
    monkeypatch.setattr(app.mail, "send", send)
    code, data = answer(asyncio.run(app.api_forward_send(request("POST", {
        "mailbox": "INBOX", "email_id": "7", "to": "a@x.com", "cc": "", "bcc": "c@y.com", "note": "see below",
        "parts": [0, 1, 3]}))))
    assert code == 200 and data["files"] == 3 and data["subject"] == "Fwd: Re: Skyforge"
    assert sent["files"] == [("image.png", PNG + b"a"), ("image.png", PNG + b"b"), ("report.pdf", b"%PDF")]
    assert sent["body"].startswith("see below\n\nJordan\n\n---------- Forwarded message") and sent["bcc"] == ["c@y.com"]
    assert not list((app.attach_root() / "forward").iterdir())  # the copies made for sending are gone


def test_forward_refusals(mailbox, monkeypatch):
    monkeypatch.setattr(app, "self_address", lambda: "jordan@x.com")
    go = lambda body: answer(asyncio.run(app.api_forward_send(request("POST", {"mailbox": "INBOX", "email_id": "7", **body}))))  # noqa: E731
    assert go({"to": ""})[0] == 400
    assert go({"to": "not an address"})[0] == 400
    assert go({"to": "jordan@x.com"})[0] == 400
    monkeypatch.setattr(app, "DEV", True)
    assert "开发模式" in go({"to": "a@x.com"})[1]["error"]


def test_prefetch_reads_whole_and_an_older_cached_body_is_read_again(mailbox, monkeypatch):
    """The background prefetch fills the body cache the reader serves from: it must read mails whole too, and a body
    cached without "kolmail" (before an update, or a fallback read) is read again while the patched server runs."""
    monkeypatch.setattr(app, "HTML_MAIL", True)
    monkeypatch.setattr(app.MailBridge, "whole_missing", False)
    monkeypatch.setattr(app, "BATCH_READ", False)  # the single reads (v1.2 batches them: tests/test_v12_batch_app.py)
    monkeypatch.setattr(app, "learn_person", lambda m: None)
    calls = []

    async def call(tool, **args):
        calls.append(tool)
        assert tool == "kolmail_get_email"
        return {"emails": [whole(email_id=args["email_id"], html='<p onclick="x()">hi</p>')]}
    monkeypatch.setattr(app.mail, "call", call)
    app.bodies[("INBOX", "8")] = {"email_id": "8", "body": "old", "attachments": []}
    out = asyncio.run(app.load_bodies(app.mail, "INBOX", ["8", "9"]))
    assert calls == ["kolmail_get_email", "kolmail_get_email"]
    assert all("kolmail" in m for m in out.values())
    assert app.bodies[("INBOX", "9")]["kolmail"]["sanitized"] and "onclick" not in app.bodies[("INBOX", "9")]["kolmail"]["html"]
    asyncio.run(app.load_body(app.mail, "INBOX", "9"))  # now cached whole: no further read
    assert len(calls) == 2
