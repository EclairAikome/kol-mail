"""The to-do tool I have ADHD Agent ("管家") on this computer: finding it, keeping it up to date, checking it.

- Finding: when settings.json names no todo.command, a butler.py in one of a few fixed folders (管家 or
  I-have-ADHD-Agent in the home folder, Documents, Desktop, or beside KOL Mail's own folder) whose first lines say it
  is the butler's command line. It is run with KOL Mail's own Python, so nobody has to write a path to python.
- Updating, once a day: only a git copy whose origin is the public repository (a maintainer's copy, cloned from the
  private one, is never touched), only to a release tag (vX.Y.Z, never main), only when that tag is newer than the
  version the butler's own doctor reports, only by fast-forward. A conf.py changed by hand (the old install steps had
  the AI edit it; no version needs that any more) is put back first; any other changed file stops the update, and
  that is reported. After the update its doctor must answer with the new version, or the copy goes back to where it
  was.
- git runs with fixed arguments, no shell, no prompt for credentials.

Standard library only; nothing here raises: every step answers with a dict that says what happened."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

PUBLIC = "github.com/eclairaikome/i-have-adhd-agent"
MARK = "管家的命令行"
NAMES = ("管家", "I-have-ADHD-Agent")
TAG = re.compile(r"v(\d+)\.(\d+)\.(\d+)")
PUT_BACK = {"conf.py"}  # changed by hand under the old install steps, needed by no version since 0.2.3
GIT_FALLBACKS = ("/usr/bin/git", "/opt/homebrew/bin/git", "/usr/local/bin/git", r"C:\Program Files\Git\cmd\git.exe")


def places(home: Path | None = None, app_dir: Path | None = None) -> list[Path]:
    home = Path(home or Path.home())
    app_dir = Path(app_dir or Path(__file__).resolve().parent)
    roots = [home, home / "Documents", home / "Desktop", app_dir.parent]
    out = []
    for root in roots:
        for name in NAMES:
            p = root / name / "butler.py"
            if p not in out:
                out.append(p)
    return out


def is_butler(path: Path) -> bool:
    try:
        with open(path, encoding="utf-8") as f:
            return MARK in f.read(2000)
    except (OSError, UnicodeDecodeError):
        return False


def find(home: Path | None = None, app_dir: Path | None = None) -> Path | None:
    return next((p for p in places(home, app_dir) if p.is_file() and is_butler(p)), None)


def command(butler: Path) -> list[str]:
    return [sys.executable, str(butler)]


# ---------------------------------------------------------------- git

def git_binary() -> str | None:
    found = shutil.which("git")
    if found:
        return found
    return next((g for g in GIT_FALLBACKS if Path(g).is_file()), None)


def _env() -> dict:
    env = dict(os.environ)
    env.update({"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "LC_ALL": "C", "LANG": "C"})
    return env


def git(binary: str, folder: Path, *args: str, timeout: int = 60) -> tuple[int, str]:
    extra = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    try:
        r = subprocess.run([binary, "-C", str(folder), *args], capture_output=True, timeout=timeout, env=_env(),
                           stdin=subprocess.DEVNULL, **extra)
    except (OSError, subprocess.SubprocessError) as e:
        return 1, f"{type(e).__name__}: {e}"
    # only the end is trimmed: `status --porcelain` lines start with a meaningful space
    return r.returncode, (r.stdout or r.stderr or b"").decode("utf-8", "replace").rstrip()


def origin_of(binary: str, folder: Path) -> str:
    code, out = git(binary, folder, "config", "--get", "remote.origin.url")
    return out.strip() if code == 0 else ""


def is_public(url: str) -> bool:
    u = url.strip().lower().rstrip("/")
    u = u[:-4] if u.endswith(".git") else u
    return u in (f"https://{PUBLIC}", f"http://{PUBLIC}", f"git@{PUBLIC.replace('/', ':', 1)}", f"ssh://git@{PUBLIC}")


def is_public_copy(folder: Path, binary: str | None = None) -> bool:
    binary = binary or git_binary()
    return bool(binary) and (folder / ".git").exists() and is_public(origin_of(binary, folder))


def parse(tag: str) -> tuple[int, int, int] | None:
    m = TAG.fullmatch(tag.strip())
    return tuple(int(x) for x in m.groups()) if m else None


# ---------------------------------------------------------------- the butler's own doctor

def doctor(butler: Path, timeout: int = 60) -> dict:
    extra = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    try:
        r = subprocess.run([*command(butler), "doctor"], capture_output=True, timeout=timeout,
                           stdin=subprocess.DEVNULL, cwd=str(butler.parent), **extra)
        res = json.loads((r.stdout or b"").decode("utf-8", "replace") or "null")
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        return {"status": "error", "error": f"自检跑不起来：{type(e).__name__}"}
    if not isinstance(res, dict):
        return {"status": "error", "error": "自检的回答看不懂"}
    return res


# ---------------------------------------------------------------- the daily update

def update(butler: Path, current: str, binary: str | None = None) -> dict:
    """{"status": "skipped" | "same" | "updated" | "error", ...}. current: the version its doctor reported."""
    folder = butler.parent
    binary = binary or git_binary()
    if not binary:
        return {"status": "skipped", "why": "这台电脑上没有 git"}
    if not (folder / ".git").exists():
        return {"status": "skipped", "why": "不是 git 下载的副本"}
    if not is_public(origin_of(binary, folder)):
        return {"status": "skipped", "why": "不是从公开仓库下载的（维护者自己的副本）"}
    have = parse("v" + current.lstrip("v")) if current else None
    if have is None:
        return {"status": "error", "error": f"看不出现在是哪个版本（{current or '没有版本号'}）"}
    code, out = git(binary, folder, "fetch", "--tags", "--quiet", "origin", timeout=120)
    if code != 0:
        return {"status": "error", "error": f"取不到新版本：{out[-200:]}"}
    code, out = git(binary, folder, "tag", "--list", "v*")
    tags = sorted(((parse(t), t) for t in out.split()), key=lambda x: x[0] or (0, 0, 0))
    tags = [(v, t) for v, t in tags if v]
    if not tags or tags[-1][0] <= have:
        return {"status": "same", "version": current}
    new_v, new_tag = tags[-1]
    code, out = git(binary, folder, "status", "--porcelain", "--untracked-files=no")
    changed = [line[3:].strip().strip('"') for line in out.splitlines() if line.strip()] if code == 0 else []
    if code != 0:
        return {"status": "error", "error": f"看不了本地改动：{out[-200:]}"}
    others = [f for f in changed if f not in PUT_BACK]
    if others:
        return {"status": "error", "error": f"本地改过 {'、'.join(others[:5])}，自动更新到 {new_tag} 停了",
                "changed": changed}
    for f in changed:  # only conf.py: put back as released
        code, out = git(binary, folder, "checkout", "--", f)
        if code != 0:
            return {"status": "error", "error": f"放不回 {f}：{out[-200:]}"}
    code, old = git(binary, folder, "rev-parse", "HEAD")
    old = old.strip()
    if code != 0:
        return {"status": "error", "error": "认不出现在的提交"}
    code, out = git(binary, folder, "merge", "--ff-only", "--quiet", f"refs/tags/{new_tag}", timeout=120)
    if code != 0:
        return {"status": "error", "error": f"不能直接快进到 {new_tag}：{out[-200:]}"}
    checked = doctor(butler)
    if checked.get("version") != ".".join(map(str, new_v)):
        git(binary, folder, "reset", "--hard", "--quiet", old)
        return {"status": "error", "error": f"更新到 {new_tag} 后自检不对，已经退回原来的版本：{str(checked.get('error') or checked.get('version'))[:200]}"}
    return {"status": "updated", "from": current, "to": new_tag, "put_back": changed, "doctor": checked}
