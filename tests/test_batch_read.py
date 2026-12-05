"""mailserver.batch_read (kolmail_get_emails, v1.2): several mails of one folder on ONE connection, which is dropped
at the first thing that goes wrong. Driven here against a controllable fake IMAP connection: a mail that never
answers, an answer about another UID, a connection that breaks, a call that is cancelled. In none of them may one
mail's text come back as another's, and the connection is never used again after it."""

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import mailserver  # noqa: E402
from mcp_email_server.emails import classic  # noqa: E402

MAILS = {"11": b"Subject: one\r\n\r\nbody of 11", "12": b"Subject: two\r\n\r\nbody of 12",
         "13": b"Subject: three\r\n\r\nbody of 13"}


class FakeImap:
    """Answers like aioimaplib: Response(result, lines). behaviour: {uid: "hang" | "other:<uid>" | "drop"}."""

    def __init__(self, behaviour=None, mails=None):
        self.behaviour = behaviour or {}
        self.mails = dict(MAILS if mails is None else mails)
        self.commands = []
        self.logged_out = False

    async def select(self, mailbox):
        self.commands.append(("select", mailbox))
        return SimpleNamespace(result="OK", lines=[b"OK"])

    async def uid(self, command, uids, what):
        self.commands.append((command, uids, what))
        if "RFC822.SIZE" in what:
            lines = [f"{n} FETCH (UID {u} RFC822.SIZE {len(self.mails[u]) if u != '99' else 3 * 1024 * 1024})".encode()
                     for n, u in enumerate(uids.split(","), 1) if u in self.mails or u == "99"]
            return SimpleNamespace(result="OK", lines=lines + [b"OK FETCH done"])
        uid = uids
        how = self.behaviour.get(uid, "")
        if how == "hang":
            await asyncio.sleep(3600)
        if how == "drop":
            raise ConnectionResetError("connection lost")
        if how.startswith("other:"):
            uid = how.split(":", 1)[1]  # the late answer of another command
        raw = self.mails[uid]
        return SimpleNamespace(result="OK", lines=[f"1 FETCH (UID {uid} FLAGS (\\Seen) BODY[] {{{len(raw)}}}".encode(),
                                                   bytearray(raw), b")", b"OK FETCH done"])

    async def logout(self):
        self.logged_out = True


class FakeClient:
    def __init__(self, imap):
        self.imap = imap
        self.aborted = 0
        self.email_server = SimpleNamespace(user_name="me", password=SimpleNamespace(get_secret_value=lambda: "pw"))

    async def _connect_imap(self):
        return self.imap

    async def _abort_imap_connection(self, imap):
        self.aborted += 1

    def _extract_raw_email(self, data):
        return classic.EmailClient._extract_raw_email(self, data)

    def _parse_email_data(self, raw, email_id, body_offset=0, max_body_length=0):
        return {"email_id": email_id, "body": raw.decode().split("\r\n\r\n", 1)[1]}

    def _extract_message_flags(self, data):
        return ["\\Seen"]

    async def _batch_fetch_senders(self, imap, uids):
        return {u: "kol@kol.example.com" if u != "13" else "spam@bad.example.com" for u in uids}


@pytest.fixture(autouse=True)
def no_real_login(monkeypatch):
    async def login(imap, user, password):
        imap.commands.append(("login",))

    async def send_id(imap):
        pass
    monkeypatch.setattr(classic, "_imap_login", login)
    monkeypatch.setattr(classic, "_send_imap_id", send_id)
    monkeypatch.setattr(mailserver, "BATCH_STEP_TIMEOUT", 0.2)


def read(client, uids, allowed=None, big=mailserver.BATCH_BIG_BYTES):
    return asyncio.run(mailserver.batch_read(classic, client, "INBOX", uids, allowed, 30000, big))


def bodies(got):
    return {e["email_id"]: e["body"] for e in got["emails"]}


def test_several_mails_come_with_one_login_and_a_clean_logout():
    imap = FakeImap()
    client = FakeClient(imap)
    got = read(client, ["11", "12", "13"])
    assert bodies(got) == {"11": "body of 11", "12": "body of 12", "13": "body of 13"}
    assert got["failed_ids"] == [] and imap.commands.count(("login",)) == 1
    assert imap.logged_out and client.aborted == 0
    assert all("PEEK" in c[2] for c in imap.commands if c[0] == "fetch" and "SIZE" not in c[2])  # never marks read


def test_a_mail_that_never_answers_stops_the_batch_and_drops_the_connection():
    imap = FakeImap({"12": "hang"})
    client = FakeClient(imap)
    got = read(client, ["11", "12", "13"])
    assert bodies(got) == {"11": "body of 11"}
    assert got["failed_ids"] == ["12", "13"]  # 13 is not asked for on that connection
    assert client.aborted == 1 and not imap.logged_out
    assert not any(c[1] == "13" for c in imap.commands if c[0] == "fetch")


def test_an_answer_about_another_mail_is_never_taken_for_this_one():
    imap = FakeImap({"12": "other:11"})
    client = FakeClient(imap)
    got = read(client, ["11", "12", "13"])
    assert bodies(got) == {"11": "body of 11"}  # 12 never gets 11's text
    assert got["failed_ids"] == ["12", "13"] and client.aborted == 1


def test_a_broken_connection_returns_what_was_read_and_the_rest_as_not_read():
    imap = FakeImap({"13": "drop"})
    client = FakeClient(imap)
    got = read(client, ["11", "12", "13"])
    assert bodies(got) == {"11": "body of 11", "12": "body of 12"}
    assert got["failed_ids"] == ["13"] and client.aborted == 1


def test_a_cancelled_call_drops_the_connection():
    imap = FakeImap({"12": "hang"})
    client = FakeClient(imap)

    async def go():
        task = asyncio.create_task(mailserver.batch_read(classic, client, "INBOX", ["11", "12"], None, 30000))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    mailserver.BATCH_STEP_TIMEOUT = 30  # the cancel comes first
    try:
        asyncio.run(go())
    finally:
        mailserver.BATCH_STEP_TIMEOUT = 0.2
    assert client.aborted == 1 and not imap.logged_out


def test_big_gone_and_unwanted_senders_are_said_apart_and_never_read():
    imap = FakeImap()
    client = FakeClient(imap)
    got = read(client, ["11", "99", "50", "13"], allowed=["*@kol.example.com"])
    assert bodies(got) == {"11": "body of 11"}
    assert got["too_big_ids"] == ["99"] and set(got["gone_ids"]) == {"50", "13"} and got["failed_ids"] == []
    fetched = [c[1] for c in imap.commands if c[0] == "fetch" and "SIZE" not in c[2]]
    assert fetched == ["11"]


def test_a_failed_login_raises_and_drops_the_connection(monkeypatch):
    async def refused(imap, user, password):
        raise RuntimeError("LOGIN failed")
    monkeypatch.setattr(classic, "_imap_login", refused)
    client = FakeClient(FakeImap())
    with pytest.raises(RuntimeError):
        read(client, ["11"])
    assert client.aborted == 1


def test_an_unsolicited_flags_line_of_another_message_does_not_count_as_a_mismatch():
    data = [b"7 FETCH (FLAGS (\\Seen))", b"1 FETCH (UID 12 FLAGS () BODY[] {3}", bytearray(b"abc"), b")"]
    assert mailserver.same_uid(data, "12")
    assert not mailserver.same_uid([b"1 FETCH (UID 11 BODY[] {3}", bytearray(b"abc")], "12")
    assert not mailserver.same_uid([b"OK done"], "12")  # no FETCH at all is not an answer about 12


def test_this_mcp_email_server_has_everything_the_batch_needs():
    assert mailserver.batch_supported(classic) == []


def test_a_mail_whose_own_text_looks_like_an_answer_is_not_taken_for_one():
    """aioimaplib hands the mail over as a bytearray: only the answer's own lines count as FETCH lines."""
    data = [b"1 FETCH (UID 12 FLAGS () BODY[] {20}", bytearray(b"5 FETCH (UID 99 x)\r\n"), b")"]
    assert mailserver.same_uid(data, "12")


def test_a_server_that_names_the_uid_after_the_mail_is_understood_and_bound_to_that_mail():
    after = [b"1 FETCH (FLAGS () BODY[] {3}", bytearray(b"abc"), b" UID 12)"]
    assert mailserver.same_uid(after, "12") and not mailserver.same_uid(after, "11")
    # the UID of another FETCH line never vouches for the mail of this one
    mixed = [b"3 FETCH (UID 12 FLAGS ())", b"1 FETCH (FLAGS () BODY[] {3}", bytearray(b"abc"), b" UID 99)"]
    assert not mailserver.same_uid(mixed, "12")


def test_a_batch_past_its_deadline_asks_for_nothing_more_and_logs_out_cleanly(monkeypatch):
    monkeypatch.setattr(mailserver, "BATCH_DEADLINE", -1)
    imap = FakeImap()
    client = FakeClient(imap)
    got = read(client, ["11", "12"])
    assert got["emails"] == [] and got["failed_ids"] == ["11", "12"] and imap.logged_out and client.aborted == 0


def test_a_mail_that_cannot_be_parsed_does_not_stop_the_batch(monkeypatch):
    imap = FakeImap()
    client = FakeClient(imap)
    real = client._parse_email_data

    def parse(raw, email_id, **kw):
        if email_id == "12":
            raise ValueError("bad MIME")
        return real(raw, email_id, **kw)
    client._parse_email_data = parse
    got = read(client, ["11", "12", "13"])
    assert sorted(bodies(got)) == ["11", "13"] and got["gone_ids"] == ["12"] and client.aborted == 0
