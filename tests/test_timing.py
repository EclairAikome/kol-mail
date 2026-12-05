"""timing.py: how long the page's requests, the mail calls and the AI calls take. Only names, durations and counts
are kept; never a search word, an address, a subject or a mail's text."""

import json

import pytest

import timing


@pytest.fixture
def log_file(tmp_path, monkeypatch):
    path = tmp_path / "timing.jsonl"
    monkeypatch.setattr(timing, "LOG", path)
    return path


def lines(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


def test_a_record_holds_only_kind_name_duration_and_counts(log_file):
    timing.record("mail", "get_emails_content", 2.345, ok=True, n=3)
    [line] = lines(log_file)
    assert set(line) == {"at", "kind", "name", "ms", "ok", "n"}
    assert line["kind"] == "mail" and line["name"] == "get_emails_content" and line["ms"] == 2345 and line["n"] == 3


def test_a_name_that_could_carry_content_is_cut_to_a_plain_identifier(log_file):
    timing.record("http", "/api/search?q=secret deal", 0.1)
    [line] = lines(log_file)
    assert "secret" not in json.dumps(line)
    assert line["name"] == "/api/search"


def test_nothing_is_written_without_a_log_file(monkeypatch):
    monkeypatch.setattr(timing, "LOG", None)
    timing.record("mail", "x", 1.0)  # no error


def test_a_long_log_is_moved_aside(log_file, monkeypatch):
    monkeypatch.setattr(timing, "LOG_MAX", 200)
    for _ in range(10):
        timing.record("mail", "list_emails_metadata", 1.0)
    assert log_file.with_name("timing.1.jsonl").exists()
    assert len(lines(log_file)) < 10


def test_measure_records_failures_too(log_file):
    with pytest.raises(ValueError):
        with timing.measure("llm", "draft"):
            raise ValueError("boom")
    [line] = lines(log_file)
    assert line["ok"] is False and line["name"] == "draft"


def test_measure_works_around_awaits(log_file):
    import asyncio

    async def go():
        with timing.measure("mail", "get_email") as m:
            await asyncio.sleep(0.01)
            m.n = 2

    asyncio.run(go())
    [line] = lines(log_file)
    assert line["ms"] >= 5 and line["n"] == 2 and line["ok"] is True


def test_summary_gives_count_median_p90_and_max_per_name():
    rows = [{"kind": "http", "name": "/api/thread", "ms": ms, "ok": True} for ms in (100, 200, 300, 400, 1000)]
    rows.append({"kind": "http", "name": "/api/search", "ms": 50, "ok": False})
    out = {(r["kind"], r["name"]): r for r in timing.summary(rows)}
    thread = out[("http", "/api/thread")]
    assert thread["count"] == 5 and thread["median_ms"] == 300 and thread["max_ms"] == 1000
    assert thread["p90_ms"] == 1000
    assert out[("http", "/api/search")]["failed"] == 1


def test_summary_can_split_by_a_tag():
    rows = [{"kind": "http", "name": "/api/thread", "tag": "quick", "ms": 10, "ok": True},
            {"kind": "http", "name": "/api/thread", "ms": 900, "ok": True}]
    names = {r["name"] for r in timing.summary(rows)}
    assert names == {"/api/thread", "/api/thread quick"}


def test_the_pages_requests_are_timed_by_path_with_only_their_variant_flags(log_file, monkeypatch):
    """The page's API requests (not its static files) are timed; a search word never reaches the log."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import app
    from starlette.testclient import TestClient
    monkeypatch.setattr(timing, "LOG", log_file)  # importing app points it at data/
    monkeypatch.setattr(app, "LOGGED_OUT", False)

    async def known():  # the folder list would wait on a mail session no test starts
        return None
    monkeypatch.setattr(app, "folders_known", known)
    http = TestClient(app.app, base_url=f"http://127.0.0.1:{app.PORT}")
    head = {"X-KOL-Mail": "1"}
    http.get("/api/search?q=secretdeal&scope=local&quick=1", headers=head)
    http.get("/static/index.html")
    rows = lines(log_file)
    http_rows = [r for r in rows if r["kind"] == "http"]
    assert [r["name"] for r in http_rows] == ["/api/search"]
    assert http_rows[0]["tag"] == "quick=1_scope=local"
    assert "secret" not in log_file.read_text(encoding="utf-8")
