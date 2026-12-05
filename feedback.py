"""Anonymous feedback from the page's 反馈 button to the maintainer's POPO group, through a group robot webhook.

The webhook address comes from settings.json feedback.popo_webhook (the installer's -Feedback, or the 设置 page) or,
when none is set there, from feedback_address.json, which tools/publish.py writes into every release (never into the
dev repository's git). Feedback that cannot go out yet (no address, no network, POPO refusing) waits in an outbox on
this machine and goes out later, oldest first. Nothing identifying goes along: no name, no address, no machine name,
only the text and the app version."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

import httpx

MAX_CHARS = 2000
PER_HOUR = 5
SHIPPED_FILE = "feedback_address.json"  # written by tools/publish.py into the release
OUTBOX_MAX = 50       # waiting feedback kept on this machine, the newest
OUTBOX_DAYS = 30      # older waiting feedback is dropped
LATE_AFTER = 600      # feedback delivered this many seconds after it was written says so
URL = re.compile(r"https://[^\s\"'<>\\]{8,500}")  # no backslash: JSON would write it doubled
REFUSED_IN_A_ROW = 3  # this many refusals in one flush: the address itself is likely wrong, stop for now


def valid(url) -> bool:
    return isinstance(url, str) and bool(URL.fullmatch(url.strip()))


def shipped_address(app_dir: Path) -> str:
    """The address the release carries, or "" (none, unreadable, not an https link)."""
    try:
        data = json.loads((Path(app_dir) / SHIPPED_FILE).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return ""
    url = data.get("popo_webhook") if isinstance(data, dict) else ""
    return url.strip() if valid(url) else ""


def address(configured, app_dir: Path) -> tuple[str, str]:
    """(url, where it came from): settings.json first ("settings"), else the release's file ("release"); ("", "")."""
    if valid(configured):
        return str(configured).strip(), "settings"
    shipped = shipped_address(app_dir)
    return (shipped, "release") if shipped else ("", "")


class FeedbackError(Exception):
    """permanent: POPO answered and refused (HTTP 4xx, a non-zero errcode); trying the same text again soon will
    likely be refused again. Otherwise (no network, HTTP 5xx) the next try may work."""

    def __init__(self, text: str, permanent: bool = False):
        super().__init__(text)
        self.permanent = permanent


class Limiter:
    def __init__(self, per_hour: int = PER_HOUR):
        self.per_hour = per_hour
        self.sent: list[float] = []

    def allowed(self) -> bool:
        now = time.time()
        self.sent = [t for t in self.sent if now - t < 3600]
        return len(self.sent) < self.per_hour

    def record(self):
        self.sent.append(time.time())


def message(text: str, version: str, kind: str) -> str:
    return f"【KOL Mail 匿名反馈 · {kind}】\n{text.strip()}\n\n(版本 {version})"


async def send(webhook: str, text: str, body_key: str = "message", extra: dict | None = None) -> None:
    """POST {body_key: text, **extra} as JSON. POPO answers HTTP 200 with a JSON errcode/code field; anything else
    (or a non-zero code) is an error the page shows."""
    if not webhook.startswith("https://"):
        raise FeedbackError("反馈地址没有配置好，请联系维护者", permanent=True)
    payload = {body_key: text, **(extra or {})}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.post(webhook, json=payload)
    except httpx.HTTPError as e:
        raise FeedbackError(f"发不出去：{type(e).__name__}") from e
    if r.status_code != 200:
        raise FeedbackError(f"POPO 返回 HTTP {r.status_code}", permanent=400 <= r.status_code < 500)
    try:
        data = r.json()
    except ValueError:
        return
    code = data.get("errcode", data.get("code", 0)) if isinstance(data, dict) else 0
    if code not in (0, "0", 200, "200", None):
        raise FeedbackError(f"POPO 拒收：{json.dumps(data, ensure_ascii=False)[:150]}", permanent=True)


class Outbox:
    """Feedback not delivered yet, in a JSON file: [{"text", "at"}], oldest first. Written atomically; a broken file
    counts as empty (what it held is lost, the button keeps working)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.Lock()

    def _read(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [e for e in data if isinstance(e, dict) and isinstance(e.get("text"), str)
                and isinstance(e.get("at"), (int, float))] if isinstance(data, list) else []

    def _write(self, entries: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(entries, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)

    def entries(self, now: float | None = None) -> list[dict]:
        now = time.time() if now is None else now
        return [e for e in self._read() if now - e["at"] < OUTBOX_DAYS * 86400][-OUTBOX_MAX:]

    def pending(self) -> int:
        return len(self.entries())

    def add(self, text: str, at: float | None = None) -> None:
        at = time.time() if at is None else at
        with self.lock:
            self._write(self.entries(now=at) + [{"text": text, "at": at}])

    async def flush(self, sender, now: float | None = None) -> tuple[int, str]:
        """Hand the waiting feedback to sender(text), oldest first. A refused one (FeedbackError permanent) stays
        and the next is tried, so one text POPO will not take never holds up the rest (it leaves after OUTBOX_DAYS);
        REFUSED_IN_A_ROW refusals stop this flush (likely a wrong address). Any other failure (no network) stops it
        at once. Returns (how many went out, why something is still waiting or "")."""
        sent, refused, why = 0, 0, ""
        for entry in self.entries(now=time.time() if now is None else now):
            now_ = time.time() if now is None else now
            text = entry["text"]
            if now_ - entry["at"] > LATE_AFTER:
                text += time.strftime("\n（%m-%d %H:%M 写的，当时没发出去）", time.localtime(entry["at"]))
            try:
                await sender(text)
            except FeedbackError as e:
                why = str(e)
                if not e.permanent:
                    break
                refused += 1
                if refused >= REFUSED_IN_A_ROW:
                    break
                continue
            refused = 0
            with self.lock:  # only this one: something added meanwhile stays
                self._write([e for e in self.entries(now=now_) if e != entry])
            sent += 1
        return sent, why if self.entries(now=time.time() if now is None else now) else ""
