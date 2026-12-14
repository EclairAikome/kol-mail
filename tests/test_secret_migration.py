"""Secrets an older version (or an installer) left in plain text move into the system's credential store at the app's
start (config.migrate_secrets): stored and verified first, only then blanked in settings.json or deleted; nothing is
lost when the store cannot be used, and readers keep working from the plain text then."""

import copy
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import secretstore  # noqa: E402
import tgsetup  # noqa: E402

BOT = "123456789:" + "AA" + "b" * 33
GSECRET = "GOCSPX-" + "s" * 20
HOOK = "https://open.popo.example/robot/webhook/send?key=old"
NEW_HOOK = "https://open.popo.example/robot/webhook/send?key=new"
EXT = "0123456789abcdef0123456789abcdef"
GTOKEN = json.dumps({"client_id": "cid", "client_secret": GSECRET, "refresh_token": "r1"})
TG_ENV = "# kol-mail\nTELEGRAM_SESSION_STRING=" + "S" * 300 + "\nTELEGRAM_API_ID=12345\nTELEGRAM_API_HASH=" + "f" * 32 + "\n"


@pytest.fixture
def old(tmp_path, monkeypatch):
    """A data folder as an older version left it: every secret in plain text."""
    data = tmp_path / "data"
    (data / "sheet").mkdir(parents=True)
    (data / "telegram").mkdir()
    settings = data / "settings.json"
    settings.write_text(json.dumps({
        "mail": {"address": "me@example.com"},
        "mobile": {"telegram_bot_token": BOT, "owner_chat_id": 42},
        "google": {"client_id": "cid.apps.googleusercontent.com", "client_secret": GSECRET},
        "feedback": {"popo_webhook": HOOK, "body_key": "message"}}, ensure_ascii=False), encoding="utf-8")
    (data / "autoreport.json").write_text(json.dumps({"used_at": 1.0, "cfg": {
        "webhook": HOOK, "body_key": "message", "who": "Me <me@example.com>"}}), encoding="utf-8")
    (data / "ext_token").write_text(EXT, encoding="utf-8")
    (data / "sheet" / "google-sheets-token.json").write_text(GTOKEN, encoding="utf-8")
    (data / "telegram" / ".env").write_text(TG_ENV, encoding="utf-8")
    monkeypatch.setattr(config, "SETTINGS_FILE", settings)
    monkeypatch.setattr(config, "S", copy.deepcopy(config.S))  # migrate_secrets updates the running settings
    logs = []
    return {"data": data, "settings": settings, "logs": logs, "log": lambda *a: logs.append(" ".join(map(str, a)))}


def everything_on_disk(data: Path) -> str:
    return "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in data.rglob("*") if p.is_file())


def test_plain_text_moves_into_the_store_and_is_blanked_or_deleted(old):
    data = old["data"]
    moved = config.migrate_secrets(data, log=old["log"])
    assert sorted(moved) == sorted(["telegram_bot_token", "google_client_secret", "feedback_webhook", "ext_token",
                                    "google_sheets_token", "telegram_session_env"])
    assert secretstore.get("telegram_bot_token") == BOT
    assert secretstore.get("google_client_secret") == GSECRET
    assert secretstore.get("feedback_webhook") == HOOK
    assert secretstore.get("ext_token") == EXT
    assert secretstore.get("google_sheets_token") == GTOKEN
    assert secretstore.get("telegram_session_env") == TG_ENV
    # settings.json keeps its structure, with "" where a secret was
    saved = json.loads(old["settings"].read_text(encoding="utf-8"))
    assert saved["mobile"] == {"telegram_bot_token": "", "owner_chat_id": 42}
    assert saved["google"] == {"client_id": "cid.apps.googleusercontent.com", "client_secret": ""}
    assert saved["feedback"] == {"popo_webhook": "", "body_key": "message"}
    # the crash reporter's copy of the address is gone, the rest of its state stays
    assert json.loads((data / "autoreport.json").read_text(encoding="utf-8")) == {
        "used_at": 1.0, "cfg": {"body_key": "message", "who": "Me <me@example.com>"}}
    for rel in ("ext_token", "sheet/google-sheets-token.json", "telegram/.env"):
        assert not (data / rel).exists(), rel
    disk = everything_on_disk(data)
    for secret in (BOT, GSECRET, HOOK, EXT, "S" * 300, "f" * 32, "r1"):
        assert secret not in disk, secret
    # the running settings and every later load() still see them where they always were
    assert config.S["mobile"]["telegram_bot_token"] == BOT and config.S["feedback"]["popo_webhook"] == HOOK
    loaded = config.load()
    assert loaded["mobile"]["telegram_bot_token"] == BOT and loaded["google"]["client_secret"] == GSECRET
    assert loaded["feedback"]["popo_webhook"] == HOOK
    # nothing secret in the log
    assert all(s not in line for line in old["logs"] for s in (BOT, GSECRET, HOOK, EXT))
    assert config.migrate_secrets(data, log=old["log"]) == []  # once is enough: the next start changes nothing


def test_readers_find_the_moved_secrets(old):
    import importlib
    sys.path.insert(0, str(ROOT / "sheet"))
    googlegrid = importlib.import_module("googlegrid")
    config.migrate_secrets(old["data"], log=old["log"])
    setup = tgsetup.Setup(old["data"])
    assert setup.session() == "S" * 300
    assert setup.backend_env() == {"TELEGRAM_API_ID": "12345", "TELEGRAM_API_HASH": "f" * 32}
    assert googlegrid.credentials(old["data"] / "sheet").load()["refresh_token"] == "r1"


def test_a_value_the_store_already_holds_is_kept_and_the_plain_text_only_blanked(old):
    """The installers write the store before the app starts; an older settings.json may still hold an older
    value, which must not replace the installer's."""
    secretstore.put("feedback_webhook", NEW_HOOK)
    secretstore.put("google_client_secret", "GOCSPX-from-the-installer")
    moved = config.migrate_secrets(old["data"], log=old["log"])
    assert "feedback_webhook" not in moved and "google_client_secret" not in moved
    assert secretstore.get("feedback_webhook") == NEW_HOOK
    assert secretstore.get("google_client_secret") == "GOCSPX-from-the-installer"
    saved = json.loads(old["settings"].read_text(encoding="utf-8"))
    assert saved["feedback"]["popo_webhook"] == "" and saved["google"]["client_secret"] == ""
    assert config.S["feedback"]["popo_webhook"] == NEW_HOOK
    assert config.load()["google"]["client_secret"] == "GOCSPX-from-the-installer"
    assert "webhook" not in json.loads((old["data"] / "autoreport.json").read_text(encoding="utf-8"))["cfg"]


def test_the_crash_reporters_copy_is_used_when_nothing_else_has_the_address(old):
    old["settings"].write_text(json.dumps({"feedback": {"popo_webhook": ""}}), encoding="utf-8")
    config.migrate_secrets(old["data"], log=old["log"])
    assert secretstore.get("feedback_webhook") == HOOK
    assert "webhook" not in json.loads((old["data"] / "autoreport.json").read_text(encoding="utf-8"))["cfg"]


def test_a_store_that_refuses_keeps_everything_in_plain_text(old, monkeypatch):
    def refuse(name, value):
        raise secretstore.SecretStoreError("Credential Manager write failed (1312)")
    monkeypatch.setattr(secretstore, "put", refuse)
    before = {p: p.read_bytes() for p in old["data"].rglob("*") if p.is_file()}
    assert config.migrate_secrets(old["data"], log=old["log"]) == []
    assert {p: p.read_bytes() for p in old["data"].rglob("*") if p.is_file()} == before  # nothing lost or changed
    assert any("refused" in line for line in old["logs"])
    assert all(s not in line for line in old["logs"] for s in (BOT, GSECRET, HOOK, EXT))
    # and everything still works from the plain text
    loaded = config.load()
    assert loaded["mobile"]["telegram_bot_token"] == BOT and loaded["feedback"]["popo_webhook"] == HOOK
    assert tgsetup.Setup(old["data"]).session() == "S" * 300


def test_a_store_that_cannot_be_read_changes_nothing(old, monkeypatch):
    def broken(name):
        raise secretstore.SecretStoreError("Credential Manager read failed (1312)")
    monkeypatch.setattr(secretstore, "get", broken)
    before = {p: p.read_bytes() for p in old["data"].rglob("*") if p.is_file()}
    assert config.migrate_secrets(old["data"], log=old["log"]) == []
    assert {p: p.read_bytes() for p in old["data"].rglob("*") if p.is_file()} == before
    loaded = config.load()
    assert loaded["mobile"]["telegram_bot_token"] == BOT and loaded["google"]["client_secret"] == GSECRET
    setup = tgsetup.Setup(old["data"])
    setup.log = lambda *a: None
    assert setup.session() == "S" * 300


def test_writers_use_the_store_never_settings_json(old):
    config.migrate_secrets(old["data"], log=old["log"])
    new = config.set_secret("mobile", "telegram_bot_token", "987654321:" + "C" * 35)
    assert new["mobile"]["telegram_bot_token"] == "987654321:" + "C" * 35
    assert config.S["mobile"]["telegram_bot_token"] == "987654321:" + "C" * 35
    assert "C" * 35 not in old["settings"].read_text(encoding="utf-8")
    assert secretstore.get("telegram_bot_token") == "987654321:" + "C" * 35
    config.set_secret("mobile", "telegram_bot_token", "")
    assert secretstore.get("telegram_bot_token") == "" and config.load()["mobile"]["telegram_bot_token"] == ""


def test_a_writer_blanks_a_plain_text_copy_an_installer_left(old):
    config.set_secret("feedback", "popo_webhook", NEW_HOOK)
    saved = json.loads(old["settings"].read_text(encoding="utf-8"))
    assert saved["feedback"]["popo_webhook"] == "" and secretstore.get("feedback_webhook") == NEW_HOOK


def test_a_writer_the_store_refuses_changes_nothing(old, monkeypatch):
    def refuse(name, value):
        raise secretstore.SecretStoreError("no")
    monkeypatch.setattr(secretstore, "put", refuse)
    before = old["settings"].read_bytes()
    with pytest.raises(secretstore.SecretStoreError):
        config.set_secret("mobile", "telegram_bot_token", "987654321:" + "C" * 35)
    assert old["settings"].read_bytes() == before and config.S["mobile"]["telegram_bot_token"] != "987654321:" + "C" * 35


def test_pairing_a_phone_bot_keeps_its_token_in_the_store(old, monkeypatch):
    """设置 → 手机: the bot token the owner pastes goes into the credential store, never into settings.json, and the
    bot uses it at once."""
    import app
    import mobile
    from starlette.testclient import TestClient

    class Cases:
        def set_kv(self, key, value):
            pass

        def drop_held(self):
            pass

    async def get_me(self, method, **params):
        return {"username": "kol_test_bot"}

    async def close(self):
        pass
    monkeypatch.setattr(mobile.Bot, "call", get_me)
    monkeypatch.setattr(mobile.Bot, "close", close)
    monkeypatch.setattr(app, "cases", Cases())
    monkeypatch.setattr(app, "bot_state", {"bot": None, "token": "", "username": ""})
    monkeypatch.setitem(config.S, "mobile", {"telegram_bot_token": "", "owner_chat_id": 0})
    old["settings"].write_text(json.dumps({"mobile": {"telegram_bot_token": "", "owner_chat_id": 7}}),
                               encoding="utf-8")
    token = "987654321:" + "D" * 35
    http = TestClient(app.app, base_url="http://127.0.0.1:8765")
    r = http.post("/api/mobile/token", json={"token": token},
                  headers={"x-kol-mail": "1", "origin": "http://127.0.0.1:8765"})
    assert r.status_code == 200 and r.json()["bot_username"] == "kol_test_bot"
    assert secretstore.get("telegram_bot_token") == token
    saved = json.loads(old["settings"].read_text(encoding="utf-8"))
    assert saved["mobile"] == {"telegram_bot_token": "", "owner_chat_id": 0}  # a new bot is paired again
    assert config.S["mobile"]["telegram_bot_token"] == token and app.current_bot().token == token


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_settings_json_keeps_its_permissions_and_a_new_one_is_private(old, tmp_path, monkeypatch):
    os.chmod(old["settings"], 0o640)
    config.update(["mail", "label"], "x")
    assert old["settings"].stat().st_mode & 0o777 == 0o640
    fresh = tmp_path / "fresh" / "settings.json"
    monkeypatch.setattr(config, "SETTINGS_FILE", fresh)
    config.update(["mail", "label"], "y")
    assert fresh.stat().st_mode & 0o777 == 0o600


def test_settings_json_is_written_whole_with_its_line_endings(old):
    config.update(["mail", "label"], "x")
    raw = old["settings"].read_bytes()
    assert json.loads(raw)["mail"]["label"] == "x" and raw.endswith(os.linesep.encode())
    assert not list(old["settings"].parent.glob("*.tmp"))
