"""Medians and P90s from data/timing.jsonl (timing.py): how long the page's requests, the mail calls and the AI calls
took. Usage: python tools/timing_report.py [path to timing.jsonl] [--since 2026-12-05T10:00] [--kind http]"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402
import timing  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("path", nargs="?", default=str(config.DATA / "timing.jsonl"))
    ap.add_argument("--since", default="", help="only lines at or after this ISO time (a prefix is enough)")
    ap.add_argument("--kind", default="", help="http, mail, llm or step")
    args = ap.parse_args(argv)
    rows = [r for r in timing.read(Path(args.path), args.since) if not args.kind or r.get("kind") == args.kind]
    if not rows:
        print("没有计时记录")
        return 1
    print(f"{'类别':<6}{'名称':<48}{'次数':>6}{'失败':>6}{'中位(秒)':>10}{'P90(秒)':>10}{'最长(秒)':>10}")
    for s in timing.summary(rows):
        print(f"{s['kind']:<6}{s['name'][:47]:<48}{s['count']:>6}{s['failed']:>6}"
              f"{s['median_ms'] / 1000:>10.2f}{s['p90_ms'] / 1000:>10.2f}{s['max_ms'] / 1000:>10.2f}")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
