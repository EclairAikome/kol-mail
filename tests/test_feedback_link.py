"""The 反馈 link that every copy has: the robot address is the one typed on the 设置 page (or given to the installer),
kept in the system's credential store, never in a file a release carries; feedback that cannot go out yet (no address,
no network, POPO refusing) waits on this machine and goes out by itself later, oldest first."""

import asyncio
import json
import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import app  # noqa: E402
import autoreport  # noqa: E402
import config  # noqa: E402
import feedback  # noqa: E402
import secretstore  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

HOOK = "https://open.popo.example/robot/webhook/send?key=test"
OTHER = "https://open.popo.example/robot/webhook/send?key=other"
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
    settings = tmp_path / "settings.json"
    settings.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(config, "SETTINGS_FILE", settings)
    monkeypatch.setattr(autoreport, "_cfg", {**autoreport._cfg})
    seen["settings"] = settings
    return seen


def client():
    return TestClient(app.app, base_url="http://127.0.0.1:8765")


def use(url: str):
    """The address the app has (the world's own copy of the feedback settings)."""
    app.CFG["feedback"]["popo_webhook"] = url


# ---------------------------------------------------------------- where the address comes from

def test_only_a_configured_https_address_counts():
    assert feedback.address("") == ("", "")
    assert feedback.address(None) == ("", "")
    assert feedback.address(HOOK) == (HOOK, "settings")
    assert feedback.address(f"  {HOOK} ") == (HOOK, "settings")
    assert feedback.address("not a link") == ("", "")
    assert feedback.address("http://plain.example/hook") == ("", "")
    assert feedback.address("https://a.example/x y") == ("", "")


def test_a_file_in_the_app_folder_gives_no_address(world, monkeypatch, tmp_path):
    """Releases carried feedback_address.json before 1.3: such a file is never read now."""
    (tmp_path / "feedback_address.json").write_text(json.dumps({"popo_webhook": OTHER}), encoding="utf-8")
    monkeypatch.setattr(app, "BASE", tmp_path)
    assert app.feedback_address() == ("", "")
    assert client().get("/api/status", headers=PAGE).json()["feedback_ready"] is False


def test_status_says_ready_with_an_address(world):
    use(HOOK)
    assert client().get("/api/status", headers=PAGE).json()["feedback_ready"] is True


def test_automatic_reports_use_the_same_address(world):
    use(HOOK)
    app.apply_feedback_address()
    assert autoreport._cfg["webhook"] == HOOK


# ---------------------------------------------------------------- sending, and waiting when it cannot

def test_with_an_address_it_goes_out_at_once(world):
    use(HOOK)
    r = client().post("/api/feedback", json={"text": "按钮挡住了", "kind": "bug"}, headers=PAGE)
    assert r.status_code == 200 and r.json() == {"ok": True}
    [(url, text)] = world["posts"]
    assert url == HOOK and "按钮挡住了" in text and "KOL Mail" in text
    assert app.FEEDBACK_OUTBOX.pending() == 0


def test_without_an_address_it_waits_here_and_goes_once_one_comes(world):
    r = client().post("/api/feedback", json={"text": "第一条", "kind": "idea"}, headers=PAGE)
    assert r.status_code == 200 and r.json()["queued"] is True and "存在本机" in r.json()["note"]
    assert world["posts"] == [] and app.FEEDBACK_OUTBOX.pending() == 1
    use(HOOK)
    assert asyncio.run(app.flush_feedback()) == 1
    assert "第一条" in world["posts"][0][1] and app.FEEDBACK_OUTBOX.pending() == 0


def test_no_network_keeps_it_and_older_ones_go_first(world):
    use(HOOK)
    world["down"] = True
    for text in ("老的", "新的"):
        r = client().post("/api/feedback", json={"text": text, "kind": "bug"}, headers=PAGE)
        assert r.status_code == 200 and r.json()["queued"] is True and "ConnectError" in r.json()["note"]
    world["down"] = False
    assert asyncio.run(app.flush_feedback()) == 2
    assert ["老的" in t for _, t in world["posts"]] == [True, False]


def test_a_popo_refusal_is_said_and_the_text_is_kept(world):
    use(HOOK)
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
    # into the credential store, never into settings.json
    assert secretstore.get("feedback_webhook") == HOOK
    assert HOOK not in world["settings"].read_text(encoding="utf-8")
    shown = http.get("/api/feedback/address", headers=PAGE).json()
    assert shown["source"] == "settings" and HOOK not in json.dumps(shown) and shown["tail"] == HOOK[-4:]
    assert autoreport._cfg["webhook"] == HOOK
    assert config.load()["feedback"]["popo_webhook"] == HOOK  # what the next start reads
    r = http.post("/api/feedback/address", json={"url": ""}, headers=PAGE)
    assert r.json()["source"] == "" and app.feedback_address() == ("", "")
    assert secretstore.get("feedback_webhook") == "" and autoreport._cfg["webhook"] == ""


def test_the_settings_box_blanks_an_address_left_in_settings_json(world):
    world["settings"].write_text(json.dumps({"feedback": {"popo_webhook": OTHER, "body_key": "message"}}),
                                 encoding="utf-8")
    r = client().post("/api/feedback/address", json={"url": HOOK}, headers=PAGE)
    assert r.status_code == 200
    saved = json.loads(world["settings"].read_text(encoding="utf-8"))
    assert saved["feedback"] == {"popo_webhook": "", "body_key": "message"}
    assert secretstore.get("feedback_webhook") == HOOK


def test_the_settings_box_says_so_when_the_store_refuses(world, monkeypatch):
    def refuse(name, value):
        raise secretstore.SecretStoreError("Credential Manager write failed (5)")
    monkeypatch.setattr(secretstore, "put", refuse)
    r = client().post("/api/feedback/address", json={"url": HOOK}, headers=PAGE)
    assert r.status_code == 500 and "没保存上" in r.json()["error"]
    assert HOOK not in world["settings"].read_text(encoding="utf-8") and app.feedback_address() == ("", "")


def test_the_settings_box_refuses_what_is_not_an_https_link(world):
    r = client().post("/api/feedback/address", json={"url": "http://x.example/hook"}, headers=PAGE)
    assert r.status_code == 400
    assert "feedback" not in json.loads(world["settings"].read_text(encoding="utf-8"))
    assert secretstore.get("feedback_webhook") == ""


def test_a_saved_address_sends_what_was_waiting(world):
    client().post("/api/feedback", json={"text": "等地址", "kind": "bug"}, headers=PAGE)
    client().post("/api/feedback/address", json={"url": HOOK}, headers=PAGE)
    assert [u for u, _ in world["posts"]] == [HOOK] and app.FEEDBACK_OUTBOX.pending() == 0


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
    use(HOOK)
    monkeypatch.setattr(app, "DEV", True)
    r = client().post("/api/feedback", json={"text": "x", "kind": "bug"}, headers=PAGE)
    assert r.json()["queued"] is True and world["posts"] == []


def test_the_crash_reporter_reads_the_stored_address_under_python_isolated_mode(tmp_path):
    """The service runners start autoreport.py with python -I: the app's other modules cannot be imported there, so
    it loads the app folder's secretstore.py by its path. A feedback_address.json left from an older release is not
    read."""
    import os
    import shutil
    import subprocess
    app_dir = tmp_path / "app"
    (app_dir / "data").mkdir(parents=True)
    shutil.copy(ROOT / "autoreport.py", app_dir / "autoreport.py")
    shutil.copy(ROOT / "secretstore.py", app_dir / "secretstore.py")
    (app_dir / "feedback_address.json").write_text(json.dumps({"popo_webhook": OTHER}), encoding="utf-8")
    env = dict(os.environ, KOL_SECRET_STORE="file", KOL_MAIL_DATA=str(app_dir / "data"))
    stored = subprocess.run([sys.executable, "-I", str(app_dir / "secretstore.py"), "set", "feedback_webhook"],
                            input=HOOK.encode(), capture_output=True, env=env, timeout=60)
    assert stored.returncode == 0, stored.stderr
    probe = tmp_path / "probe.py"
    probe.write_text(
        "import importlib.util, sys\n"
        f"spec = importlib.util.spec_from_file_location('autoreport', r'{app_dir / 'autoreport.py'}')\n"
        "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
        "m.report = lambda *a, **k: True\n"
        f"m.report_exit(1, r'{tmp_path / 'none.log'}', app_dir=__import__('pathlib').Path(r'{app_dir}'))\n"
        "print(m._cfg['webhook'])\n", encoding="utf-8")
    out = subprocess.run([sys.executable, "-I", str(probe)], capture_output=True, text=True, env=env, timeout=60)
    assert out.stdout.strip().endswith(HOOK), out.stderr


def test_an_address_with_a_backslash_is_not_taken():
    assert not feedback.valid("https://a.example/x\\y")
