"""The search box matched letters anywhere, so "Ark" (a creator's name) found hundreds of mails: every mail of ours
says "Marketing Manager" in the signature and every answer quotes it (2026-11-25). An English query now matches at
word starts (searchmatch.py), sender/recipients/subject hits come first, and the server's substring hits are
checked the same way where the body is cached here."""

import asyncio
import collections
import sys
from pathlib import Path

import pytest
from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
import searchmatch  # noqa: E402


@pytest.mark.parametrize("q, text", [
    ("Ark", "ArkRiverTCG"),
    ("ark", "Thanks, Ark!"),
    ("Ark", "I play arknights"),
    ("River", "ArkRiverTCG"),
    ("TCG", "ArkRiverTCG"),
    ("Puzzle", "MrPuzzle"),
    ("777", "Kova777z"),
    ("Red Fern", "collab with Example | Red\n  Fern"),
    ("@example.com", "puzzlecontact@example.com"),
    ("example", "puzzlecontact@example.com"),
    ("纯固薪", "移到纯固薪文件夹"),
    ("原神", "Re: 原神 TCG"),
])
def test_word_starts_match(q, text):
    assert searchmatch.matcher(q)(text)


@pytest.mark.parametrize("q, text", [
    ("Ark", "Jordan\nMarketing Manager | Example"),
    ("ark", "the dark side of the market, Mark"),
    ("ARK", "MARKET"),
    ("Fern", "Redfern"),
    ("ana", "banana"),
    ("Red Fern", "Red Ferry"),
    ("Ark", ""),
])
def test_letters_inside_a_word_do_not(q, text):
    assert not searchmatch.matcher(q)(text)


def test_an_overlapping_start_is_still_found():
    # "ana" inside "banana" fails at 1, the next try must not skip the word start in "bananas ana"
    assert searchmatch.matcher("ana")("banana ana")


def test_cjk_queries_match_anywhere():
    assert not searchmatch.by_words("Ark 合作")
    assert searchmatch.matcher("Ark 合作")("关于ark 合作的事")
    assert searchmatch.by_words("Ark") and searchmatch.by_words("Café")


SIGNED = "Hi!\n\nJordan\nMarketing Manager | Example\nhttps://example.com/"
INDEX = [
    {"email_id": "1", "sender": "Pat Reyes <pat@example.com>", "recipients": ["me@example.com"],
     "subject": "Re: a proposal", "date": "2026-11-25T01:26:00+00:00", "message_id": "<1@x>"},
    {"email_id": "2", "sender": "ArkRiverTCG <ark@example.com>", "recipients": ["me@example.com"],
     "subject": "Re: River TCG, for your manager", "date": "2026-11-24T19:26:00+00:00", "message_id": "<2@x>"},
    {"email_id": "3", "sender": "Tilda <tilda@example.com>", "recipients": ["me@example.com"],
     "subject": "Re: partnership", "date": "2026-11-25T01:04:00+00:00", "message_id": "<3@x>"},
    {"email_id": "4", "sender": "James <james@example.com>", "recipients": ["me@example.com"],
     "subject": "Re: racing collab", "date": "2026-11-24T19:31:00+00:00", "message_id": "<4@x>"},
]
CACHED = {"1": SIGNED, "2": "Sounds good. " + SIGNED, "3": "Did you see what Ark posted? " + SIGNED}
# on the server: a body-only hit that is not cached here, and one whose cached body has only "Marketing"
SERVER = [
    {"email_id": "9", "sender": "Old <old@example.com>", "recipients": ["me@example.com"], "subject": "Hello",
     "date": "2026-10-01T00:00:00+00:00", "message_id": "<9@x>"},
    INDEX[0],
]


@pytest.fixture
def mailbox(monkeypatch):
    index, cached = app.PerAccount(dict), app.PerAccount(collections.OrderedDict)
    index["INBOX"] = (app.time.time(), INDEX)
    for i, body in CACHED.items():
        cached[("INBOX", i)] = {"email_id": i, "body": body}
    monkeypatch.setattr(app, "folder_index", index)
    monkeypatch.setattr(app, "bodies", cached)
    monkeypatch.setattr(app, "search_boxes", lambda: ("INBOX",))

    async def known():
        pass
    monkeypatch.setattr(app, "folders_known", known)
    calls = []

    async def call(tool, timeout=180, **args):
        calls.append(args)
        return {"emails": [dict(e) for e in SERVER]}
    monkeypatch.setattr(app.finder, "call", call)
    return calls


def search(q, scope):
    query = f"q={q}&scope={scope}".encode()
    request = Request({"type": "http", "method": "GET", "path": "/api/search", "headers": [], "query_string": query})
    import json
    return json.loads(asyncio.run(app.api_search(request)).body)


def test_ark_finds_the_creator_not_every_signed_mail(mailbox):
    got = search("Ark", "local")
    # ArkRiverTCG by sender first, then Tilda's mail that names Ark in the body; Pat and James only have
    # "Marketing" in the signature
    assert [e["email_id"] for e in got["emails"]] == ["2", "3"]


def test_server_hits_are_checked_by_word_starts(mailbox):
    got = search("Ark", "all")
    assert mailbox and mailbox[0]["text"] == "Ark"  # the server still gets the query as it is
    # 1 came back from the server, but its cached body only has "Marketing": dropped. That was every server hit
    # that could be checked, so 9 (body not here) is taken for the same noise and left out too
    assert [e["email_id"] for e in got["emails"]] == ["2", "3"]
    assert got["loose"] == 0


def test_unchecked_server_hits_stay_when_the_checked_ones_were_real(mailbox, monkeypatch):
    # the server's checkable hit is Tilda's mail that does name Ark
    monkeypatch.setattr(sys.modules[__name__], "SERVER", [SERVER[0], INDEX[2]])
    got = search("Ark", "all")
    # 9 stays, last, and the page says it could not be checked
    assert [e["email_id"] for e in got["emails"]] == ["2", "3", "9"]
    assert got["loose"] == 1


def test_an_unchecked_server_hit_found_through_a_header_is_dropped(mailbox, monkeypatch):
    # the real case: Alibaba answered "Ark" with our mails to addresses like sharkbyte@... (body not cached here)
    stark = {"email_id": "8", "sender": "Me <me@example.com>", "recipients": ["sharkbyte@example.com"],
             "subject": "Partnership", "date": "2026-11-20T00:00:00+00:00", "message_id": "<8@x>"}
    monkeypatch.setattr(sys.modules[__name__], "SERVER", [SERVER[0], stark, INDEX[2]])
    got = search("Ark", "all")
    # 8: the letters are inside its address, which is what the server found. 9's headers have no "ark": the server
    # found it in the body, so it stays as unchecked
    assert [e["email_id"] for e in got["emails"]] == ["2", "3", "9"]
    assert got["loose"] == 1


def test_a_cached_mail_without_text_is_not_dropped(mailbox):
    app.bodies[("INBOX", "3")] = {"email_id": "3", "body": ""}
    got = search("Ark", "all")
    # 3 no longer proves anything; 1 is still the only checked server hit and it fails, so the unchecked are noise
    assert [e["email_id"] for e in got["emails"]] == ["2"]
    assert search_rank_of("3") == app.HIT_LOOSE


def search_rank_of(i):
    e = next(e for e in INDEX if e["email_id"] == i)
    return app.search_rank(searchmatch.matcher("Ark"), set(), "INBOX", e)


@pytest.mark.parametrize("q, text", [
    ("Ark", "TCGArk"),
    ("ปลา", "ฉันกินปลา"),
    ("𠀀", "x𠀀y"),
])
def test_more_word_starts_and_scripts_without_spaces(q, text):
    assert searchmatch.matcher(q)(text)


def test_a_long_body_is_checked_quickly():
    import time
    body = ("Hello there, thanks for the reply. " * 900) + "\nJordan\nMarketing Manager | Example\n"
    test = searchmatch.matcher("Ark")
    start = time.perf_counter()
    for _ in range(2000):
        test(body)
    assert time.perf_counter() - start < 2  # 2000 bodies of 30 KB


def test_header_hits_come_before_newer_body_hits(mailbox):
    got = search("Manager", "local")
    # 2 has it in the subject; 1 and 3 only in the signature (4's body is not cached: not a local hit)
    assert [e["email_id"] for e in got["emails"]] == ["2", "1", "3"]



def test_find_says_where_the_query_matches_by_the_same_rule():
    import searchmatch
    text = "Jordan\nMarketing Manager | LootBar\nWe play Arknights every week"
    assert searchmatch.find("Ark", text) == text.index("Arknights")  # never inside "Marketing"
    assert searchmatch.find("报价", "这是报价单") == 2
    assert searchmatch.find("rate card", "our rate\ncard here") == 4
    assert searchmatch.find("zzz", text) == -1
