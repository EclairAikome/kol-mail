"""Tests run against a fixed example identity, never the settings of the machine they run on."""

import json
import os
import tempfile
from pathlib import Path

_settings = Path(tempfile.mkdtemp(prefix="kol-mail-test-")) / "settings.json"
_settings.write_text(json.dumps({
    "mail": {"account_name": "me", "address": "me@example.com", "company_domain": "@example.com"},
    "identity": {"name": "Me", "company": "Example", "signature": "Me\nMarketing Manager | Example\nhttps://example.com/"},
}), encoding="utf-8")
os.environ["KOL_MAIL_SETTINGS"] = str(_settings)
os.environ["KOL_MAIL_DATA"] = str(_settings.parent / "data")  # app.py writes its files here, never in the checkout
# attachdir.py downloads into %LOCALAPPDATA%\kol-mail\attach-tmp: a test never touches the real one
os.environ["LOCALAPPDATA"] = str(_settings.parent / "localappdata")
# Secrets (secretstore.py) go to <KOL_MAIL_DATA>/secrets, never into the real Credential Manager or Keychain: set
# before anything is imported, and inherited by every child process a test starts.
os.environ["KOL_SECRET_STORE"] = "file"
_secrets_dir = _settings.parent / "data" / "secrets"


import shutil  # noqa: E402

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _no_secret_left_over(monkeypatch):
    """A test starts with an empty secret store and leaves nothing in it for the next one, also in config's
    per-process copy of what it read from the store."""
    monkeypatch.setenv("KOL_SECRET_STORE", "file")
    shutil.rmtree(_secrets_dir, ignore_errors=True)
    import config
    monkeypatch.setattr(config, "_secrets", {})
    monkeypatch.setattr(config, "_unreadable", set())
    yield
    shutil.rmtree(_secrets_dir, ignore_errors=True)


@pytest.fixture(autouse=True)
def _no_filing_left_over(monkeypatch):
    """Whom a mail is filed under (convperson.py) is kept per mailbox on disk: a test starts with nothing filed and
    leaves nothing for the next one."""
    import sys
    app = sys.modules.get("app")
    if app is not None:
        monkeypatch.setattr(app, "person_stores", {})
        monkeypatch.setattr(app, "invited_cache", {})
        monkeypatch.setattr(app, "by_id_cache", {})
    yield
    for path in (_settings.parent / "data" / "index").glob("*/persons.json"):
        path.unlink()


@pytest.fixture(autouse=True)
def _every_scan_is_the_first(monkeypatch):
    """A scan remembers what it found (a look that finds the same mails ends there) and when the junk rescue last
    ran beside it: a test's scan starts from nothing, whatever the tests before it scanned."""
    import sys
    app = sys.modules.get("app")
    if app is not None and hasattr(app, "scan_marks"):
        for name in ("scan_marks", "scan_looked", "scan_errors", "junk_looked", "valve_pending"):
            monkeypatch.setattr(app, name, {})
        monkeypatch.setattr(app, "junk_busy", set())
    yield


@pytest.fixture(autouse=True)
def _no_mail_store_unless_asked(monkeypatch):
    """The local mail store (v1.2) is off in a test unless the test opens one of its own: a body kept by one test
    must never be served to another."""
    import sys
    app = sys.modules.get("app")
    if app is not None and hasattr(app, "MAILSTORE"):
        monkeypatch.setattr(app, "MAILSTORE", False)
        monkeypatch.setattr(app, "STORE", None)
    yield


@pytest.fixture(autouse=True)
def _no_paragraph_translated_before(monkeypatch):
    """The side-by-side keeps verified paragraphs for the next version of a draft (v1.2): a test's draft starts with
    none, whatever the tests before it translated."""
    import sys
    app = sys.modules.get("app")
    if app is not None and hasattr(app, "paragraph_zh"):
        monkeypatch.setattr(app, "paragraph_zh", app.collections.OrderedDict())
    yield


@pytest.fixture(autouse=True)
def _no_lookups_from_tests(monkeypatch):
    """Finding a mailbox's servers (mailfind.py) asks DNS, the web and the servers themselves. Never from a test:
    here nothing is found, and a test that needs an answer sets its own."""
    import mailfind

    async def none(*args, **kwargs):
        return []

    async def no_file(*args, **kwargs):
        return None

    async def no_answer(*args, **kwargs):
        return False
    monkeypatch.setattr(mailfind, "nslookup_mx", none)
    monkeypatch.setattr(mailfind, "doh_mx", none)
    monkeypatch.setattr(mailfind, "fetch", no_file)
    monkeypatch.setattr(mailfind, "answers", no_answer)


@pytest.fixture(autouse=True)
def _no_butler_of_this_machine(monkeypatch):
    """A test never finds and runs a butler (I have ADHD Agent) cloned on the machine it runs on: the to-do tool is
    only ever the one a test names."""
    import butlerkeeper
    real = butlerkeeper.find
    # with a home folder given (a test's own temporary one) it looks; this machine's own home is never searched
    monkeypatch.setattr(butlerkeeper, "find", lambda home=None, app_dir=None: real(home, app_dir) if home else None)
    import sys
    app = sys.modules.get("app")
    if app is not None:
        monkeypatch.setattr(app, "todo_found", {"at": -1e9, "path": None})


@pytest.fixture(autouse=True)
def _reports_as_on_a_colleagues_machine(monkeypatch):
    """Automatic reports stay off on a CI runner and on a copy nobody used lately (autoreport.py). A test runs as a
    colleague's copy in daily use, wherever it runs, unless it says otherwise: CI and GITHUB_ACTIONS are taken out
    (child processes such as the installers inherit that) and the copy counts as used. Tests of those two rules put
    them back themselves (tests/test_autoreport.py keeps the real used_recently as REAL_USED_RECENTLY)."""
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    import autoreport
    monkeypatch.setattr(autoreport, "used_recently", lambda now=None: True)
