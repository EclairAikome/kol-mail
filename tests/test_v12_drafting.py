"""v1.2 phase 2: 一键生成回复 (one call reads the person, picks the move and writes), 按我的思路起草 (the owner's notes
alone), the draft shown first with its checks after (/api/reply/check), and the reply context gathered as soon as
the reply box is used (option b). The phone keeps propose_strategies and checked_draft as they were."""

import asyncio
import sys
import time
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
import replyflow  # noqa: E402

SIG = "Me\nMarketing Manager | Example\nhttps://example.com/"
HEAD = {"X-KOL-Mail": "1", "Origin": f"http://127.0.0.1:{app.PORT}"}
CTX = {"mailbox": "INBOX", "email_id": "5", "kol": "kol@kol.example.com", "person": "kol@kol.example.com",
       "subject": "Re: Collab", "msg": {"date": "2026-12-01", "sender": "Kol <kol@kol.example.com>", "subject": "Collab",
                                       "body": "What is your rate for one video?"},
       "zh": "", "earlier": [], "ours": [], "materials": []}


@pytest.fixture
def world(monkeypatch):
    calls = []

    async def fake_run(system, user, schema, role, timeout, files=None):
        kind = app.LLM_KIND.get()
        calls.append({"kind": kind, "system": system, "user": user, "role": role, "schema": schema})
        if kind == "backtranslate":
            import json
            import re
            paras = json.loads(re.search(r":PARAGRAPHS>>\n(.*)\n<</", user, re.S).group(1))
            return {"zh": [f"这是第{i}段的中文翻译内容" for i, _ in enumerate(paras)]}
        out = {"reply_language": "English", "reply_body": "Hi, we can pay 100 USD per video.\n\n" + SIG,
               "notes_zh": "报价 100", "needs_approval_zh": "无"}
        if "strategy_zh" in schema["properties"]:
            out["strategy_zh"] = "对方直接问价，直接给出 100 美元。"
        return out
    monkeypatch.setattr(app, "run_claude", fake_run)
    monkeypatch.setattr(app, "SIGNATURE", SIG)
    monkeypatch.setattr(app, "LOGGED_OUT", False)
    gathered = []

    async def ctx(body):
        gathered.append(dict(body))
        return "tok1", dict(CTX)
    monkeypatch.setattr(app, "reply_context", ctx)
    monkeypatch.setattr(app, "draft_checks", {})
    monkeypatch.setattr(app, "read_file", lambda path, what: "## 规则\n报价按 CPM 算")
    return {"calls": calls, "gathered": gathered}


def session(steps):
    """Runs steps(client) in one event loop, so the checks a request starts keep running for the next request
    (no lifespan: none of the app's own loops start)."""
    async def go():
        transport = httpx.ASGITransport(app=app.app)
        async with httpx.AsyncClient(transport=transport, base_url=f"http://127.0.0.1:{app.PORT}") as client:
            return await steps(client)
    return asyncio.run(go())


async def post(client, path, body):
    r = await client.post(path, headers=HEAD, json=body)
    return r.json()


async def wait_check(client, check_id, timeout=5.0, states=None):
    end = time.time() + timeout
    while time.time() < end:
        r = (await client.get(f"/api/reply/check?id={check_id}", headers=HEAD)).json()
        if states is not None:
            states.append(r["state"])
        if r["state"] in ("done", "failed"):
            return r
        await asyncio.sleep(0.01)
    raise AssertionError("checks never finished")


def test_one_click_is_one_call_with_the_case_library_then_the_checks_follow(world, monkeypatch):
    monkeypatch.setattr(app, "read_file", lambda path, what: "## 规则\nx\n## 案例库\nCASE-ALPHA worked")

    async def steps(client):
        r = await post(client, "/api/reply/quick", {"mailbox": "INBOX", "email_id": "5"})
        return r, await wait_check(client, r["check"])
    r, done = session(steps)
    assert r["checks_pending"] is True and r["pairs"] is None and r["compliance"] is None
    assert r["strategy_zh"].startswith("对方直接问价") and "boundary" not in r
    assert r["ctx"] == "tok1" and r["to"] == "kol@kol.example.com"
    first = world["calls"][0]
    assert first["kind"] == "quick" and first["role"] == app.DRAFT_MODEL and "CASE-ALPHA" in first["system"]
    assert done["state"] == "done" and done["pairs"]["ok"] and done["compliance"]["checked"] is True
    assert "strategy" not in [c["kind"] for c in world["calls"]]  # no options to pick from


def test_drafting_from_the_owners_notes_alone_is_allowed_and_staged(world):
    async def steps(client):
        r = await post(client, "/api/reply/draft",
                       {"mailbox": "INBOX", "email_id": "5", "notes": "压到 100 刀一条", "stage": "draft"})
        return r, await wait_check(client, r["check"])
    r, done = session(steps)
    assert r["checks_pending"] is True and r["reply_body"].startswith("Hi")
    first = world["calls"][0]
    assert first["kind"] == "draft" and "压到 100 刀一条" in first["user"] and "CHOSEN_STRATEGY" not in first["user"]
    assert done["state"] == "done"


def test_without_notes_or_a_strategy_it_says_what_to_do(world):
    async def steps(client):
        return await client.post("/api/reply/draft", headers=HEAD,
                                 json={"mailbox": "INBOX", "email_id": "5", "stage": "draft"})
    r = session(steps)
    assert r.status_code == 400 and "一键生成回复" in r.json()["error"]


def test_a_rewrite_the_rules_ask_for_shows_as_rewriting_then_replaces_the_draft(world, monkeypatch):
    seen_states = []

    async def slow_rules(ctx, draft, **kw):
        await asyncio.sleep(0.05)
        kw["progress"]("rewriting")
        await asyncio.sleep(0.2)
        return {**draft, "reply_body": "Hi, rewritten.\n\n" + SIG, "compliance": {"checked": True, "revisions": 1}}, \
            {"rows": [], "ok": True}
    monkeypatch.setattr(app, "enforce_rules", slow_rules)

    async def steps(client):
        r = await post(client, "/api/reply/quick", {"mailbox": "INBOX", "email_id": "5"})
        return await wait_check(client, r["check"], states=seen_states)
    state = session(steps)
    assert seen_states[0] == "checking" and "rewriting" in seen_states
    assert state["reply_body"].startswith("Hi, rewritten")


def test_the_one_click_move_never_comes_back_as_the_owners_chosen_strategy(world, monkeypatch):
    """CHOSEN_STRATEGY ranks above the rules in the prompts, as the owner's: a move nobody approved is never put
    there. A rewrite keeps to it through the previous draft; the move is still shown after a rewrite."""
    got = {}

    async def rules(ctx, draft, **kw):
        got.update(kw)
        return {"reply_body": "rewritten", "warnings": [], "boundary": kw["boundary"]}, {"rows": [], "ok": True}
    monkeypatch.setattr(app, "enforce_rules", rules)

    async def steps(client):
        r = await post(client, "/api/reply/quick", {"mailbox": "INBOX", "email_id": "5"})
        return await wait_check(client, r["check"])
    done = session(steps)
    assert got["strategy"] is None and got["boundary"]
    assert done["strategy_zh"].startswith("对方直接问价") and "boundary" not in done


def test_a_check_of_another_mailbox_or_unknown_id_is_not_found(world):
    async def steps(client):
        return await client.get("/api/reply/check?id=nope", headers=HEAD)
    assert session(steps).status_code == 404


def test_a_failed_side_by_side_leaves_the_draft_with_a_failed_check(world, monkeypatch):
    async def broken(ctx, draft, **kw):
        raise app.ClaudeError("AI 超时")
    monkeypatch.setattr(app, "enforce_rules", broken)

    async def steps(client):
        r = await post(client, "/api/reply/quick", {"mailbox": "INBOX", "email_id": "5"})
        return await wait_check(client, r["check"])
    done = session(steps)
    assert done == {"state": "failed", "error": "AI 超时"}


def test_the_reply_box_in_use_gathers_the_context_before_any_button(world):
    async def steps(client):
        return await post(client, "/api/reply/prepare", {"mailbox": "INBOX", "email_id": "5"})
    r = session(steps)
    assert r == {"ctx": "tok1"} and world["gathered"] == [{"mailbox": "INBOX", "email_id": "5"}]


def test_nothing_is_read_ahead_for_junk_or_deleted_mail(world):
    async def steps(client):
        return [await client.post("/api/reply/prepare", headers=HEAD,
                                  json={"mailbox": app.folder_role(role), "email_id": "5"}) for role in ("junk", "trash")]
    assert [r.status_code for r in session(steps)] == [400, 400] and world["gathered"] == []


def test_a_draft_whose_checks_never_finished_gets_them_on_the_text_as_it_stands(world, monkeypatch):
    got = {}

    async def rules(ctx, draft, **kw):
        got.update(draft=draft, **kw)
        return draft, {"rows": [], "ok": True}
    monkeypatch.setattr(app, "enforce_rules", rules)

    async def steps(client):
        r = await post(client, "/api/reply/recheck", {"mailbox": "INBOX", "email_id": "5", "ctx": "tok1",
                                                      "text": "Hi, edited by hand.\n\n" + SIG, "notes": "便宜点"})
        return await wait_check(client, r["check"])
    done = session(steps)
    assert done["state"] == "done" and got["draft"]["reply_body"].startswith("Hi, edited by hand")
    assert got["notes"] == "便宜点" and got["strategy"] is None and got["mode"] == "draft"


def test_the_phone_and_the_old_unstaged_draft_keep_their_one_answer(world):
    """No stage: the old behaviour (checked_draft, all at once), which the phone's own path shares."""
    async def steps(client):
        return await post(client, "/api/reply/draft",
                          {"mailbox": "INBOX", "email_id": "5", "strategy": {"title_zh": "t", "approach_zh": "a"}})
    r = session(steps)
    assert "check" not in r and r["pairs"]["ok"] and r["compliance"]["checked"] is True


# sha256 (first 16) of each existing prompt as v1.1.2 (699d949) builds it from the same arguments: the phone flow
# and drafting from the owner's notes depend on them, so v1.2 changes none of them.
V112_PROMPTS = {"strategy": "96866dfdad571ca3", "draft": "f249ccd949bbc0a3", "chat": "5c3138b029388f5e",
                "compose": "9a720057611b4ef8", "draft_tg": "eaa91bc4d9e7e849"}


def test_the_existing_prompts_are_word_for_word_those_of_v112():
    import hashlib
    args = dict(owner="Me", owner_role="MM", company="Ex", boundary="b0", playbook="PB", hard_rules="HR")
    now = {"strategy": replyflow.strategy_system(**args), "draft": replyflow.draft_system(**args, signature="SIG"),
           "chat": replyflow.chat_system(**args, signature="SIG"),
           "compose": replyflow.compose_system(**args, signature="SIG"),
           "draft_tg": replyflow.draft_system(**args, signature="SIG", channel="telegram")}
    assert {k: hashlib.sha256(v.encode()).hexdigest()[:16] for k, v in now.items()} == V112_PROMPTS
    quick = replyflow.quick_system(**args, signature="SIG")
    assert quick.startswith(replyflow._common(**args))  # the same shared part, so the same rules and ranks


def test_chat_one_click_and_staged_chat_drafts_carry_the_conversation_position(world, monkeypatch):
    async def chat_ctx(key, token=""):
        return "ct", {**CTX, "channel": "telegram", "newest": "42", "key": key}
    monkeypatch.setattr(app, "chat_context", chat_ctx)

    async def steps(client):
        q = await post(client, "/api/chat/quick", {"key": "tg:1"})
        d = await post(client, "/api/chat/draft", {"key": "tg:1", "notes": "便宜点", "stage": "draft"})
        return q, d, await wait_check(client, q["check"]), await wait_check(client, d["check"])
    q, d, qd, dd = session(steps)
    assert q["newest"] == "42" and d["newest"] == "42" and q["checks_pending"] and d["checks_pending"]
    assert qd["state"] == "done" and dd["state"] == "done"


def test_the_rule_check_says_rewriting_while_it_rewrites(monkeypatch):
    """enforce_rules itself calls progress("rewriting") before a rewrite (what the page shows)."""
    import compliance
    states = []
    flagged = [compliance.Violation(rule="prepay", title_zh="不预付", action="revise", evidence=["upfront"],
                                    check="regex")] if hasattr(compliance, "Violation") else []
    if not flagged:
        pytest.skip("compliance.Violation not constructible here")
    checks = iter([flagged, []])
    monkeypatch.setattr(compliance, "check", lambda body, ctx, rules: next(checks))
    monkeypatch.setattr(compliance, "load", lambda: type("R", (), {"max_revisions": 2})())
    monkeypatch.setattr(app, "read_file", lambda path, what: "PB")

    async def pairs(text, **kw):
        return {"rows": [], "ok": True}

    async def rewrite(ctx, **kw):
        return {"reply_body": "fixed", "warnings": [], "notes_zh": ""}
    monkeypatch.setattr(app, "side_by_side", pairs)
    monkeypatch.setattr(app, "write_draft", rewrite)
    monkeypatch.setattr(compliance, "revision_brief", lambda broken: "brief")
    monkeypatch.setattr(compliance, "review_notes", lambda found: "")
    monkeypatch.setattr(compliance, "context_for", lambda ctx, **kw: {})
    draft, _ = asyncio.run(app.enforce_rules(dict(CTX), {"reply_body": "We pay upfront."}, progress=states.append))
    assert states == ["rewriting"] and draft["reply_body"] == "fixed"


def test_a_one_click_answer_without_its_strategy_line_still_drafts(monkeypatch):
    """CodeMaker has no schema flag: a reply that leaves strategy_zh out is still a draft (QUICK_SCHEMA)."""
    import llm
    text = '{"reply_language": "English", "reply_body": "Hi", "notes_zh": "x", "needs_approval_zh": "无"}'
    obj = llm.check_required(llm.parse_json_text(text), replyflow.QUICK_SCHEMA)
    assert obj["reply_body"] == "Hi"


def test_one_click_on_codemaker_uses_its_drafting_model(world, monkeypatch):
    monkeypatch.setattr(app.AI, "backend", "codemaker")

    async def steps(client):
        r = await post(client, "/api/reply/quick", {"mailbox": "INBOX", "email_id": "5"})
        return await wait_check(client, r["check"])
    assert session(steps)["state"] == "done"
    assert world["calls"][0]["role"] == app.DRAFT_MODEL and world["calls"][0]["kind"] == "quick"
    assert [c["kind"] for c in world["calls"]].count("quick") == 1 and "owner_check" not in [c["kind"] for c in world["calls"]]
