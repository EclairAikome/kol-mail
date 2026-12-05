"""The 反馈 link that every copy has: the robot address comes from settings.json (typed on the 设置 page) or, when
none is set there, from feedback_address.json that a release carries; feedback that cannot go out yet (no address, no
network, POPO refusing) waits on this machine and goes out by itself later, oldest first."""

import asyncio
import json
import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import app  # noqa: E402
import autoreport  # noqa: E402
import config  # noqa: E402
import feedback  # noqa: E402
import publish  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

HOOK = "https://open.popo.example/robot/webhook/send?key=test"
SHIPPED = "https://open.popo.example/robot/webhook/send?key=shipped"
PAGE = {"x-kol-mail": "1", "origin": "http://127.0.0.1:8765"}


@pytest.fixture
def world(monkeypatch, tmp_path):
    """A POPO stand-in, an empty outbox, no address anywhere until a test gives one."""
    seen = {"answer": (200, {"errcode": 0}), "posts": [], "down": False}

    def handle(request: httpx.Request):
        if seen["down"]:
            raise httpx.ConnectError("no network")
        seen["posts"].append((str(request.url), json.loads(request.content)["message"]))
        status, body = seen["answer"]
        return httpx.Response(status, json=body)

    real = httpx.AsyncClient
    monkeypatch.setattr(feedback.httpx, "AsyncClient", lambda **k: real(transport=httpx.MockTransport(handle), **k))
    monkeypatch.setitem(app.CFG, "feedback", {"popo_webhook": "", "body_key": "message"})
    monkeypatch.setattr(app, "feedback_limit", feedback.Limiter())
    monkeypatch.setattr(app, "FEEDBACK_OUTBOX", feedback.Outbox(tmp_path / "feedback_outbox.json"))
    monkeypatch.setattr(app, "BASE", tmp_path / "app")
    (tmp_path / "app").mkdir()
    settings = tmp_path / "settings.json"
    settings.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(config, "SETTINGS_FILE", settings)
    monkeypatch.setattr(autoreport, "_cfg", {**autoreport._cfg})
    seen["app_dir"], seen["settings"] = tmp_path / "app", settings
    return seen


def client():
    return TestClient(app.app, base_url="http://127.0.0.1:8765")


def ship(app_dir: Path, url: str):
    (app_dir / feedback.SHIPPED_FILE).write_text(json.dumps({"popo_webhook": url}), encoding="utf-8")


# ---------------------------------------------------------------- where the address comes from

def test_the_settings_address_wins_then_the_one_the_release_carries(tmp_path):
    assert feedback.address("", tmp_path) == ("", "")
    ship(tmp_path, SHIPPED)
    assert feedback.address("", tmp_path) == (SHIPPED, "release")
    assert feedback.address(HOOK, tmp_path) == (HOOK, "settings")
    assert feedback.address("not a link", tmp_path) == (SHIPPED, "release")


def test_a_broken_or_odd_release_file_gives_no_address(tmp_path):
    (tmp_path / feedback.SHIPPED_FILE).write_text("{oops", encoding="utf-8")
    assert feedback.address("", tmp_path) == ("", "")
    ship(tmp_path, "http://plain.example/hook")
    assert feedback.address("", tmp_path) == ("", "")
    ship(tmp_path, "https://a.example/x y")
    assert feedback.address("", tmp_path) == ("", "")


def test_status_says_ready_with_only_the_release_address(world):
    ship(world["app_dir"], SHIPPED)
    assert client().get("/api/status", headers=PAGE).json()["feedback_ready"] is True


def test_automatic_reports_use_the_release_address_too(world):
    ship(world["app_dir"], SHIPPED)
    app.apply_feedback_address()
    assert autoreport._cfg["webhook"] == SHIPPED


def test_a_crash_report_finds_the_release_address(tmp_path, monkeypatch):
    """report_exit runs without the app: no settings.json, no earlier state, only the release's file."""
    (tmp_path / "data").mkdir()
    ship(tmp_path, SHIPPED)
    monkeypatch.setattr(autoreport, "_cfg", {**autoreport._cfg})
    monkeypatch.setattr(autoreport, "report", lambda *a, **k: True)
    autoreport.report_exit(1, tmp_path / "missing.log", app_dir=tmp_path)
    assert autoreport._cfg["webhook"] == SHIPPED


# ---------------------------------------------------------------- sending, and waiting when it cannot

def test_with_an_address_it_goes_out_at_once(world):
    ship(world["app_dir"], SHIPPED)
    r = client().post("/api/feedback", json={"text": "按钮挡住了", "kind": "bug"}, headers=PAGE)
    assert r.status_code == 200 and r.json() == {"ok": True}
    [(url, text)] = world["posts"]
    assert url == SHIPPED and "按钮挡住了" in text and "KOL Mail" in text
    assert app.FEEDBACK_OUTBOX.pending() == 0


def test_without_an_address_it_waits_here_and_goes_once_one_comes(world):
    r = client().post("/api/feedback", json={"text": "第一条", "kind": "idea"}, headers=PAGE)
    assert r.status_code == 200 and r.json()["queued"] is True and "存在本机" in r.json()["note"]
    assert world["posts"] == [] and app.FEEDBACK_OUTBOX.pending() == 1
    ship(world["app_dir"], SHIPPED)
    assert asyncio.run(app.flush_feedback()) == 1
    assert "第一条" in world["posts"][0][1] and app.FEEDBACK_OUTBOX.pending() == 0


def test_no_network_keeps_it_and_older_ones_go_first(world):
    ship(world["app_dir"], SHIPPED)
    world["down"] = True
    for text in ("老的", "新的"):
        r = client().post("/api/feedback", json={"text": text, "kind": "bug"}, headers=PAGE)
        assert r.status_code == 200 and r.json()["queued"] is True and "ConnectError" in r.json()["note"]
    world["down"] = False
    assert asyncio.run(app.flush_feedback()) == 2
    assert ["老的" in t for _, t in world["posts"]] == [True, False]


def test_a_popo_refusal_is_said_and_the_text_is_kept(world):
    ship(world["app_dir"], SHIPPED)
    world["answer"] = (200, {"errcode": 1, "errmsg": "keywords not in content"})
    r = client().post("/api/feedback", json={"text": "hi", "kind": "idea"}, headers=PAGE)
    assert r.status_code == 200 and "POPO 拒收" in r.json()["note"] and app.FEEDBACK_OUTBOX.pending() == 1


def test_feedback_sent_late_says_when_it_was_written(tmp_path):
    box = feedback.Outbox(tmp_path / "o.json")
    box.add("【KOL Mail 匿名反馈 · 问题】\nx", at=1_000_000.0)
    got = []

    async def sender(text):
        got.append(text)
    assert asyncio.run(box.flush(sender, now=1_000_000.0 + 3600))[0] == 1
    assert "当时没发出去" in got[0]


def test_the_outbox_keeps_only_the_newest_and_drops_very_old_ones(tmp_path, monkeypatch):
    monkeypatch.setattr(feedback, "OUTBOX_MAX", 3)
    box = feedback.Outbox(tmp_path / "o.json")
    for i in range(5):
        box.add(f"m{i}", at=1_000_000.0 + i)
    assert [e["text"] for e in box.entries(now=1_000_010.0)] == ["m2", "m3", "m4"]
    box.add("now", at=1_000_000.0 + feedback.OUTBOX_DAYS * 86400 + 10)
    assert [e["text"] for e in box.entries(now=1_000_000.0 + feedback.OUTBOX_DAYS * 86400 + 10)] == ["now"]
    assert len(feedback.Outbox(tmp_path / "o.json")._read()) >= 1  # kept on disk


def test_a_broken_outbox_file_starts_empty(tmp_path):
    (tmp_path / "o.json").write_text("not json", encoding="utf-8")
    box = feedback.Outbox(tmp_path / "o.json")
    assert box.pending() == 0
    box.add("x")
    assert box.pending() == 1


def test_the_hourly_limit_still_holds_for_waiting_feedback(world):
    for _ in range(feedback.PER_HOUR):
        assert client().post("/api/feedback", json={"text": "x", "kind": "bug"}, headers=PAGE).status_code == 200
    assert client().post("/api/feedback", json={"text": "x", "kind": "bug"}, headers=PAGE).status_code == 400


def test_feedback_works_on_the_login_screen(world, monkeypatch):
    monkeypatch.setattr(app, "LOGGED_OUT", True)
    r = client().post("/api/feedback", json={"text": "登录不上", "kind": "bug"}, headers=PAGE)
    assert r.status_code == 200


# ---------------------------------------------------------------- the 设置 page's address box

def test_the_settings_box_saves_shows_and_clears_the_address(world):
    http = client()
    assert http.get("/api/feedback/address", headers=PAGE).json()["source"] == ""
    r = http.post("/api/feedback/address", json={"url": HOOK}, headers=PAGE)
    assert r.status_code == 200 and r.json()["source"] == "settings"
    assert json.loads(world["settings"].read_text(encoding="utf-8"))["feedback"]["popo_webhook"] == HOOK
    shown = http.get("/api/feedback/address", headers=PAGE).json()
    assert shown["source"] == "settings" and HOOK not in json.dumps(shown) and shown["tail"] == HOOK[-6:]
    assert autoreport._cfg["webhook"] == HOOK
    ship(world["app_dir"], SHIPPED)
    r = http.post("/api/feedback/address", json={"url": ""}, headers=PAGE)
    assert r.json()["source"] == "release" and app.feedback_address()[0] == SHIPPED


def test_the_settings_box_refuses_what_is_not_an_https_link(world):
    r = client().post("/api/feedback/address", json={"url": "http://x.example/hook"}, headers=PAGE)
    assert r.status_code == 400
    assert "feedback" not in json.loads(world["settings"].read_text(encoding="utf-8"))


def test_a_saved_address_sends_what_was_waiting(world):
    client().post("/api/feedback", json={"text": "等地址", "kind": "bug"}, headers=PAGE)
    client().post("/api/feedback/address", json={"url": HOOK}, headers=PAGE)
    assert [u for u, _ in world["posts"]] == [HOOK] and app.FEEDBACK_OUTBOX.pending() == 0


# ---------------------------------------------------------------- the release carries the address

def test_a_release_writes_the_address_file_and_the_scan_lets_only_that_file_hold_it(tmp_path, monkeypatch):
    real_hook = "https://open.popo.example/open-apis/" + "robots/hook/" + "0123456789abcdef0123"
    deny = tmp_path / "root" / "data" / "publish-denylist.txt"
    deny.parent.mkdir(parents=True)
    deny.write_text("secretword\n", encoding="utf-8")
    monkeypatch.setattr(publish, "ROOT", tmp_path / "root")
    clone = tmp_path / "clone"
    clone.mkdir()
    rel = publish.ship_feedback(clone, real_hook)
    assert rel == feedback.SHIPPED_FILE
    assert feedback.address("", clone) == (real_hook, "release")
    (clone / "note.md").write_text(f"leaked {real_hook}\n", encoding="utf-8")
    hits = publish.scan(clone, [rel, "note.md"])
    assert not any(h.startswith(rel) for h in hits) and any(h.startswith("note.md") for h in hits)
    (clone / rel).write_text(json.dumps({"popo_webhook": real_hook, "x": "secretword"}), encoding="utf-8")
    assert any(h.startswith(rel) for h in publish.scan(clone, [rel]))  # only the address is let through


def test_the_release_address_comes_from_the_option_or_the_dev_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(publish, "ROOT", tmp_path)
    assert publish.release_feedback("") == ""
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "settings.json").write_text(json.dumps({"feedback": {"popo_webhook": HOOK}}), encoding="utf-8")
    assert publish.release_feedback("") == HOOK
    assert publish.release_feedback(SHIPPED) == SHIPPED
    with pytest.raises(SystemExit):
        publish.release_feedback("http://not-https.example/x")


# ---------------------------------------------------------------- found in review

def test_one_refused_text_does_not_hold_up_the_rest(tmp_path):
    box = feedback.Outbox(tmp_path / "o.json")
    for text in ("bad", "good1", "good2"):
        box.add(text)
    got = []

    async def sender(text):
        if text.startswith("bad"):
            raise feedback.FeedbackError("POPO 拒收：x", permanent=True)
        got.append(text)
    sent, why = asyncio.run(box.flush(sender))
    assert (sent, got) == (2, ["good1", "good2"]) and "拒收" in why
    assert [e["text"] for e in box.entries()] == ["bad"]


def test_no_network_stops_the_flush_at_once(tmp_path):
    box = feedback.Outbox(tmp_path / "o.json")
    for text in ("a", "b"):
        box.add(text)
    tries = []

    async def sender(text):
        tries.append(text)
        raise feedback.FeedbackError("发不出去：ConnectError")
    assert asyncio.run(box.flush(sender))[0] == 0 and tries == ["a"] and box.pending() == 2


def test_refusals_in_a_row_stop_the_flush(tmp_path):
    box = feedback.Outbox(tmp_path / "o.json")
    for i in range(6):
        box.add(f"m{i}")
    tries = []

    async def sender(text):
        tries.append(text)
        raise feedback.FeedbackError("POPO 返回 HTTP 404", permanent=True)
    asyncio.run(box.flush(sender))
    assert len(tries) == feedback.REFUSED_IN_A_ROW and box.pending() == 6


def test_a_dev_copy_keeps_feedback_and_sends_nothing(world, monkeypatch):
    ship(world["app_dir"], SHIPPED)
    monkeypatch.setattr(app, "DEV", True)
    r = client().post("/api/feedback", json={"text": "x", "kind": "bug"}, headers=PAGE)
    assert r.json()["queued"] is True and world["posts"] == []


def test_the_crash_reporter_reads_the_release_address_under_python_isolated_mode(tmp_path):
    """The service runners start autoreport.py with python -I: the app's other modules cannot be imported there."""
    import shutil
    import subprocess
    app_dir = tmp_path / "app"
    (app_dir / "data").mkdir(parents=True)
    shutil.copy(ROOT / "autoreport.py", app_dir / "autoreport.py")
    ship(app_dir, SHIPPED)
    probe = tmp_path / "probe.py"
    probe.write_text(
        "import importlib.util, sys\n"
        f"spec = importlib.util.spec_from_file_location('autoreport', r'{app_dir / 'autoreport.py'}')\n"
        "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
        "m.report = lambda *a, **k: True\n"
        f"m.report_exit(1, r'{tmp_path / 'none.log'}', app_dir=__import__('pathlib').Path(r'{app_dir}'))\n"
        "print(m._cfg['webhook'])\n", encoding="utf-8")
    out = subprocess.run([sys.executable, "-I", str(probe)], capture_output=True, text=True, timeout=60)
    assert out.stdout.strip().endswith(SHIPPED), out.stderr


def test_an_address_with_a_backslash_is_not_taken():
    assert not feedback.valid("https://a.example/x\y")
