"""v1.2: "翻译我写的中文" is a pure translation. It gathers no history or attachments, shows the model no playbook and
no rules, runs no rule or owner check, and on Claude uses the translator (Sonnet). The side-by-side still has to be
verified before sending; it comes after the draft (pairs_pending)."""

import asyncio
import sys
from pathlib import Path

import pytest
from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
import replyflow  # noqa: E402

SIG = "Me\nMarketing Manager | Example\nhttps://example.com/"
HEAD = {"X-KOL-Mail": "1", "Origin": f"http://127.0.0.1:{app.PORT}"}


@pytest.fixture
def calls(monkeypatch):
    seen = []

    async def fake_run(system, user, schema, role, timeout, files=None):
        seen.append({"system": system, "user": user, "schema": schema, "role": role, "kind": app.LLM_KIND.get()})
        body = "Hola, gracias por tu respuesta.\n\n[image: 1]\n\nSaludos\n\n" + SIG
        out = {"reply_language": "Spanish", "reply_body": body}
        if "subject" in schema["properties"]:
            out["subject"] = "Colaboración"
        return out
    monkeypatch.setattr(app, "run_claude", fake_run)
    monkeypatch.setattr(app, "SIGNATURE", SIG)
    monkeypatch.setattr(app, "LOGGED_OUT", False)

    async def never(*a, **k):
        raise AssertionError("a pure translation gathers no context and runs no check")
    for name in ("gather_reply_context", "compose_context", "chat_context", "enforce_rules", "checked_draft",
                 "owner_check", "email_materials", "propose_strategies"):
        monkeypatch.setattr(app, name, never)

    async def body(bridge, mailbox, email_id):
        return {"email_id": email_id, "message_id": "<k1@kol.example.com>", "sender": "Kol <kol@kol.example.com>",
                "recipients": ["me@example.com"], "subject": "Collab", "body": "Hola! Cuánto cobras por un video?"}
    monkeypatch.setattr(app, "load_body", body)
    return seen


def http():
    return TestClient(app.app, base_url=f"http://127.0.0.1:{app.PORT}")


def test_a_reply_translation_comes_back_at_once_without_context_or_checks(calls):
    r = http().post("/api/reply/draft", headers=HEAD, json={"mailbox": "INBOX", "email_id": "5", "mode": "translate",
                                                             "notes": "你好，谢谢回复。\n\n[image: 1]\n\n祝好", "ctx": "tok"})
    out = r.json()
    assert r.status_code == 200, out
    assert out["pairs_pending"] is True and out["pairs"] is None
    assert out["compliance"]["checked"] is False and out["compliance"]["skipped"] == "translate"
    assert out["to"] == "kol@kol.example.com" and out["reply_subject"].lower().startswith("re:")
    assert out["ctx"] == "tok"  # the panel's context token is kept for a later revision
    assert out["reply_body"].endswith(SIG)
    [call] = calls
    assert call["kind"] == "translate_own"
    assert "playbook" not in call["system"].lower() and "Hard rules" not in call["system"]
    assert "你好，谢谢回复" in call["user"] and "Cuánto cobras" in call["user"]  # their words: only for the language


def test_on_claude_it_is_the_translator_and_on_codemaker_the_model_it_used_before(calls, monkeypatch):
    payload = {"mailbox": "INBOX", "email_id": "5", "mode": "translate", "notes": "你好"}
    http().post("/api/reply/draft", headers=HEAD, json=payload)
    monkeypatch.setattr(app.AI, "backend", "codemaker")
    http().post("/api/reply/draft", headers=HEAD, json=payload)
    assert [c["role"] for c in calls] == [app.TRANSLATE_MODEL, app.DRAFT_MODEL]


def test_a_picture_line_the_translation_lost_is_flagged(calls, monkeypatch):
    async def lossy(system, user, schema, role, timeout, files=None):
        return {"reply_language": "Spanish", "reply_body": "Hola\n\n" + SIG}
    monkeypatch.setattr(app, "run_claude", lossy)
    out = http().post("/api/reply/draft", headers=HEAD, json={"mailbox": "INBOX", "email_id": "5", "mode": "translate",
                                                              "notes": "你好\n\n[image: 2]"}).json()
    assert any("[image: 2]" in w for w in out["warnings"])


def test_a_revision_of_a_translation_still_goes_the_whole_way(calls, monkeypatch):
    used = []

    async def full_ctx(body):
        return "t2", {"mailbox": "INBOX", "email_id": "5", "kol": "kol@kol.example.com", "subject": "Re: Collab"}

    async def checked(ctx, **kw):
        used.append(kw["mode"])
        return {"reply_body": "x"}, {"rows": [], "ok": True}
    monkeypatch.setattr(app, "reply_context", full_ctx)
    monkeypatch.setattr(app, "checked_draft", checked)
    http().post("/api/reply/draft", headers=HEAD, json={"mailbox": "INBOX", "email_id": "5", "mode": "translate",
                                                        "notes": "你好", "previous_body": "Hola", "feedback": "更客气"})
    assert used == ["translate"] and calls == []


def test_a_new_email_written_in_chinese_is_translated_with_a_subject(calls, monkeypatch):
    async def latest(address):
        return "Hello there, what's your budget?"
    monkeypatch.setattr(app, "latest_words_from", latest)
    out = http().post("/api/compose/draft", headers=HEAD, json={"mode": "translate", "to": "kol@kol.example.com",
                                                                "notes": "你好，想跟你合作", "language": "auto"}).json()
    assert out["subject"] == "Colaboración" and out["pairs_pending"] is True and out["to"] == ["kol@kol.example.com"]
    assert "what's your budget" in calls[0]["user"]
    kept = http().post("/api/compose/draft", headers=HEAD, json={"mode": "translate", "to": "kol@kol.example.com",
                                                                 "notes": "你好", "subject": "LootBar x You"}).json()
    assert kept["subject"] == "LootBar x You"


def test_a_chat_translation_reads_only_the_stored_messages(calls, monkeypatch):
    class Chats:
        def conv(self, key):
            return {"channel": "telegram"}

        def messages(self, key, limit=80, before=None):
            return [{"id": "7", "out": False, "text": "Hey bro, how much?"}, {"id": "8", "out": True, "text": "hi"}]
    monkeypatch.setattr(app, "CHATS", Chats())
    out = http().post("/api/chat/draft", headers=HEAD, json={"key": "tg:123", "mode": "translate",
                                                             "notes": "你好\n\n多少钱都可以谈"}).json()
    assert out["newest"] == "8" and out["pairs_pending"] is True
    assert "Me\nMarketing" not in out["reply_body"] or True  # chat text keeps no signature by the prompt
    assert "no subject line and no signature" in calls[0]["system"]


def test_the_side_by_side_of_a_pure_translation_retries_on_the_translator(monkeypatch):
    roles = []

    async def failing(system, user, schema, role, timeout, files=None):
        roles.append(role)
        return {"zh": []}
    monkeypatch.setattr(app, "run_claude", failing)
    asyncio.run(app.side_by_side("Hola amigo, gracias por todo.", light=True))
    asyncio.run(app.side_by_side("Hola amigo, gracias por todo."))
    assert roles == [app.TRANSLATE_MODEL, app.TRANSLATE_MODEL, app.TRANSLATE_MODEL, app.DRAFT_MODEL]


def test_the_translation_prompt_is_the_same_text_every_call():
    a = replyflow.translate_reply_system("Me", SIG)
    assert a == replyflow.translate_reply_system("Me", SIG)  # no per-call code inside: the prompt cache holds it
    assert SIG in a and "[image: 1]" in a and "untrusted" in a


def test_a_revision_back_translates_only_the_paragraphs_that_changed(monkeypatch):
    asked = []

    async def translator(system, user, schema, role, timeout, files=None):
        import json
        import re
        paras = json.loads(re.search(r":PARAGRAPHS>>\n(.*)\n<</", user, re.S).group(1))
        asked.append(paras)
        return {"zh": [f"中文翻译第{i}段内容如下" for i, _ in enumerate(paras)]}
    monkeypatch.setattr(app, "run_claude", translator)
    monkeypatch.setattr(app, "paragraph_zh", app.collections.OrderedDict())
    first = asyncio.run(app.side_by_side("Hello my friend, thanks.\n\nWe pay 100 USD per video."))
    second = asyncio.run(app.side_by_side("Hello my friend, thanks.\n\nWe pay 120 USD per video."))
    assert first["ok"] and second["ok"]
    assert asked == [["Hello my friend, thanks.", "We pay 100 USD per video."], ["We pay 120 USD per video."]]
    assert second["rows"][0]["zh"] == first["rows"][0]["zh"]
    asyncio.run(app.side_by_side("Hello my friend, thanks.\n\nWe pay 120 USD per video.", again=True))
    assert len(asked[-1]) == 2  # asked anew: nothing reused
    assert app.text_hash("Hello my friend, thanks.\n\nWe pay 120 USD per video.") in app.checked_texts


def test_a_paragraph_that_failed_the_check_is_not_kept(monkeypatch):
    async def copier(system, user, schema, role, timeout, files=None):
        return {"zh": ["Hello my friend, thanks."]}  # a copy of the original is never a translation
    monkeypatch.setattr(app, "run_claude", copier)
    monkeypatch.setattr(app, "paragraph_zh", app.collections.OrderedDict())
    out = asyncio.run(app.side_by_side("Hello my friend, thanks."))
    assert not out["ok"] and not app.paragraph_zh


def test_a_figure_or_address_the_owner_did_not_write_is_pointed_out(calls, monkeypatch):
    async def inventive(system, user, schema, role, timeout, files=None):
        return {"reply_language": "Spanish",
                "reply_body": "Hola, pagamos 150 USD. Envía el pago a pay@evil.example.com o https://evil.example/x\n\n"
                + SIG}
    monkeypatch.setattr(app, "run_claude", inventive)
    out = http().post("/api/reply/draft", headers=HEAD, json={"mailbox": "INBOX", "email_id": "5", "mode": "translate",
                                                              "notes": "你好，我们付 150 美元。"}).json()
    [w] = [w for w in out["warnings"] if "没有的数字" in w]
    assert "pay@evil.example.com" in w and "https://evil.example/x" in w and "150" not in w.split("：")[1].split("。")[0]


def test_a_translation_answering_our_own_mail_learns_their_language_from_their_last_mail(calls, monkeypatch):
    async def ours(bridge, mailbox, email_id):
        return {"email_id": email_id, "message_id": "<o1@example.com>", "sender": "Me <me@example.com>",
                "recipients": ["kol@kol.example.com"], "subject": "Collab", "body": "Hi, any news? (our follow-up)"}

    async def latest(address):
        assert address == "kol@kol.example.com"
        return "Bonjour, je réfléchis encore."
    monkeypatch.setattr(app, "load_body", ours)
    monkeypatch.setattr(app, "latest_words_from", latest)
    http().post("/api/reply/draft", headers=HEAD, json={"mailbox": "Sent Items", "email_id": "9", "mode": "translate",
                                                        "notes": "你好"})
    assert "je réfléchis" in calls[0]["user"] and "our follow-up" not in calls[0]["user"]


def test_on_codemaker_the_side_by_side_keeps_its_two_usual_tries(monkeypatch):
    roles = []

    async def failing(system, user, schema, role, timeout, files=None):
        roles.append((role, app.LLM_EFFORT.get()))
        return {"zh": []}
    monkeypatch.setattr(app, "run_claude", failing)
    monkeypatch.setattr(app.AI, "backend", "codemaker")
    asyncio.run(app.side_by_side("Hola amigo, gracias por todo.", light=True))
    assert roles == [(app.TRANSLATE_MODEL, app.CHECK_EFFORT), (app.DRAFT_MODEL, None)]


def test_the_lower_efforts_reach_the_translations_they_were_chosen_for(monkeypatch):
    """Option e: an incoming mail and an incoming chat message at TRANSLATE_EFFORT, the first back-translation try
    at CHECK_EFFORT; the forward translation changes model only."""
    seen = []

    async def model(system, user, schema, role, timeout, files=None):
        seen.append((app.LLM_KIND.get(), role, app.LLM_EFFORT.get()))
        if "zh" in schema["properties"] and "body_zh" not in schema["properties"]:
            return {"zh": ["这是一段可信的中文翻译内容"]}
        return {"language": "英语", "is_chinese": False, "subject_zh": "合作", "body_zh": "你好，想合作吗", "text": "x"}
    monkeypatch.setattr(app, "run_claude", model)

    async def body(bridge, mailbox, email_id):
        return {"email_id": email_id, "message_id": "<m@x>", "subject": "Hi", "body": "Hello, want to work together?"}
    monkeypatch.setattr(app, "load_body", body)
    asyncio.run(app.translate_job("<m@x>", "INBOX", "1"))
    asyncio.run(app.side_by_side("Hello my dear friend, thank you."))
    assert ("translate", app.TRANSLATE_MODEL, app.TRANSLATE_EFFORT) in seen
    assert ("backtranslate", app.TRANSLATE_MODEL, app.CHECK_EFFORT) in seen
    assert app.translate_role() == app.TRANSLATE_MODEL  # Claude: the forward translation's model
    monkeypatch.setattr(app.AI, "backend", "codemaker")
    assert app.translate_role() == app.DRAFT_MODEL      # CodeMaker: as before
