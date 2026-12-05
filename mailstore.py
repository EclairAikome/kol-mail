"""The local mail store (v1.2): every mail body read, kept on disk in data/mailstore.sqlite3, so a conversation read
once opens without the server, the search finds words in the body, and the summaries have their material.

One row per (account, folder, UID): the headers, the plain text, a folded copy of everything searchable (fold) and,
for the newest WHOLE_KEEP mails, the whole mail as the reader shows it (compressed JSON with the HTML, the files by
index, the delivery details). The reader is given a whole row only while it is still the same mail: the caller
checks that the folder index still lists that UID with the same Message-ID (store.whole does the Message-ID and
the sanitizer version). A row with text alone feeds search, summaries and drafts, never the reader. Moved or deleted
mails leave the store when the folder index no longer has them (prune); an account logged out takes its rows along.

The database is a cache: when it is broken, it is renamed aside and started afresh (the mails are on the server).
Nothing from it is ever written to a log."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import unicodedata
import zlib
from pathlib import Path

WHOLE_KEEP = 3000     # newest whole mails kept per account; older rows keep their text only
TEXT_MAX = 200_000    # characters of a body kept (a longer one is cut)
SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    account TEXT NOT NULL, folder TEXT NOT NULL, uid TEXT NOT NULL,
    message_id TEXT, date TEXT, sender TEXT, recipients TEXT, subject TEXT,
    body TEXT, attachments TEXT, fold TEXT,
    whole BLOB, sanitizer INTEGER, stored_at REAL, seq INTEGER,
    PRIMARY KEY (account, folder, uid));
CREATE INDEX IF NOT EXISTS messages_mid ON messages (account, message_id);
CREATE TABLE IF NOT EXISTS summaries (
    account TEXT NOT NULL, person TEXT NOT NULL, data TEXT, covers TEXT, model TEXT,
    updated_at REAL, state TEXT,
    PRIMARY KEY (account, person));
"""


def fold(text: str) -> str:
    """What the search compares: case and width folded (ＡＢＣ = abc), accents kept."""
    return unicodedata.normalize("NFKC", text or "").casefold()


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.Lock()
        self.db = self._open()
        # The order the mails were stored in (the latest store of a mail counts). Not stored_at: time.time() ticks
        # only every ~15 ms on Windows before Python 3.13, so a batch stored at once would tie and "newest" would
        # be left to chance.
        self.seq = self.db.execute("SELECT coalesce(max(seq), 0) FROM messages").fetchone()[0]

    def _open(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(2):
            try:
                db = sqlite3.connect(self.path, check_same_thread=False, timeout=10)
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("PRAGMA synchronous=NORMAL")  # a cache: a crash may lose the last mails, never the file
                db.executescript(SCHEMA)
                if "seq" not in {r[1] for r in db.execute("PRAGMA table_info(messages)")}:
                    db.execute("ALTER TABLE messages ADD COLUMN seq INTEGER")  # a store made before it had one
                db.execute("SELECT count(*) FROM messages").fetchone()
                return db
            except sqlite3.DatabaseError:
                if attempt:
                    raise
                try:
                    db.close()
                except Exception:  # noqa: BLE001
                    pass
                # a cache: start again, the mails are on the server. One broken copy is kept (it holds mail text,
                # so not more), with its journal files, which must never be replayed onto the new database.
                for old in self.path.parent.glob(f"{self.path.stem}.broken*"):
                    old.unlink(missing_ok=True)
                broken = self.path.with_name(f"{self.path.stem}.broken{self.path.suffix}")
                self.path.replace(broken)
                for side in ("-wal", "-shm"):
                    journal = self.path.with_name(self.path.name + side)
                    if journal.exists():
                        journal.replace(broken.with_name(broken.name + side))
        raise sqlite3.DatabaseError("mail store")

    # ------------------------------------------------------------ writing

    def put(self, account: str, folder: str, msg: dict, sanitizer: int | None = None, whole: bool = True) -> None:
        """Keep one mail as read. whole: the reader's form is kept too (msg has "kolmail")."""
        uid = str(msg.get("email_id") or "")
        if not uid:
            return
        recipients = [str(r) for r in msg.get("recipients") or []]
        attachments = [str(a) for a in msg.get("attachments") or [] if isinstance(a, str)]
        body = str(msg.get("body") or "")[:TEXT_MAX]
        searchable = "\n".join([str(msg.get("sender") or ""), " ".join(recipients), str(msg.get("subject") or ""),
                                body, " ".join(attachments)])
        packed = zlib.compress(json.dumps(msg, ensure_ascii=False).encode("utf-8"), 6) \
            if whole and isinstance(msg.get("kolmail"), dict) else None
        with self.lock, self.db:
            self.seq += 1
            # a text-only read of the same mail (same Message-ID) keeps the whole form already stored
            self.db.execute(
                "INSERT INTO messages (account, folder, uid, message_id, date, sender, recipients, subject,"
                " body, attachments, fold, whole, sanitizer, stored_at, seq) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT (account, folder, uid) DO UPDATE SET message_id=excluded.message_id, date=excluded.date,"
                " sender=excluded.sender, recipients=excluded.recipients, subject=excluded.subject, body=excluded.body,"
                " attachments=excluded.attachments, fold=excluded.fold, stored_at=excluded.stored_at, seq=excluded.seq,"
                " whole=CASE WHEN excluded.whole IS NULL AND messages.message_id IS excluded.message_id"
                " THEN messages.whole ELSE excluded.whole END,"
                " sanitizer=CASE WHEN excluded.whole IS NULL AND messages.message_id IS excluded.message_id"
                " THEN messages.sanitizer ELSE excluded.sanitizer END",
                (account, folder, uid, msg.get("message_id"), str(msg.get("date") or ""), str(msg.get("sender") or ""),
                 json.dumps(recipients, ensure_ascii=False), str(msg.get("subject") or ""), body,
                 json.dumps(attachments, ensure_ascii=False), fold(searchable), packed,
                 sanitizer if packed is not None else None, time.time(), self.seq))

    def forget(self, account: str, folder: str, uids) -> None:
        with self.lock, self.db:
            self.db.executemany("DELETE FROM messages WHERE account=? AND folder=? AND uid=?",
                                [(account, folder, str(u)) for u in uids])

    def forget_account(self, account: str) -> None:
        with self.lock, self.db:
            self.db.execute("DELETE FROM messages WHERE account=?", (account,))
            self.db.execute("DELETE FROM summaries WHERE account=?", (account,))

    def prune(self, account: str, folder: str, keep: set[str]) -> int:
        """Rows of this folder the folder index no longer lists (moved or deleted on the server) go."""
        with self.lock:
            stored = {r[0] for r in self.db.execute("SELECT uid FROM messages WHERE account=? AND folder=?",
                                                    (account, folder))}
        gone = stored - {str(u) for u in keep}
        if gone:
            self.forget(account, folder, gone)
        return len(gone)

    def trim(self, account: str, keep: int = WHOLE_KEEP) -> None:
        """Only the newest `keep` whole mails stay whole; older rows keep their text."""
        with self.lock, self.db:
            self.db.execute(
                "UPDATE messages SET whole=NULL, sanitizer=NULL WHERE account=? AND whole IS NOT NULL AND rowid NOT IN"
                " (SELECT rowid FROM messages WHERE account=? AND whole IS NOT NULL"
                " ORDER BY seq DESC, stored_at DESC, rowid DESC LIMIT ?)",  # rows from before seq: by time, then rowid
                (account, account, keep))

    # ------------------------------------------------------------ reading

    def whole(self, account: str, folder: str, uid: str, message_id: str | None, sanitizer: int) -> dict | None:
        """The mail as the reader shows it, only if it is still that mail (same Message-ID) and its HTML was
        sanitized by the current rules; None otherwise (it is read again)."""
        with self.lock:
            row = self.db.execute("SELECT message_id, whole, sanitizer FROM messages WHERE account=? AND folder=? "
                                  "AND uid=?", (account, folder, str(uid))).fetchone()
        if row is None or row[1] is None or row[2] != sanitizer or not message_id or row[0] != message_id:
            return None
        try:
            return json.loads(zlib.decompress(row[1]).decode("utf-8"))
        except (zlib.error, ValueError):
            return None

    def text(self, account: str, folder: str, uid: str) -> dict | None:
        """The text of a stored mail (for search, summaries, drafts): never for the reader."""
        with self.lock:
            row = self.db.execute("SELECT message_id, date, sender, recipients, subject, body, attachments FROM messages"
                                  " WHERE account=? AND folder=? AND uid=?", (account, folder, str(uid))).fetchone()
        if row is None:
            return None
        return {"email_id": str(uid), "message_id": row[0], "date": row[1], "sender": row[2],
                "recipients": json.loads(row[3] or "[]"), "subject": row[4], "body": row[5] or "",
                "attachments": json.loads(row[6] or "[]")}

    def keys(self, account: str) -> set[tuple[str, str]]:
        with self.lock:
            return {(r[0], r[1]) for r in self.db.execute("SELECT folder, uid FROM messages WHERE account=?",
                                                          (account,))}

    def matching(self, account: str, needle: str) -> dict[tuple[str, str], str]:
        """{(folder, uid): body} of the stored mails whose folded text holds the folded needle (a plain substring
        test; searchmatch decides the hit). The needle is a bound parameter, never part of the SQL."""
        n = fold(needle)
        if not n:
            return {}
        with self.lock:
            rows = self.db.execute("SELECT folder, uid, body FROM messages WHERE account=? AND instr(fold, ?) > 0",
                                   (account, n)).fetchall()
        return {(r[0], r[1]): r[2] or "" for r in rows}

    def accounts(self) -> list[str]:
        with self.lock:
            return [r[0] for r in self.db.execute("SELECT DISTINCT account FROM messages")]

    def count(self, account: str) -> int:
        with self.lock:
            return self.db.execute("SELECT count(*) FROM messages WHERE account=?", (account,)).fetchone()[0]

    # ------------------------------------------------------------ summaries (phase 5)

    def summary(self, account: str, person: str) -> dict | None:
        with self.lock:
            row = self.db.execute("SELECT data, covers, model, updated_at, state FROM summaries WHERE account=? AND "
                                  "person=?", (account, person)).fetchone()
        if row is None:
            return None
        return {"data": json.loads(row[0] or "null"), "covers": json.loads(row[1] or "[]"), "model": row[2],
                "updated_at": row[3], "state": row[4]}

    def put_summary(self, account: str, person: str, data, covers: list, model: str, state: str = "ok") -> None:
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO summaries (account, person, data, covers, model, updated_at, state)"
                            " VALUES (?,?,?,?,?,?,?)", (account, person, json.dumps(data, ensure_ascii=False),
                                                         json.dumps(covers, ensure_ascii=False), model, time.time(),
                                                         state))

    def forget_summary(self, account: str, person: str) -> None:
        with self.lock, self.db:
            self.db.execute("DELETE FROM summaries WHERE account=? AND person=?", (account, person))
