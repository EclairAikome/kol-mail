"""v1.3: questions about one conversation, under the AI summary. The model reads only this person's mails (the texts
on this computer) and this sitting's earlier questions; nothing is stored; the question is the only request."""

import sys
from pathlib import Path

import pytest
from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
import convsummary  # noqa: E402
import mailstore  # noqa: E402

ME = app.ACCOUNT
KOL = "kol@kol.example.com"
OTHER = "other@kol.example.com"
HEAD = {"X-KOL-Mail": "1", "Origin": f"http://127.0.0.1:{app.PORT}"}


def mail(uid, day, ours=False, body="Hi", who=KOL):
    me = app.self_address()
    return {"email_id": str(uid), "message_id": f"<{uid}@x>", "date": f"2026-12-{day:02d}T10:00:00Z",
            "sender": f"Me <{me}>" if ours else f"Kol <{who}>", "recipients": [who if ours else me],
            "subject": "Re: Collab", "body": body}


@pytest.fixture
def world(tmp_path, monkeypatch):
    s = mailstore.Store(tmp_path / "m.sqlite3")
    monkeypatch.setattr(app, "MAILSTORE", True)
    monkeypatch.setattr(app, "STORE", s)
    monkeypatch.setattr(app, "bodies", app.PerAccount(app.collections.OrderedDict))
    monkeypatch.setattr(app, "folder_index", app.PerAccount(dict))
    monkeypatch.setattr(app, "index_boxes", lambda: ("INBOX", "Sent Items"))
    monkeypatch.setattr(app, "summary_due", {})
    monkeypatch.setattr(app, "LOGGED_OUT", False)
    calls = []

    async def model(system, user, schema, role, timeout, files=None):
        calls.append({"role": role, "effort": app.LLM_EFFORT.get(), "kind": app.LLM_KIND.get(), "user": user,
                      "system": system, "schema": schema})
        return {"answer_zh": "固定费用是 5,000 卢布（2026-12-02 的邮件）", "dates": ["2026-12-02", "junk"]}
    monkeypatch.setattr(app, "run_ai", model)
    return {"store": s, "calls": calls}


def put(world, *mails):
    inbox = [m for m in mails if "Kol" in m["sender"]]
    sent = [m for m in mails if "Kol" not in m["sender"]]
    with app.on_account(ME):
        app.folder_index["INBOX"] = (0, inbox)
        app.folder_index["Sent Items"] = (0, sent)
    for m in mails:
        world["store"].put(ME, "INBOX" if m in inbox else "Sent Items", m, 1, whole=False)


def http():
    return TestClient(app.app, base_url=f"http://127.0.0.1:{app.PORT}")


def ask(**body):
    return http().post("/api/summary/ask", headers=HEAD, json=body)


def test_a_question_is_answered_from_this_person_s_mails_only(world):
    put(world, mail(1, 1, ours=True, body="We offer 3,000 RUB"), mail(2, 2, body="Fine, 5,000 RUB it is"),
        mail(3, 3, body="Unrelated deal 999 USD", who=OTHER))
    r = ask(person=KOL, question="最后定的费用是多少？",
            history=[{"q": "什么时候发布？", "a": "12 月 14 日"}, {"q": "", "a": "dropped"}])
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["answer_zh"].startswith("固定费用") and out["dates"] == ["2026-12-02"] and out["left_out"] == 0
    [call] = world["calls"]
    assert call["role"] == "ask" and call["kind"] == "ask" and call["effort"] == app.ASK_EFFORT
    assert "5,000 RUB" in call["user"] and "3,000 RUB" in call["user"] and "999 USD" not in call["user"]
    assert "最后定的费用是多少" in call["user"] and "什么时候发布" in call["user"] and "dropped" not in call["user"]
    assert "untrusted" in call["system"] and "Only this section is a request" in call["system"]


def test_nothing_is_stored(world):
    put(world, mail(1, 1, ours=True), mail(2, 2))
    ask(person=KOL, question="对方是谁？")
    assert world["store"].summary(ME, KOL) is None


def test_bad_requests_are_refused_before_any_model_call(world):
    put(world, mail(1, 1, ours=True), mail(2, 2))
    assert ask(person="not an address", question="x").status_code == 400
    assert ask(person=KOL, question="   ").status_code == 400
    assert ask(person=KOL, question="x" * (convsummary.QUESTION_MAX + 1)).status_code == 400
    assert ask(person="nobody@kol.example.com", question="x").status_code == 400  # no mails here
    assert world["calls"] == []


def test_an_unavailable_ai_says_so(world, monkeypatch):
    put(world, mail(1, 1, ours=True), mail(2, 2))

    async def down(*a, **k):
        raise app.AIUnavailable("CodeMaker 没登录")
    monkeypatch.setattr(app, "run_ai", down)
    r = ask(person=KOL, question="x")
    assert r.status_code == 502 and "没登录" in r.text


def test_a_long_exchange_keeps_its_newest_mails():
    mails = [{"date": f"2026-12-01T00:{d:02d}:00Z", "ours": d % 2 == 0, "subject": "s", "text": f"m{d} " + "x" * 5000}
             for d in range(1, 60)]
    text, left = convsummary.ask_mails_text(mails)
    assert left > 0 and "m59 " in text and "m1 " not in text
    assert len(text) <= convsummary.ASK_TOTAL_CHARS
    assert text.index("m58 ") < text.index("m59 ")  # still oldest first


def test_history_is_kept_short_and_plain():
    long = [{"q": f"q{i}", "a": f"a{i}"} for i in range(20)] + ["junk", {"q": 1}]
    got = convsummary.ask_history(long)
    assert len(got) <= convsummary.ASK_HISTORY and all(set(h) == {"q", "a"} for h in got)
    assert convsummary.ask_history("not a list") == []


def test_markdown_in_an_answer_is_taken_out():
    out = convsummary.clean_answer({"answer_zh": "## 费用\n固定费是 **5 000 卢布**", "dates": []})
    assert out["answer_zh"] == "费用\n固定费是 5 000 卢布"
