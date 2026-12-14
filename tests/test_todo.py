"""待办: a to-do tool of the user's own (settings "todo"), on the pet and in the page. Here the tool is a small script
that answers from a file, so nothing of anyone's real list is ever read."""

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
import petfeed  # noqa: E402
from pet import brain  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

HEADERS = {"X-KOL-Mail": "1", "Origin": "http://127.0.0.1:8765"}
TOOL = '''
import json, sys
from pathlib import Path
here = Path(__file__).parent
verb, rest = sys.argv[1], sys.argv[2:]
asked = json.loads(sys.stdin.buffer.read().decode("utf-8") or "{}") if "--stdin" in rest else {}
(here / "calls.jsonl").open("a", encoding="utf-8").write(json.dumps([verb, rest, asked], ensure_ascii=False) + "\\n")
answers = json.loads((here / "answers.json").read_text(encoding="utf-8"))
sys.stdout.buffer.write(json.dumps(answers.get(verb, {"status": "ok"}), ensure_ascii=False).encode("utf-8"))
'''
NUDGE = {"seq": "7:1", "id": 7, "title": "今天要做 · Ana", "line1": "发合同", "line2": "11-26 说明天发", "link": "#todo=7",
         "sticky": False, "buttons": [{"id": "done", "label": "做完了"}, {"id": "snooze", "label": "稍后"},
                                      {"id": "help", "label": "帮我做"}]}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make_brain():
    clock, wall = Clock(), Clock()
    b = brain.Brain(lambda s: 1000, "b1", now=clock, wall=wall, pick=lambda lines: lines[0])
    return b, clock, wall


def poll(b, wall, **kw):
    data = {"boot": "b1", "seq": 0, "events": [], "unread": 0, "busy": None, "error": None, "off_hours": False,
            "settings": {"enabled": True, "muted": False}, "url": "http://127.0.0.1:8765/"}
    data.update(kw)
    b.on_poll(data)


def reminder(seq, at, **kw):
    return {"seq": seq, "at": at, "kind": "todo", "id": 7, "title": "今天要做 · Ana", "line1": "发合同", "line2": "",
            "link": "http://127.0.0.1:8765/#todo=7", "sticky": False,
            "buttons": [{"id": "done", "label": "做完了"}, {"id": "snooze", "label": "稍后"}, {"id": "open", "label": "看备料"}],
            **kw}


def mail(seq, at):
    return {"seq": seq, "at": at, "kind": "mail", "title": "新邮件 · Bo", "line1": "合作", "line2": "",
            "link": f"http://127.0.0.1:8765/#open=INBOX/{seq}"}


# ---------------------------------------------------------------- the pet

def test_a_reminder_comes_up_with_its_buttons_and_an_answer_goes_back():
    b, clock, wall = make_brain()
    poll(b, wall)
    poll(b, wall, events=[reminder(1, wall.t)])
    up = b.bubble()
    assert up.title == "今天要做 · Ana" and [x[1] for x in up.buttons] == ["做完了", "稍后", "看备料"]
    assert b.state() == "hop"
    assert b.on_button(0) == ("act", 7, "done")
    assert b.bubble().say and b.bubble().title == brain.TODO_LINES["done"][0]  # she says a word, the reminder is gone
    assert b.on_button(0) is None


def test_the_look_button_opens_the_item_and_a_click_on_the_bubble_does_too():
    b, clock, wall = make_brain()
    poll(b, wall)
    poll(b, wall, events=[reminder(1, wall.t)])
    assert b.on_button(2) == ("open", "http://127.0.0.1:8765/#todo=7")
    poll(b, wall, events=[reminder(2, wall.t)])
    assert b.on_bubble_click() == "http://127.0.0.1:8765/#todo=7" and b.bubble() is None


def test_a_reminder_goes_away_by_itself_and_an_overdue_one_stays_longer():
    b, clock, wall = make_brain()
    poll(b, wall)
    poll(b, wall, events=[reminder(1, wall.t)])
    clock.t += brain.TODO_FOR + 1
    assert b.bubble() is None
    poll(b, wall, events=[reminder(2, wall.t, sticky=True)])
    clock.t += brain.TODO_FOR + 1
    assert b.bubble().todo == 7
    clock.t += brain.TODO_STICKY_FOR
    assert b.bubble() is None


def test_a_reminder_waits_for_a_mail_s_bubble_and_gives_way_to_a_new_mail():
    b, clock, wall = make_brain()
    poll(b, wall)
    poll(b, wall, events=[mail(1, wall.t), reminder(2, wall.t)])
    assert b.bubble().title == "新邮件 · Bo"
    clock.t += brain.BUBBLE_FOR + 1
    assert b.bubble().todo == 7  # now it is the reminder's turn
    poll(b, wall, events=[mail(3, wall.t)])
    up = b.bubble()
    assert up.title == "新邮件 · Bo" and up.more == 0 and not up.buttons


def test_she_never_carries_a_standing_count_of_what_is_due():
    b, clock, wall = make_brain()
    poll(b, wall, todo={"due": 3, "open": 9})
    assert b.bubble() is None
    assert b.on_bubble_click() is None
    poll(b, wall, events=[reminder(2, wall.t)], todo={"due": 3, "open": 9})
    assert b.bubble().todo == 7
    clock.t += brain.TODO_FOR + 1
    assert b.bubble() is None  # the reminder went away and nothing stays up after it


def test_muted_she_hops_for_a_reminder_but_shows_nothing():
    b, clock, wall = make_brain()
    poll(b, wall, settings={"enabled": True, "muted": True}, todo={"due": 2, "open": 2})
    poll(b, wall, settings={"enabled": True, "muted": True}, todo={"due": 2, "open": 2}, events=[reminder(1, wall.t)])
    assert b.bubble() is None and b.state() == "hop"


def test_a_notice_without_an_item_has_no_buttons():
    b, clock, wall = make_brain()
    poll(b, wall)
    poll(b, wall, events=[reminder(1, wall.t, id=0, title="开工小结", link="http://127.0.0.1:8765/#todo=digest")])
    up = b.bubble()
    assert up.title == "开工小结" and up.buttons == () and b.on_button(0) is None
    assert b.on_bubble_click() == "http://127.0.0.1:8765/#todo=digest"


# ---------------------------------------------------------------- the app

@pytest.fixture
def tool(tmp_path, monkeypatch):
    """A to-do tool that answers what answers.json says and writes down what it was asked."""
    (tmp_path / "tool.py").write_text(TOOL, encoding="utf-8")

    def answers(**by_verb):
        (tmp_path / "answers.json").write_text(json.dumps(by_verb, ensure_ascii=False), encoding="utf-8")

    def calls():
        path = tmp_path / "calls.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
    answers()
    monkeypatch.setitem(app.CFG, "todo", {"command": [sys.executable, str(tmp_path / "tool.py")]})
    monkeypatch.setattr(app, "DEV", False)
    monkeypatch.setattr(app, "feed", petfeed.Feed())
    monkeypatch.setattr(app, "todo_state", {"badge": None, "error": None, "work_at": 0.0, "working": False,
                                            "again": False, "rerun": False})
    monkeypatch.setattr(app, "PET_SETTINGS", tmp_path / "pet.json")
    tool = type("Tool", (), {"answers": staticmethod(answers), "calls": staticmethod(calls)})
    return tool


@pytest.fixture
def client(tool):
    return TestClient(app.starlette_app)


def test_without_a_tool_there_is_no_todo_anywhere(monkeypatch):
    monkeypatch.setitem(app.CFG, "todo", {"command": []})
    c = TestClient(app.starlette_app)
    assert c.get("/api/todo", headers=HEADERS).json() == {"enabled": False}
    assert c.get("/api/pet", headers=HEADERS).json()["todo"] is None
    assert c.post("/api/todo/act", json={"id": 1, "action": "done"}, headers=HEADERS).status_code == 409


def test_a_tick_gives_the_pet_the_count_and_one_reminder(tool, client, monkeypatch):
    tool.answers(tick={"status": "ok", "badge": {"due": 2, "open": 5}, "nudge": NUDGE, "notices": []})
    app.feed.polled()  # the pet is running
    monkeypatch.setattr(app, "todo_working_now", lambda: True)
    asyncio.run(app.todo_tick())
    assert tool.calls()[-1][:2] == ["tick", ["--nudge", "1"]]
    seen = client.get("/api/pet", headers=HEADERS).json()
    assert seen["todo"] == {"due": 2, "open": 5}
    event = seen["events"][-1]
    assert event["kind"] == "todo" and event["id"] == 7 and event["link"] == "http://127.0.0.1:8765/#todo=7"
    assert [b["id"] for b in event["buttons"]] == ["done", "snooze", "help"]


def test_no_reminder_is_spent_off_hours_or_without_a_pet(tool, monkeypatch):
    tool.answers(tick={"status": "ok", "badge": {"due": 1, "open": 1}, "nudge": None, "notices": []})
    monkeypatch.setattr(app, "todo_working_now", lambda: True)
    asyncio.run(app.todo_tick())  # nobody polled: no pet
    app.feed.polled()
    monkeypatch.setattr(app, "todo_working_now", lambda: False)
    asyncio.run(app.todo_tick())
    assert [c[1] for c in tool.calls()] == [["--nudge", "0"], ["--nudge", "0"]]


def test_a_link_from_the_tool_is_only_ever_a_place_in_this_page():
    assert app.todo_link("#todo=12") == "http://127.0.0.1:8765/#todo=12"
    assert app.todo_link("#todo=digest") == "http://127.0.0.1:8765/#todo=digest"
    for odd in ("https://evil.example/", "#open=INBOX/1", "//evil.example", "#todo=1&x=<script>", None):
        assert app.todo_link(odd) == "http://127.0.0.1:8765/#todo"


def test_the_page_lists_what_the_tool_lists_and_answers_go_to_it(tool, client):
    tool.answers(list={"status": "ok", "items": [{"id": 7, "title": "发合同"}], "badge": {"due": 1, "open": 1}},
                 act={"status": "ok", "item": {"id": 7, "status": "done"}, "badge": {"due": 0, "open": 0}},
                 add={"status": "ok", "item": {"id": 8, "title": "周三前交方案"}})
    listed = client.get("/api/todo", headers=HEADERS).json()
    assert listed["enabled"] is True and listed["items"] == [{"id": 7, "title": "发合同"}]
    done = client.post("/api/todo/act", json={"id": 7, "action": "done"}, headers=HEADERS).json()
    assert done["ok"] and done["badge"] == {"due": 0, "open": 0}
    assert tool.calls()[-1] == ["act", ["--stdin"], {"action": "done", "arg": "", "id": 7}]
    added = client.post("/api/todo/add", json={"text": "周三前交方案"}, headers=HEADERS).json()
    assert added["item"]["id"] == 8 and tool.calls()[-1] == ["add", ["--stdin"], {"text": "周三前交方案"}]


def test_an_answer_the_tool_does_not_know_or_refuses_is_an_error_not_a_crash(tool, client):
    assert client.post("/api/todo/act", json={"id": 7, "action": "rm -rf"}, headers=HEADERS).status_code == 400
    assert client.post("/api/todo/act", json={"id": "7; x", "action": "done"}, headers=HEADERS).status_code == 400
    tool.answers(act={"status": "error", "error": "账上没有这一条"})
    refused = client.post("/api/todo/act", json={"id": 9, "action": "done"}, headers=HEADERS)
    assert refused.status_code == 400 and refused.json()["error"] == "账上没有这一条"
    assert client.post("/api/todo/add", json={"text": "   "}, headers=HEADERS).status_code == 400


def test_a_tool_that_prints_nonsense_is_an_error_message(tool, client, tmp_path):
    (tmp_path / "tool.py").write_text("print('Traceback: boom')", encoding="utf-8")
    assert "看不懂" in client.get("/api/todo", headers=HEADERS).json()["error"]
    assert client.post("/api/todo/act", json={"id": 1, "action": "done"}, headers=HEADERS).status_code == 502
    with pytest.raises(ValueError):
        asyncio.run(app.todo_tick())


def test_help_me_starts_the_tool_s_work_at_once(tool, client, monkeypatch):
    started = []
    monkeypatch.setattr(app, "spawn", lambda coro, what: (started.append(what), coro.close()))
    tool.answers(act={"status": "ok", "work": True, "item": {"id": 7}, "badge": {"due": 0, "open": 1}})
    assert client.post("/api/todo/act", json={"id": 7, "action": "help"}, headers=HEADERS).json()["ok"]
    assert started == ["todo work"]


def test_the_tool_never_works_twice_at_a_time_and_a_second_request_follows_the_first(tool):
    tool.answers(work={"status": "ok", "reviewed": [], "prepared": [], "errors": []})
    app.todo_state["working"] = True
    asyncio.run(app.todo_work())  # one is running: this one only leaves word
    assert app.todo_state["again"] is True and tool.calls() == []
    app.todo_state["working"] = False
    asyncio.run(app.todo_work())
    assert tool.calls()[-1][0] == "work" and app.todo_state["rerun"] is True and app.todo_state["again"] is False


def test_a_mail_pushes_a_reminder_aside_and_it_comes_back_after_the_mail():
    b, clock, wall = make_brain()
    poll(b, wall)
    poll(b, wall, events=[reminder(1, wall.t)])
    assert b.bubble().todo == 7
    poll(b, wall, events=[mail(2, wall.t)])
    assert b.bubble().title == "新邮件 · Bo"
    clock.t += brain.BUBBLE_FOR + 1
    back = b.bubble()
    assert back.todo == 7 and [x[0] for x in back.buttons] == ["done", "snooze", "open"]
    assert b.on_button(0) == ("act", 7, "done")
    clock.t += brain.SAY_FOR + 1
    poll(b, wall, events=[mail(3, wall.t)])  # answered: a later mail brings nothing back
    clock.t += brain.BUBBLE_FOR + 1
    assert b.bubble() is None


def test_reminders_that_come_during_a_mail_s_bubble_are_shown_one_after_the_other():
    b, clock, wall = make_brain()
    poll(b, wall)
    poll(b, wall, events=[mail(1, wall.t), reminder(2, wall.t), reminder(3, wall.t, id=0, title="收工小结", buttons=[])])
    clock.t += brain.BUBBLE_FOR + 1
    assert b.bubble().todo == 7
    clock.t += brain.TODO_FOR + 1
    assert b.bubble().title == "收工小结"


def test_an_odd_item_number_or_a_broken_body_is_refused_politely(tool, client):
    for odd in ("²", "9" * 30, -1, 1.5):
        assert client.post("/api/todo/act", json={"id": odd, "action": "done"}, headers=HEADERS).status_code == 400
    broken = client.post("/api/todo/act", content=b"{not json", headers={**HEADERS, "Content-Type": "application/json"})
    assert broken.status_code == 400 and tool.calls() == []


def test_a_wrong_reminder_and_its_reason_go_to_the_tool(tool, client):
    tool.answers(act={"status": "ok", "item": {"id": 7, "status": "open"}, "badge": {"due": 1, "open": 1}})
    assert client.post("/api/todo/act", json={"id": 7, "action": "wrong", "arg": "太烦"}, headers=HEADERS).json()["ok"]
    assert tool.calls()[-1] == ["act", ["--stdin"], {"action": "wrong", "arg": "太烦", "id": 7}]


def test_hidden_characters_in_an_answer_s_argument_never_reach_the_tool(tool, client):
    tool.answers(act={"status": "ok", "item": {"id": 7}, "badge": {"due": 0, "open": 0}})
    hidden = "".join(chr(c) for c in (0x202E, 0x200B, 0xE000))
    client.post("/api/todo/act", json={"id": 7, "action": "drop", "arg": f"不用{hidden}了"}, headers=HEADERS)
    assert tool.calls()[-1][2]["arg"] == "不用了"


def test_a_button_s_answer_that_fails_is_tried_again_and_then_the_pet_is_told(monkeypatch):
    from pet import client as pet_client
    c = pet_client.Client(8765)
    tries = []

    def down(path, body=None):
        tries.append(path)
        raise OSError("the app is restarting")
    monkeypatch.setattr(c, "_request", down)
    c.act(7, "done")
    c.save(scale=1.2)
    for _ in range(pet_client.ACT_RETRIES + 1):
        assert c.answers.empty()
        c.flush()
    assert tries.count("/api/todo/act") == pet_client.ACT_RETRIES + 1 and tries.count("/api/pet/settings") == 1
    assert c.answers.get_nowait() == {"act_failed": {"id": 7, "action": "done"}} and c.outbox.empty()
    ok = []
    monkeypatch.setattr(c, "_request", lambda path, body=None: ok.append(path) or {})
    c.act(7, "snooze")
    c.flush()
    c.flush()
    assert ok == ["/api/todo/act"] and c.answers.empty()  # through at once: tried once, nothing to say


def test_an_answer_that_never_got_through_brings_the_reminder_back_saying_so():
    b, clock, wall = make_brain()
    poll(b, wall)
    poll(b, wall, events=[reminder(1, wall.t)])
    assert b.on_button(0) == ("act", 7, "done")
    clock.t += brain.SAY_FOR + 1
    assert b.bubble() is None
    b.on_poll({"act_failed": {"id": 7, "action": "done"}})
    back = b.bubble()
    assert back.todo == 7 and back.line2 == brain.ACT_LOST and [x[0] for x in back.buttons] == ["done", "snooze", "open"]
    assert b.settings == {"enabled": True, "muted": False}  # not taken for an answer from the app
    b.on_poll({"act_failed": {"id": 99, "action": "done"}})  # one it no longer has: at least she says so
    assert b.said and b.said.title == brain.ACT_LOST


def test_a_colleagues_sheet_is_copied_for_the_todo_tool_with_only_its_columns(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "TODO_SHEET", tmp_path / "todo_sheet.json")
    app.save_todo_sheet([{"行": 3, "邮箱": "Bo@MCN.example.com; cy@x.com", "KOL": "Bo​", "阶段": "洽谈中", "进展摘要": "x" * 900,
                          "token": "secret"},
                         {"行": "7", "邮箱": "", "KOL": "Cy"}])
    data = json.loads((tmp_path / "todo_sheet.json").read_text(encoding="utf-8"))
    assert data["at"]
    first, second = data["rows"]
    assert first["row"] == 3 and first["emails"] == ["bo@mcn.example.com", "cy@x.com"] and first["name"] == "Bo"
    assert first["stage"] == "洽谈中" and len(first["summary"]) == 500 and "token" not in first
    assert second["row"] == 0 and second["emails"] == []
    assert set(first) == {"row", "emails", "name", "channel", "chat", "owner", "summary", "last_contact", "stage", "terms"}
    assert not (tmp_path / "todo_sheet.tmp").exists()


# ---------------------------------------------------------------- the butler found by itself, its reports, its upkeep

def test_with_no_command_the_butler_is_found_by_itself(monkeypatch, tmp_path):
    butler = tmp_path / "管家" / "butler.py"
    monkeypatch.setattr(app, "DEV", False)
    monkeypatch.setattr(app, "todo_found", {"at": -1e9, "path": None})
    monkeypatch.setattr(app.butlerkeeper, "find", lambda *a, **k: butler)
    monkeypatch.setitem(app.CFG, "todo", {"command": []})
    assert app.todo_command() == [sys.executable, str(butler)]
    monkeypatch.setitem(app.CFG, "todo", {"command": [], "auto": False})
    assert app.todo_command() == []
    monkeypatch.setitem(app.CFG, "todo", {"command": ["python", "C:/own/tool.py"]})
    assert app.todo_command() == ["python", "C:/own/tool.py"]
    monkeypatch.setattr(app, "DEV", True)
    assert app.todo_command() == []


def test_with_nothing_found_there_is_no_todo(monkeypatch):
    monkeypatch.setattr(app, "DEV", False)
    monkeypatch.setattr(app, "todo_found", {"at": -1e9, "path": None})
    monkeypatch.setattr(app.butlerkeeper, "find", lambda *a, **k: None)
    monkeypatch.setitem(app.CFG, "todo", {"command": []})
    assert app.todo_command() == []


def test_the_butler_s_troubles_reach_the_maintainer_only_from_a_public_copy_and_masked(monkeypatch):
    sent = []
    monkeypatch.setattr(app.autoreport, "report", lambda where, error, detail="", **k: sent.append((where, error, k)))
    monkeypatch.setattr(app, "todo_keeper", {"day": "", "public": False, "version": "0.2.5", "update": None,
                                              "doctor": None})
    app.todo_report("复查一轮", "x")
    assert sent == []  # a maintainer's own copy says nothing
    app.todo_keeper["public"] = True
    app.todo_report("复查一轮", "K0001: ana.gamer@gmail.com 的私信读不了")
    where, error, kw = sent[0]
    assert where == "管家 0.2.5 · 复查一轮" and "ana.gamer" not in error and "***@***" in error
    assert kw.get("with_log") is False


def test_a_round_s_errors_are_reported_one_by_one(tool, monkeypatch):
    sent = []
    monkeypatch.setattr(app, "todo_report", lambda where, error: sent.append((where, error)))
    tool.answers(work={"status": "ok", "errors": ["找不到 CodeMaker 命令行", "K0001: 读不了"], "reviewed": []})
    asyncio.run(app.todo_work())
    assert sent == [("复查一轮", "找不到 CodeMaker 命令行"), ("复查一轮", "K0001: 读不了")]


def test_once_a_day_the_butler_is_updated_and_checked_and_its_problems_reported(monkeypatch, tmp_path):
    sent = []
    monkeypatch.setattr(app, "todo_report", lambda where, error: sent.append((where, error)))
    monkeypatch.setattr(app, "todo_keeper", {"day": "", "public": False, "version": "", "update": None, "doctor": None})
    monkeypatch.setattr(app.butlerkeeper, "is_public_copy", lambda folder: True)
    monkeypatch.setitem(app.CFG, "todo", {**(app.CFG.get("todo") or {}), "auto_update": True})
    monkeypatch.setattr(app.butlerkeeper, "doctor", lambda b: {"status": "problems", "version": "0.2.4",
                                                              "problems": ["选的是 CodeMaker，但哪里都没找到它的命令行"]})
    monkeypatch.setattr(app.butlerkeeper, "update", lambda b, v: {"status": "error", "error": "本地改过 review.py"})
    state = app.todo_keep(tmp_path / "butler.py")
    assert state["update"]["status"] == "error" and app.todo_keeper["public"] is True
    assert ("自动更新", "本地改过 review.py") in sent and ("自检", "选的是 CodeMaker，但哪里都没找到它的命令行") in sent
