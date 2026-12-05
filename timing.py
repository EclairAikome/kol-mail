"""How long things take: the page's requests, the mail calls and the AI calls, one JSON line each in data/timing.jsonl.

Only a kind ("http", "mail", "llm", "step"), a plain name (a path without its query, a tool or role name), the
duration in milliseconds, whether it worked and an optional count are written. Never a search word, an address, a
subject or any mail text: the last lines of the app's log can leave the machine with an error report (autoreport.py),
and this file is kept apart from that log anyway. tools/timing_report.py turns the file into medians and P90s.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import statistics
import time
from pathlib import Path

LOG: Path | None = None   # app.py sets data/timing.jsonl; None: nothing is written (tests, tools)
LOG_MAX = 5 * 1024 * 1024  # bytes; a longer log is moved to timing.1.jsonl and started again
KINDS = ("http", "mail", "llm", "step")
NAME = re.compile(r"[^A-Za-z0-9_./:-]")  # what a name may hold; a query or free text is cut off at the first other char
TAG = re.compile(r"[^A-Za-z0-9_./:=-]")  # a tag may also say key=value


def clean_name(name: str, allowed: re.Pattern = NAME) -> str:
    """The plain identifier at the start of name: '/api/search?q=…' is '/api/search'."""
    name = str(name or "")
    cut = allowed.search(name)
    return (name[:cut.start()] if cut else name)[:80] or "?"


def record(kind: str, name: str, seconds: float, ok: bool = True, n: int | None = None, tag: str = "") -> None:
    """One line of the log. Bookkeeping only: a failure here never fails what was measured."""
    if LOG is None:
        return
    line = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "kind": kind if kind in KINDS else "step",
            "name": clean_name(name), "ms": int(round(seconds * 1000)), "ok": bool(ok)}
    if n is not None:
        line["n"] = int(n)
    if tag:
        line["tag"] = clean_name(tag, TAG)
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > LOG_MAX:
            os.replace(LOG, LOG.with_name(LOG.stem + ".1" + LOG.suffix))
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")
    except OSError:
        pass


class _Measure:
    def __init__(self, kind: str, name: str, tag: str = ""):
        self.kind, self.name, self.tag = kind, name, tag
        self.n: int | None = None
        self.ok = True


@contextlib.contextmanager
def measure(kind: str, name: str, tag: str = ""):
    """with measure("mail", tool) as m: ... ; m.n = how many, m.tag = a variant; an exception counts as failed."""
    m = _Measure(kind, name, tag)
    start = time.perf_counter()
    try:
        yield m
    except BaseException:
        m.ok = False
        raise
    finally:
        record(m.kind, m.name, time.perf_counter() - start, ok=m.ok, n=m.n, tag=m.tag)


def _p90(values: list[int]) -> int:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(0.9 * (len(ordered) - 1))))]


def summary(rows) -> list[dict]:
    """Per kind and name (a tagged row counts under 'name tag'): count, failed, median, P90 and max in ms."""
    groups: dict[tuple[str, str], list[dict]] = {}
    for r in rows:
        name = r.get("name", "?") + (f" {r['tag']}" if r.get("tag") else "")
        groups.setdefault((r.get("kind", "?"), name), []).append(r)
    out = []
    for (kind, name), rs in sorted(groups.items()):
        ms = [int(r.get("ms", 0)) for r in rs]
        out.append({"kind": kind, "name": name, "count": len(rs), "failed": sum(1 for r in rs if not r.get("ok", True)),
                    "median_ms": int(statistics.median(ms)), "p90_ms": _p90(ms), "max_ms": max(ms)})
    return out


def read(path: Path, since: str = "") -> list[dict]:
    """The lines of a log (and of its moved-aside part), at or after `since` (an ISO time prefix) when given."""
    rows = []
    for p in (path.with_name(path.stem + ".1" + path.suffix), path):
        try:
            text = p.read_text(encoding="utf-8")
        except OSError:
            continue
        for line in text.splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict) and r.get("at", "") >= since:
                rows.append(r)
    return rows
