"""secretstore.py: secrets in the system's credential store. Tests use only its file backend (tests/conftest.py sets
KOL_SECRET_STORE=file before anything is imported), so the real Credential Manager or Keychain is never touched."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import secretstore  # noqa: E402


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("KOL_SECRET_STORE", "file")
    monkeypatch.setenv("KOL_MAIL_DATA", str(tmp_path / "data"))
    return tmp_path / "data" / "secrets"


def cli(tmp_path, *args, stdin: bytes = b""):
    env = dict(os.environ, KOL_SECRET_STORE="file", KOL_MAIL_DATA=str(tmp_path / "data"), PYTHONIOENCODING="utf-8")
    return subprocess.run([sys.executable, "-I", str(ROOT / "secretstore.py"), *args], input=stdin,
                          capture_output=True, env=env, timeout=60)


def test_tests_never_reach_the_real_credential_store():
    assert os.environ.get("KOL_SECRET_STORE") == "file" and secretstore.backend() == "file"


def test_file_backend_round_trip(store):
    assert secretstore.get("telegram_bot_token") == "" and not secretstore.has("telegram_bot_token")
    secretstore.put("telegram_bot_token", "123:abc")
    assert secretstore.get("telegram_bot_token") == "123:abc" and secretstore.has("telegram_bot_token")
    secretstore.put("telegram_bot_token", "456:def")  # replaced
    assert secretstore.get("telegram_bot_token") == "456:def"
    secretstore.delete("telegram_bot_token")
    assert secretstore.get("telegram_bot_token") == "" and not (store / "telegram_bot_token").exists()
    secretstore.delete("telegram_bot_token")  # deleting what is not there is fine


def test_long_and_multi_line_values_come_back_exactly(store):
    long = "A" * 20000  # longer than one Windows credential holds (CHUNK): split there, whole here
    env = "# login\r\nTELEGRAM_SESSION_STRING=" + "x" * 4000 + "\r\nTELEGRAM_API_HASH=" + "f" * 32 + "\r\n"
    secretstore.put("telegram_session_env", env)
    secretstore.put("google_sheets_token", long)
    secretstore.put("feedback_webhook", "https://例子.example/hook?键=值")
    assert secretstore.get("telegram_session_env") == env
    assert secretstore.get("google_sheets_token") == long
    assert secretstore.get("feedback_webhook") == "https://例子.example/hook?键=值"
    assert not list(store.glob("*.tmp"))


def test_an_empty_value_deletes(store):
    secretstore.put("ext_token", "0" * 32)
    secretstore.put("ext_token", "")
    assert secretstore.get("ext_token") == "" and not (store / "ext_token").exists()


@pytest.mark.parametrize("name", ["", "Bad", "1abc", "a-b", "a/b", "../x", "a" * 42])
def test_bad_names_are_refused(store, name):
    with pytest.raises(ValueError):
        secretstore.put(name, "x")
    with pytest.raises(ValueError):
        secretstore.get(name)


def test_another_data_folder_has_its_own_secrets(store, tmp_path, monkeypatch):
    secretstore.put("ext_token", "first")
    first_scope = secretstore.scope()
    monkeypatch.setenv("KOL_MAIL_DATA", str(tmp_path / "other"))
    assert secretstore.scope() != first_scope and secretstore.get("ext_token") == ""


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_the_file_backend_is_private(store):
    secretstore.put("ext_token", "x" * 32)
    assert (store / "ext_token").stat().st_mode & 0o777 == 0o600
    assert store.stat().st_mode & 0o777 == 0o700


def test_command_line_set_has_delete(tmp_path):
    value = "https://open.popo.example/robot/webhook/send?key=" + "k" * 40
    r = cli(tmp_path, "set", "feedback_webhook", stdin=(value + "\n").encode())
    assert r.returncode == 0 and r.stdout.strip() == b"ok"
    assert value.encode() not in r.stdout + r.stderr  # never printed
    r = cli(tmp_path, "has", "feedback_webhook")
    assert r.returncode == 0 and r.stdout.strip() == b"yes"
    assert (tmp_path / "data" / "secrets" / "feedback_webhook").read_text(encoding="utf-8") == value
    r = cli(tmp_path, "delete", "feedback_webhook")
    assert r.returncode == 0 and r.stdout.strip() == b"ok"
    assert cli(tmp_path, "has", "feedback_webhook").stdout.strip() == b"no"


def test_command_line_takes_a_bom_and_crlf_and_an_empty_line_deletes(tmp_path):
    assert cli(tmp_path, "set", "google_client_secret", stdin="﻿GOCSPX-secret\r\n".encode("utf-8")).returncode == 0
    assert (tmp_path / "data" / "secrets" / "google_client_secret").read_text(encoding="utf-8") == "GOCSPX-secret"
    assert cli(tmp_path, "set", "google_client_secret", stdin=b"\n").returncode == 0
    assert cli(tmp_path, "has", "google_client_secret").stdout.strip() == b"no"


def test_command_line_refuses_bad_use(tmp_path):
    assert cli(tmp_path).returncode == 2
    assert cli(tmp_path, "get", "ext_token").returncode == 2  # no command prints a secret
    r = cli(tmp_path, "set", "Bad-Name", stdin=b"x\n")
    assert r.returncode == 1 and b"bad secret name" in r.stderr
