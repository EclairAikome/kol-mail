"""Per-user settings. Everything that identifies a person, a mailbox or a machine lives in data/settings.json (never
in the code, never in git). The installer writes it; missing keys fall back to DEFAULTS. Edits apply after a restart.

Environment variables still override a few values for one-off runs (KOL_MAIL_PORT, KOL_LLM_BACKEND, ...).

Secrets are not kept in settings.json: the phone bot's token, the Google OAuth client secret and the feedback robot's
address live in the system's credential store (secretstore.py, SECRET_SETTINGS). load() puts them into the settings
it returns, so every reader still finds them in their usual place; settings.json keeps the key with "". A value found
there in plain text (an older version, an installer) is moved into the store at the app's start (migrate_secrets)."""

from __future__ import annotations

import contextlib
import copy
import json
import os
import time
from pathlib import Path

import secretstore

BASE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("KOL_MAIL_DATA", BASE / "data"))
SETTINGS_FILE = Path(os.environ.get("KOL_MAIL_SETTINGS", DATA / "settings.json"))
VERSION_FILE = BASE / "VERSION"

DEFAULTS = {
    "port": 8765,
    "utc_offset_hours": 8,
    "mail": {
        "account_name": "",          # the account name inside mcp-email-server
        "address": "",               # your own address, e.g. you@example.com
        "company_domain": "",        # e.g. @company.com: colleagues never get automatic replies
        "mcp_exe": "",               # mcp-email-server.exe
        "label": "",                 # what the page calls the primary mailbox (optional)
        "extra_accounts": [],        # further mailboxes added in the page: {"name", "address", "label"}
        "company_servers": {},       # {"domain", "imap_host", "smtp_host"} from the installer: the login screen
                                     # needs no server settings for an address on the company's domain
    },
    "google": {
        "client_id": "",             # a Google Cloud OAuth client of the "Desktop app" kind (set by the installer):
        "client_secret": "",         # lets a colleague link their own Google sheet as KOL总表
    },
    "identity": {
        "name": "",                  # how you sign, e.g. Alex
        "title": "Marketing Manager",
        "company": "",
        "signature": "",             # exact signature block appended to every reply
    },
    "paths": {
        "playbook": "",              # negotiation playbook (Markdown) the drafts follow
        "sheet_tool": "",            # kol-sheet\kol.py (optional)
        "sheet_python": "",          # a Python with pywin32 for the sheet tool
        "sheet_workbook": "",        # KOL总表.xlsx; empty = next to the sheet tool (the original single-user setup)
        "autoreply_record": "",      # Markdown log of automatic replies (optional)
        "telegram_mcp": "",          # chigwell/telegram-mcp checkout (optional)
    },
    "llm": {
        "backend": "codemaker",      # the AI command line (llm.py)
        "model": "",                 # one model for every job; empty = the newest GPT sol model CodeMaker lists
        "codemaker_bin": "",
    },
    "mobile": {
        "telegram_bot_token": "",    # from @BotFather; the bot only ever talks to owner_chat_id
        "owner_chat_id": 0,
    },
    "feedback": {
        "popo_webhook": "",          # anonymous feedback goes here (set by the installer, never in git)
        "body_key": "message",       # JSON field the robot reads the text from
    },
    "onboarding": {
        "done": False,               # the signature and own negotiation style were saved once in the page
    },
    "chats": {
        "hash_mail": False,          # true: after each daily copy of the private chats (私信备份), the ledger's
                                     # digest is mailed from the primary mailbox to itself
    },
    "update": {
        "repo": "",                  # owner/name on GitHub
        "enabled": True,
    },
    "todo": {
        "command": [],               # a to-do tool of your own, as a command line: ["python", "C:\\...\\tool.py"].
                                     # Empty: the butler (I have ADHD Agent) when it is cloned into one of
                                     # butlerkeeper.places, else no 待办 anywhere (see the 待办 section of app.py)
        "auto": False,               # true: look for the butler when "command" names nothing (off since 1.3)
        "auto_update": False,        # true: bring a public butler copy up to its newest release once a day
    },
}


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load() -> dict:
    try:
        raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(f"{SETTINGS_FILE} 顶层必须是一个对象")
    return _with_secrets(_merge(DEFAULTS, raw))


def save(settings: dict) -> None:
    """Atomic write; only used for values the app sets itself (e.g. the Telegram owner after pairing). The file
    keeps its permissions; a new one is readable by this user only (POSIX; on Windows it inherits the folder's)."""
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    mode = 0o600
    with contextlib.suppress(OSError):
        mode = SETTINGS_FILE.stat().st_mode & 0o777
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
    try:
        if os.name != "nt":
            os.fchmod(fd, mode)  # also when an old temp file was left with other permissions
        with os.fdopen(fd, "w", encoding="utf-8") as f:  # text mode: line endings as before (CRLF on Windows)
            f.write(json.dumps(settings, ensure_ascii=False, indent=2) + "\n")
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise
    os.replace(tmp, SETTINGS_FILE)


def update(path: list[str], value) -> dict:
    """Set one nested key in settings.json, keeping everything else as the user wrote it."""
    return update_many([(path, value)])


def update_many(changes: list[tuple[list[str], object]]) -> dict:
    """Several nested keys in one write, so a failure never leaves half of them (a new primary mailbox's name with
    the old one's address)."""
    try:
        raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raw = {}
    for path, value in changes:
        node = raw
        for key in path[:-1]:
            node = node.setdefault(key, {})
        node[path[-1]] = value
    save(raw)
    return _with_secrets(_merge(DEFAULTS, raw))


# ---------------------------------------------------------------- secrets (secretstore.py)

# (section, key) in settings.json -> the secret's name in the credential store
SECRET_SETTINGS = {
    ("mobile", "telegram_bot_token"): "telegram_bot_token",
    ("google", "client_secret"): "google_client_secret",
    ("feedback", "popo_webhook"): "feedback_webhook",
}
# Files that held a secret in plain text before 1.3, relative to the data folder -> the secret's name. Their readers
# (app.ext_token, googlegrid.credentials, tgsetup.Setup) read the store first and such a file only until it moved.
SECRET_FILES = {
    "ext_token": "ext_token",
    "sheet/google-sheets-token.json": "google_sheets_token",
    "telegram/.env": "telegram_session_env",
}
_secrets: dict[str, str] = {}  # name -> value, as read from or written to the store by this process
_unreadable: set[str] = set()  # names already logged as unreadable


def _log(*args):
    print(time.strftime("%H:%M:%S"), *args, flush=True)


def secret(name: str) -> str | None:
    """The secret from the credential store ("" when it holds none), or None when the store cannot be read (logged
    once; the caller then uses what it has in plain text). A value is read once per process: only this process (and
    an installer, before the app starts) writes them."""
    if name in _secrets:
        return _secrets[name]
    try:
        value = secretstore.get(name)
    except (secretstore.SecretStoreError, OSError) as e:
        if name not in _unreadable:
            _unreadable.add(name)
            _log("secret store unreadable for", name, type(e).__name__)
        return None
    _secrets[name] = value
    return value


def _with_secrets(settings: dict) -> dict:
    """The stored secrets put into the settings (in memory only); a key the store has nothing for keeps the value of
    settings.json, so one not moved yet (the store unavailable) still works."""
    for (section, key), name in SECRET_SETTINGS.items():
        if isinstance(settings.get(section), dict):
            value = secret(name)
            if value:
                settings[section][key] = value
    return settings


def set_secret(section: str, key: str, value: str) -> dict:
    """A writer's way to change one of SECRET_SETTINGS: into the credential store (verified), never into
    settings.json, whose plain-text copy (if any is left) is blanked. secretstore.SecretStoreError when the store
    cannot take it; nothing changes then. Returns the settings as load() would."""
    name = SECRET_SETTINGS[(section, key)]
    value = value or ""
    secretstore.put(name, value)
    _secrets[name] = value
    _unreadable.discard(name)
    if isinstance(S.get(section), dict):
        S[section][key] = value
    try:
        raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raw = {}
    if isinstance(raw, dict) and isinstance(raw.get(section), dict) and raw[section].get(key):
        return update_many([([section, key], "")])
    return load()


def migrate_secrets(data: Path | None = None, log=None) -> list[str]:
    """Move every secret still in plain text into the credential store, once, at the app's start. Idempotent.
    Each value is stored and read back (secretstore.put) before its plain-text copy is blanked (settings.json keeps
    the key with "") or its file deleted. A secret the store already holds is kept (the installers write the store
    before the app starts, while an older settings.json may still hold an older value): its plain-text copy is only
    blanked. When the store cannot be used, everything stays as it is and keeps working from the plain text; that is
    logged, never a value. Returns the names moved."""
    data = Path(data or DATA)
    log = log or _log
    moved: list[str] = []
    failed: set[str] = set()

    def store(name: str, value: str) -> bool:
        """True when the store holds the secret now (its own value, or this one stored and verified)."""
        _secrets.pop(name, None)  # read it fresh: tgsetup, gsheet and app.ext_token write the store directly
        have = secret(name)
        if have:
            return True
        if have is None:  # unreadable: logged by secret()
            return False
        try:
            secretstore.put(name, value)
        except (secretstore.SecretStoreError, OSError) as e:
            if name not in failed:
                failed.add(name)
                log("secret store refused", name, "- kept in plain text for now:", type(e).__name__)
            return False
        _secrets[name] = value
        _unreadable.discard(name)
        moved.append(name)
        return True

    # settings.json
    try:
        raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raw = {}
    blank = []
    for (section, key), name in SECRET_SETTINGS.items():
        part = raw.get(section) if isinstance(raw, dict) else None
        value = part.get(key) if isinstance(part, dict) else None
        if isinstance(value, str) and value.strip() and store(name, value.strip()):
            blank.append(([section, key], ""))
            if isinstance(S.get(section), dict):
                S[section][key] = _secrets[name]  # what the store holds is what is used from now on
    if blank:
        try:
            update_many(blank)
        except OSError as e:  # stored already; the next start blanks it
            log("settings.json could not be blanked:", type(e).__name__)

    # data/autoreport.json kept a copy of the feedback robot's address for the crash reporter (before 1.3)
    state = data / "autoreport.json"
    try:
        report_state = json.loads(state.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        report_state = None
    cfg = report_state.get("cfg") if isinstance(report_state, dict) else None
    if isinstance(cfg, dict) and "webhook" in cfg:
        old = str(cfg.get("webhook") or "").strip()
        if not old or store("feedback_webhook", old):
            report_state["cfg"] = {k: v for k, v in cfg.items() if k != "webhook"}
            try:
                tmp = state.with_suffix(".tmp")
                tmp.write_text(json.dumps(report_state), encoding="utf-8")
                os.replace(tmp, state)
            except OSError as e:
                log("autoreport.json could not be cleaned:", type(e).__name__)

    # files
    for rel, name in SECRET_FILES.items():
        path = data / rel
        try:
            text = path.read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            continue
        except (OSError, UnicodeDecodeError) as e:
            log("secret file unreadable:", rel, type(e).__name__)
            continue
        if text.strip() and not store(name, text.strip() if name == "ext_token" else text):
            continue
        try:
            path.unlink()
        except OSError as e:  # stored already; the next start deletes it
            log("secret file could not be deleted:", rel, type(e).__name__)
    if moved:
        log("secrets moved into the credential store:", ", ".join(moved))
    return moved


def version() -> str:
    try:
        return VERSION_FILE.read_text(encoding="utf-8").strip() or "0.0.0"
    except OSError:
        return "0.0.0"


S = load()
