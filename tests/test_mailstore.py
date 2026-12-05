"""mailstore.py (v1.2): bodies kept on disk. The reader only ever gets a whole row that is still the same mail
(Message-ID) sanitized by the current rules; text-only rows feed search and summaries; search words are bound
parameters; a broken database is set aside and started afresh."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import mailstore  # noqa: E402


def mail(uid, mid=None, body="Hello there", whole=True):
    m = {"email_id": str(uid), "message_id": mid or f"<{uid}@x>", "date": "2026-12-01T10:00:00Z",
         "sender": "Kol <kol@kol.example.com>", "recipients": ["me@example.com"], "subject": "Collab",
         "body": body, "attachments": ["rates.pdf"]}
    if whole:
        m["kolmail"] = {"html": "<p>hi</p>", "sanitized": True}
    return m


def test_a_whole_mail_comes_back_only_while_it_is_the_same_mail_and_sanitizer(tmp_path):
    s = mailstore.Store(tmp_path / "m.sqlite3")
    s.put("me", "INBOX", mail(5), sanitizer=1)
    assert s.whole("me", "INBOX", "5", "<5@x>", 1)["kolmail"]["html"] == "<p>hi</p>"
    assert s.whole("me", "INBOX", "5", "<other@x>", 1) is None  # the UID now holds another mail
    assert s.whole("me", "INBOX", "5", "<5@x>", 2) is None      # sanitized by older rules
    assert s.whole("me", "INBOX", "5", None, 1) is None          # nothing to compare with
    assert s.whole("me", "Sent Items", "5", "<5@x>", 1) is None  # moved: another folder


def test_a_text_only_row_is_never_given_to_the_reader(tmp_path):
    s = mailstore.Store(tmp_path / "m.sqlite3")
    s.put("me", "INBOX", mail(6, whole=False), sanitizer=1)
    assert s.whole("me", "INBOX", "6", "<6@x>", 1) is None
    assert s.text("me", "INBOX", "6")["body"] == "Hello there"


def test_the_search_finds_the_body_case_and_width_folded_with_the_word_as_a_parameter(tmp_path):
    s = mailstore.Store(tmp_path / "m.sqlite3")
    s.put("me", "INBOX", mail(1, body="Our RATE CARD is attached"))
    s.put("me", "INBOX", mail(2, body="报价单见附件"))
    s.put("other", "INBOX", mail(3, body="rate card of another mailbox"))
    assert set(s.matching("me", "rate card")) == {("INBOX", "1")}
    assert set(s.matching("me", "ＲＡＴＥ ＣＡＲＤ")) == {("INBOX", "1")}
    assert set(s.matching("me", "报价")) == {("INBOX", "2")}
    assert s.matching("me", "x' OR 1=1 --") == {} and s.matching("me", "%") == {}
    assert set(s.matching("me", "rates.pdf")) == {("INBOX", "1"), ("INBOX", "2")}  # attachment names too


def test_pruning_drops_what_the_folder_index_no_longer_lists(tmp_path):
    s = mailstore.Store(tmp_path / "m.sqlite3")
    for uid in (1, 2, 3):
        s.put("me", "INBOX", mail(uid))
    s.put("me", "Sent Items", mail(9))
    assert s.prune("me", "INBOX", {"1", "3"}) == 1
    assert s.keys("me") == {("INBOX", "1"), ("INBOX", "3"), ("Sent Items", "9")}


def test_an_account_logged_out_takes_its_rows_and_summaries(tmp_path):
    s = mailstore.Store(tmp_path / "m.sqlite3")
    s.put("me", "INBOX", mail(1))
    s.put("two", "INBOX", mail(1))
    s.put_summary("me", "kol@kol.example.com", {"now": "x"}, ["<1@x>"], "m")
    s.forget_account("me")
    assert s.count("me") == 0 and s.summary("me", "kol@kol.example.com") is None and s.count("two") == 1


def test_only_the_newest_whole_mails_stay_whole(tmp_path):
    s = mailstore.Store(tmp_path / "m.sqlite3")
    for uid in range(1, 6):
        s.put("me", "INBOX", mail(uid), sanitizer=1)
    s.trim("me", keep=2)
    whole = [u for u in "12345" if s.whole("me", "INBOX", u, f"<{u}@x>", 1)]
    assert whole == ["4", "5"] and s.text("me", "INBOX", "1")["body"] == "Hello there"


def test_a_broken_database_is_set_aside_and_started_again(tmp_path):
    path = tmp_path / "m.sqlite3"
    path.write_bytes(b"this is not a database" * 100)
    s = mailstore.Store(path)
    s.put("me", "INBOX", mail(1))
    assert s.count("me") == 1 and (tmp_path / "m.broken.sqlite3").exists()


def test_a_text_only_read_of_the_same_mail_keeps_its_whole_form_but_another_mail_does_not(tmp_path):
    s = mailstore.Store(tmp_path / "m.sqlite3")
    s.put("me", "INBOX", mail(5), sanitizer=1)
    s.put("me", "INBOX", mail(5, whole=False), sanitizer=1)
    assert s.whole("me", "INBOX", "5", "<5@x>", 1) is not None
    s.put("me", "INBOX", mail(5, mid="<new@x>", whole=False), sanitizer=1)  # the UID now holds another mail
    assert s.whole("me", "INBOX", "5", "<new@x>", 1) is None and s.whole("me", "INBOX", "5", "<5@x>", 1) is None


def test_a_summary_round_trips(tmp_path):
    s = mailstore.Store(tmp_path / "m.sqlite3")
    s.put_summary("me", "kol@kol.example.com", {"now_zh": "在谈价"}, ["<1@x>", "<2@x>"], "claude-sonnet-5-5")
    got = s.summary("me", "kol@kol.example.com")
    assert got["data"]["now_zh"] == "在谈价" and got["covers"] == ["<1@x>", "<2@x>"] and got["state"] == "ok"


def test_newest_does_not_depend_on_the_clock_ticking(tmp_path, monkeypatch):
    """time.time() ticks every ~15 ms on Windows before Python 3.13: a batch stored in one tick ties. The order of
    storing decides, and a mail stored again counts as stored last."""
    monkeypatch.setattr(mailstore.time, "time", lambda: 1_000_000.0)
    s = mailstore.Store(tmp_path / "m.sqlite3")
    for uid in range(1, 6):
        s.put("me", "INBOX", mail(uid), sanitizer=1)
    s.put("me", "INBOX", mail(1), sanitizer=1)  # read again: now the newest
    s.trim("me", keep=2)
    assert [u for u in "12345" if s.whole("me", "INBOX", u, f"<{u}@x>", 1)] == ["1", "5"]


def test_a_store_made_before_the_order_column_is_upgraded_and_keeps_counting(tmp_path):
    import sqlite3
    path = tmp_path / "m.sqlite3"
    db = sqlite3.connect(path)
    db.executescript(mailstore.SCHEMA.replace(" seq INTEGER,", ""))
    db.close()
    s = mailstore.Store(path)
    s.put("me", "INBOX", mail(1), sanitizer=1)
    s.put("me", "INBOX", mail(2), sanitizer=1)
    s.trim("me", keep=1)
    assert s.whole("me", "INBOX", "2", "<2@x>", 1) and not s.whole("me", "INBOX", "1", "<1@x>", 1)
    assert mailstore.Store(path).seq == 2  # a reopened store goes on from where it was
