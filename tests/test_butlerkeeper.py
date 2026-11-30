"""Finding the butler, bringing it up to its newest release, and checking it (butlerkeeper.py). The updates run against
real git repositories in a temporary folder: a local "origin" stands in for GitHub."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import butlerkeeper as bk  # noqa: E402

PUBLIC_URL = "https://github.com/EclairAikome/I-have-ADHD-Agent"
BUTLER = '''"""管家的命令行。所有输出都是一行 JSON。"""
import json, pathlib, sys
here = pathlib.Path(__file__).resolve().parent
version = (here / "version.txt").read_text(encoding="utf-8").strip()
if (here / "broken.txt").exists():
    sys.exit(3)
print(json.dumps({"status": "ok", "version": version, "problems": []}))
'''


def sh(*args, cwd=None):
    subprocess.run(args, cwd=cwd, check=True, capture_output=True)


def release(repo: Path, version: str, broken: bool = False):
    (repo / "version.txt").write_text(version, encoding="utf-8")
    if broken:
        (repo / "broken.txt").write_text("x", encoding="utf-8")
    sh("git", "add", "-A", cwd=repo)
    sh("git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", version, cwd=repo)
    sh("git", "tag", f"v{version}", cwd=repo)


@pytest.fixture
def copy(tmp_path, monkeypatch):
    """A colleague's clone of the butler at 0.2.4, its origin named as the public repository; fetch reads from a local
    stand-in instead of GitHub."""
    upstream = tmp_path / "upstream"
    upstream.mkdir()
    sh("git", "init", "-q", "-b", "main", cwd=upstream)
    (upstream / "butler.py").write_text(BUTLER, encoding="utf-8")
    (upstream / "conf.py").write_text("SETTING = 1\n", encoding="utf-8")
    (upstream / "review.py").write_text("RULE = 1\n", encoding="utf-8")
    release(upstream, "0.2.4")
    clone = tmp_path / "home" / "管家"
    clone.parent.mkdir()
    sh("git", "clone", "-q", str(upstream), str(clone))
    sh("git", "remote", "set-url", "origin", PUBLIC_URL, cwd=clone)
    real = bk.git

    def git(binary, folder, *args, timeout=60):
        if args and args[0] == "fetch":  # GitHub is never reached from a test
            return real(binary, folder, "fetch", "--tags", "--quiet", str(upstream), timeout=timeout)
        return real(binary, folder, *args, timeout=timeout)
    monkeypatch.setattr(bk, "git", git)
    return type("Copy", (), {"upstream": upstream, "clone": clone, "butler": clone / "butler.py"})


def head(repo: Path) -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()


def test_it_is_found_in_its_places_by_its_first_lines(tmp_path):
    home = tmp_path / "home"
    fake = home / "Documents" / "管家" / "butler.py"
    fake.parent.mkdir(parents=True)
    fake.write_text("print('not it')\n", encoding="utf-8")
    assert bk.find(home, tmp_path / "app") is None
    real = home / "I-have-ADHD-Agent" / "butler.py"
    real.parent.mkdir(parents=True)
    real.write_text(BUTLER, encoding="utf-8")
    assert bk.find(home, tmp_path / "app") == real
    beside = tmp_path / "管家" / "butler.py"  # next to KOL Mail's own folder (a developer's layout)
    assert beside in bk.places(home, tmp_path / "kol-mail")
    assert bk.command(real) == [sys.executable, str(real)]


def test_only_the_public_repository_counts():
    for url in (PUBLIC_URL, PUBLIC_URL + ".git", PUBLIC_URL.lower() + "/", "git@github.com:EclairAikome/I-have-ADHD-Agent.git"):
        assert bk.is_public(url), url
    for url in ("https://github.com/EclairAikome/I-have-ADHD-agent-dev.git", "https://github.com/evil/I-have-ADHD-Agent",
                "https://github.com/EclairAikome/I-have-ADHD-Agent.evil", ""):
        assert not bk.is_public(url), url


def test_nothing_to_do_when_it_is_already_the_newest(copy):
    assert bk.update(copy.butler, "0.2.4")["status"] == "same"


def test_a_newer_release_is_taken_by_fast_forward(copy):
    release(copy.upstream, "0.2.5")
    sh("git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "not released",
       cwd=copy.upstream)
    res = bk.update(copy.butler, "0.2.4")
    assert res["status"] == "updated" and res["to"] == "v0.2.5" and res["doctor"]["version"] == "0.2.5"
    tagged = subprocess.run(["git", "rev-parse", "v0.2.5^{commit}"], cwd=copy.upstream, capture_output=True,
                            text=True).stdout.strip()
    assert head(copy.clone) == tagged  # the release, never the unreleased commit after it


def test_a_conf_py_changed_by_the_old_install_steps_is_put_back(copy):
    release(copy.upstream, "0.2.5")
    (copy.clone / "conf.py").write_text("SETTING = 2  # edited by an AI\n", encoding="utf-8")
    res = bk.update(copy.butler, "0.2.4")
    assert res["status"] == "updated" and res["put_back"] == ["conf.py"]
    assert (copy.clone / "conf.py").read_text(encoding="utf-8") == "SETTING = 1\n"


def test_any_other_change_stops_the_update_and_says_which(copy):
    release(copy.upstream, "0.2.5")
    before = head(copy.clone)
    (copy.clone / "review.py").write_text("RULE = 2\n", encoding="utf-8")
    res = bk.update(copy.butler, "0.2.4")
    assert res["status"] == "error" and "review.py" in res["error"] and head(copy.clone) == before
    assert (copy.clone / "review.py").read_text(encoding="utf-8") == "RULE = 2\n"


def test_a_release_whose_check_fails_is_rolled_back(copy):
    release(copy.upstream, "0.2.5", broken=True)
    before = head(copy.clone)
    res = bk.update(copy.butler, "0.2.4")
    assert res["status"] == "error" and "退回" in res["error"] and head(copy.clone) == before


def test_a_maintainer_s_own_copy_is_never_touched(copy):
    sh("git", "remote", "set-url", "origin", "https://github.com/EclairAikome/I-have-ADHD-agent-dev.git", cwd=copy.clone)
    release(copy.upstream, "0.2.5")
    assert bk.update(copy.butler, "0.2.4")["status"] == "skipped"
    assert not bk.is_public_copy(copy.clone)


def test_doctor_answers_with_the_butler_s_own_words(copy):
    assert bk.doctor(copy.butler)["version"] == "0.2.4"
    (copy.clone / "broken.txt").write_text("x", encoding="utf-8")
    assert bk.doctor(copy.butler)["status"] == "error"
