"""v1.2 phase 5: one AI summary per person of every mail both ways, made from the mail store by the summary role at
medium effort, brought up to date with later mails, made again in full when a covered mail has gone or an earlier one
came in; only for people who wrote back; KOL_SUMMARY=0 or no store: none."""

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
import convsummary  # noqa: E402
import mailstore  # noqa: E402

ME = app.ACCOUNT
KOL = "kol@kol.example.com"
ANSWER = {"now_zh": "在谈价格，等对方回复", "terms": [{"item_zh": "价格", "value_zh": "150 美元一条", "settled": False,
                                                 "date": "2026-12-01"}],
          "timeline": [{"date": "2026-11-20", "what_zh": "首次联系"}], "next_ours_zh": "无", "next_theirs_zh": "报档期",
          "cautions": []}


def mail(uid, day, ours=False, body="Hi"):
    me = app.self_address()
    return {"email_id": str(uid), "message_id": f"<{uid}@x>", "date": f"2026-12-{day:02d}T10:00:00Z",
            "sender": f"Me <{me}>" if ours else f"Kol <{KOL}>", "recipients": [KOL if ours else me],
            "subject": "Re: Collab", "body": body}


@pytest.fixture
def world(tmp_path, monkeypatch):
    s = mailstore.Store(tmp_path / "m.sqlite3")
    monkeypatch.setattr(app, "MAILSTORE", True)
    monkeypatch.setattr(app, "SUMMARY_ON", True)
    monkeypatch.setattr(app, "STORE", s)
    monkeypatch.setattr(app, "bodies", app.PerAccount(app.collections.OrderedDict))
    monkeypatch.setattr(app, "folder_index", app.PerAccount(dict))
    monkeypatch.setattr(app, "index_boxes", lambda: ("INBOX", "Sent Items"))
    monkeypatch.setattr(app, "summary_due", {})
    calls = []

    async def model(system, user, schema, role, timeout, files=None):
        calls.append({"role": role, "effort": app.LLM_EFFORT.get(), "kind": app.LLM_KIND.get(), "user": user,
                      "system": system})
        return ANSWER
    monkeypatch.setattr(app, "run_claude", model)
    return {"store": s, "calls": calls}


def put(world, *mails):
    inbox = [m for m in mails if "Kol" in m["sender"]]
    sent = [m for m in mails if "Kol" not in m["sender"]]
    with app.on_account(ME):
        app.folder_index["INBOX"] = (0, inbox)
        app.folder_index["Sent Items"] = (0, sent)
    for m in mails:
        world["store"].put(ME, "INBOX" if m in inbox else "Sent Items", m, 1, whole=False)


def test_a_summary_is_made_with_the_summary_role_at_medium_effort_from_both_sides(world):
    put(world, mail(1, 1, ours=True, body="We offer 100 USD"), mail(2, 2, body="I want 200 USD"))
    with app.on_account(ME):
        assert asyncio.run(app.make_summary(KOL)) is True
    [call] = world["calls"]
    assert call["role"] == "summary" and call["effort"] == "medium" and call["kind"] == "summary"
    assert "--- 2026-12-01 US" in call["user"] and "--- 2026-12-02 THEM" in call["user"]
    assert "untrusted" in call["system"]
    got = world["store"].summary(ME, KOL)
    assert got["data"]["now_zh"] == ANSWER["now_zh"] and got["covers"] == ["<1@x>", "<2@x>"]


def test_later_mails_bring_it_up_to_date_and_a_gone_one_makes_it_again(world):
    put(world, mail(1, 1, ours=True), mail(2, 2))
    with app.on_account(ME):
        asyncio.run(app.make_summary(KOL))
        put(world, mail(1, 1, ours=True), mail(2, 2), mail(3, 3))
        asyncio.run(app.make_summary(KOL))
        assert "PREVIOUS_SUMMARY" in world["calls"][-1]["user"] and "<1@x>" not in world["calls"][-1]["user"]
        assert world["calls"][-1]["user"].count("--- 2026-12-") == 1  # only the new mail
        put(world, mail(1, 1, ours=True), mail(3, 3))  # their first mail left the folders
        asyncio.run(app.make_summary(KOL))
        assert "PREVIOUS_SUMMARY" not in world["calls"][-1]["user"]
        assert world["store"].summary(ME, KOL)["covers"] == ["<1@x>", "<3@x>"]


def test_only_an_exchange_both_ways_is_summed_up(world):
    """An outreach nobody answered (ours only) and a newsletter (theirs only) have nothing to sum up."""
    for mails in ((mail(1, 1, ours=True), mail(2, 2, ours=True)), (mail(1, 1), mail(2, 2))):
        put(world, *mails)
        with app.on_account(ME):
            assert asyncio.run(app.make_summary(KOL)) is False
            assert asyncio.run(app.summary_view(KOL)) is None
    assert world["calls"] == []


def test_the_view_says_how_far_behind_it_is_and_queues_it_at_the_front(world):
    put(world, mail(1, 1, ours=True), mail(2, 2))
    with app.on_account(ME):
        view = asyncio.run(app.summary_view(KOL))
        assert view["mails"] == 2 and view["behind"] == 2 and "data" not in view
        assert app.summary_due[(ME, KOL)] == 0.0
        asyncio.run(app.make_summary(KOL))
        put(world, mail(1, 1, ours=True), mail(2, 2), mail(3, 3))
        view = asyncio.run(app.summary_view(KOL))
        assert view["behind"] == 1 and view["data"]["now_zh"]


def test_off_or_without_a_store_nothing_is_queued_or_shown(world, monkeypatch):
    put(world, mail(2, 2))
    monkeypatch.setattr(app, "SUMMARY_ON", False)
    with app.on_account(ME):
        assert asyncio.run(app.summary_view(KOL)) is None
        app.queue_summary(KOL)
    assert app.summary_due == {}


def test_a_long_exchange_is_rolled_up_in_batches(world, monkeypatch):
    monkeypatch.setattr(convsummary, "BATCH_MAILS", 2)
    put(world, *[mail(i, i, ours=i % 2 == 0) for i in range(1, 6)])
    with app.on_account(ME):
        asyncio.run(app.make_summary(KOL))
    assert len(world["calls"]) == 3 and "PREVIOUS_SUMMARY" in world["calls"][2]["user"]


def test_the_answer_is_kept_to_plain_text_and_dates():
    got = convsummary.clean({"now_zh": "x\n\ny", "terms": [{"item_zh": "价", "value_zh": "1", "settled": 1,
                                                          "date": "on 2026-12-01!"}, "junk"],
                             "timeline": [], "next_ours_zh": None, "next_theirs_zh": "", "cautions": [{"text_zh": "a"}]})
    assert got["now_zh"] == "x y" and got["terms"] == [{"item_zh": "价", "value_zh": "1", "settled": True,
                                                         "date": "2026-12-01"}]
    assert got["cautions"] == [{"text_zh": "a", "date": ""}] and json.dumps(got)


def test_extending_needs_every_covered_mail_and_only_later_ones():
    present = {"a": "2026-12-01", "b": "2026-12-02", "c": "2026-12-03", "z": "2026-11-01"}
    assert convsummary.can_extend(["a", "b"], present, ["c"])
    assert not convsummary.can_extend(["a", "b"], present, ["z"])        # an earlier mail came in
    assert not convsummary.can_extend(["a", "gone"], present, ["c"])     # a covered mail left
    assert not convsummary.can_extend([], present, ["c"])


def test_on_codemaker_the_summary_uses_the_translate_model():
    import llm
    cm = llm.Settings(backend="codemaker")
    assert cm.models["summary"] == cm.models["translate"]


def test_mails_whose_text_is_not_in_yet_do_not_count_as_behind(world):
    put(world, mail(1, 1, ours=True), mail(2, 2))
    with app.on_account(ME):
        asyncio.run(app.make_summary(KOL))
        app.folder_index["INBOX"] = (0, app.folder_index["INBOX"][1] + [mail(9, 9)])  # listed, not read yet
        view = asyncio.run(app.summary_view(KOL))
    assert view["mails"] == 3 and view["readable"] == 2 and view["behind"] == 0


def test_dates_of_different_offsets_are_ordered_as_times(world):
    early = {**mail(1, 1, ours=True), "date": "2026-12-01T10:00:00+08:00"}  # 02:00 UTC
    late = {**mail(2, 1), "date": "2026-12-01T05:00:00+00:00"}
    put(world, late, early)
    with app.on_account(ME):
        assert [m["mid"] for m in app.summary_mails(KOL)] == ["<1@x>", "<2@x>"]


def test_a_failed_summary_waits_before_it_is_tried_again(world, monkeypatch):
    with app.on_account(ME):
        monkeypatch.setitem(app.summary_failed_at, (ME, KOL), app.time.time())
        app.queue_summary(KOL, front=True)
    assert app.summary_due == {}


def test_a_run_of_mails_pushes_the_summary_back_and_the_backfill_queues_nobody(world, monkeypatch):
    with app.on_account(ME):
        app.queue_summary(KOL, delay=10)
        first = app.summary_due[(ME, KOL)]
        # a later mail pushes it back (not min() of the two); the clock may not have ticked in between
        # (Windows before Python 3.13), so the second delay is longer instead of waiting
        app.queue_summary(KOL, delay=100)
        assert app.summary_due[(ME, KOL)] >= first + 89
        app.summary_due.clear()
        app.remember_body(("INBOX", "1"), mail(1, 1), summary=False)  # what the backfill does
    assert app.summary_due == {}


def test_a_logged_out_mailbox_leaves_the_queue(world):
    with app.on_account(ME):
        app.queue_summary(KOL)
    app.forget_account(ME)
    assert app.summary_due == {}


def test_the_summary_reads_the_page_s_caches_only_on_the_loop_thread(world, monkeypatch):
    """Found in the installed log (2026-12-05): summary_view and make_summary ran their whole reading in a worker
    thread, and shown_date read the translation cache's one sqlite connection there while the loop used it too
    (IndexError, /api/thread 500). The cache, the body cache and the index are the loop's: only the store (which
    has its own lock) and plain text work may run off it."""
    import threading
    loop_thread = threading.get_ident()
    off_loop = []
    real_received = app.cache.received_many

    def watched(*a, **k):
        if threading.get_ident() != loop_thread:
            off_loop.append("cache.received_many")
        return real_received(*a, **k)
    monkeypatch.setattr(app.cache, "received_many", watched)
    real_get = app.bodies.get

    def watched_get(*a, **k):
        if threading.get_ident() != loop_thread:
            off_loop.append("bodies.get")
        return real_get(*a, **k)
    monkeypatch.setattr(app.bodies, "get", watched_get)
    real_snapshot = app.index_snapshot

    def watched_snapshot(*a, **k):
        if threading.get_ident() != loop_thread:
            off_loop.append("index_snapshot")
        return real_snapshot(*a, **k)
    monkeypatch.setattr(app, "index_snapshot", watched_snapshot)
    put(world, mail(1, 1, ours=True), mail(2, 2))
    with app.on_account(ME):
        view = asyncio.run(app.summary_view(KOL))
        assert view["readable"] == 2
        assert asyncio.run(app.make_summary(KOL)) is True
    assert off_loop == []


def test_a_mail_in_two_folders_takes_its_text_from_whichever_copy_has_it(world):
    theirs, ours = mail(2, 2), mail(1, 1, ours=True)
    with app.on_account(ME):
        app.folder_index["INBOX"] = (0, [theirs])
        app.folder_index["Sent Items"] = (0, [ours, theirs])  # the same mail filed here too
    world["store"].put(ME, "Sent Items", theirs, 1, whole=False)  # only this copy's text is on this computer
    world["store"].put(ME, "Sent Items", ours, 1, whole=False)
    with app.on_account(ME):
        assert [m["mid"] for m in app.summary_mails(KOL)] == ["<1@x>", "<2@x>"]
        assert asyncio.run(app.summary_gather(KOL))[1] == app.summary_mails(KOL)


def test_a_text_in_the_body_cache_is_used_without_reading_the_store(world, monkeypatch):
    put(world, mail(1, 1, ours=True), mail(2, 2))
    with app.on_account(ME):
        app.bodies[("INBOX", "2")] = {**mail(2, 2), "body": "from the body cache"}
    read = []
    real_text = world["store"].text
    monkeypatch.setattr(world["store"], "text", lambda *a, **k: read.append(a[1:]) or real_text(*a, **k))
    with app.on_account(ME):
        mails = asyncio.run(app.summary_gather(KOL))[1]
    assert [m["text"] for m in mails] == ["Hi", "from the body cache"]
    assert read == [("Sent Items", "1")]
