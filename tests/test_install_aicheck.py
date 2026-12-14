"""The installer's AI check (the Python script inside install.ps1) must answer at once: in v0.3.1 its watchdog thread
kept every "version" check alive for 11 minutes, after which the installer read the watchdog's line and told the
colleague "CodeMaker not found"."""

import json
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def check_script(tmp_path, watchdog_seconds: int) -> Path:
    src = (ROOT / "install.ps1").read_text(encoding="utf-8-sig")
    code = re.search(r"\$aiCheckCode = @'\r?\n(.*?)\r?\n'@", src, re.S).group(1)
    code, n = re.subn(r"threading\.Timer\(660,", f"threading.Timer({watchdog_seconds},", code)
    assert n == 1, "the watchdog line moved: update this test"
    script = tmp_path / "aicheck.py"
    script.write_text(code, encoding="utf-8")
    return script


def test_version_check_returns_at_once_and_is_what_the_installer_reads(tmp_path):
    script = check_script(tmp_path, 30)
    started = time.monotonic()
    r = subprocess.run([sys.executable, "-I", str(script), str(ROOT), "codemaker", "version", ""],
                       capture_output=True, timeout=60)
    took = time.monotonic() - started
    lines = [l for l in r.stdout.decode("utf-8", "replace").splitlines() if l.strip().startswith("{")]
    assert took < 20, f"the check waited {took:.0f} s: something keeps the process alive"
    assert r.returncode == 0 and len(lines) == 1
    last = json.loads(lines[-1])  # Invoke-AiCheck reads the last line starting with "{"
    assert "binary" in last and last["errors"] == []


def test_the_watchdog_is_a_daemon_thread():
    src = (ROOT / "install.ps1").read_text(encoding="utf-8-sig")
    assert "_dog.daemon = True" in src
    assert re.search(r'print\(json\.dumps\(out\), flush=True\)\r?\n    os\._exit\(0\)', src)  # the version branch


# llm.py stand-ins for the two Settings signatures the check meets: the installer is always downloaded from main and
# may install an older app (a model per role) or a newer one (one model for every job).
STUB_LLM = '''
import json
from pathlib import Path

ROLES = ("translate", "draft")
LOG = Path(__file__).with_name("calls.jsonl")


class LLMError(Exception):
    pass


class LLMUnavailable(LLMError):
    pass


def log(**kw):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(kw) + "\\n")


{settings}


async def complete(settings, system_prompt, user_text, schema, role, timeout):
    log(call=role, model=settings.models[role])
    return {{"ok": "ok"}}
'''
OLD_SETTINGS = '''class Settings:
    def __init__(self, backend="codemaker", models=None, codemaker_bin="", workdir=None, **older):
        log(settings="old", backend=backend, models=models, codemaker_bin=codemaker_bin)
        self.models = {"translate": "gpt-old-t", "draft": "gpt-old-d", **(models or {})}

    def binary(self):
        return "cm-old"'''
NEW_SETTINGS = '''class Settings:
    def __init__(self, backend="codemaker", model="", bins=None, workdir=None, models=None):
        log(settings="new", backend=backend, model=model, bins=bins)
        self.model = model
        self.models = {role: model for role in ROLES + ("summary", "ask")}

    def binary(self):
        return "cm-new"'''


@pytest.mark.parametrize("kind", ["old", "new"])
def test_the_check_works_with_older_and_newer_apps(tmp_path, kind):
    app = tmp_path / "app"
    (app / "data").mkdir(parents=True)
    (app / "llm.py").write_text(STUB_LLM.format(settings=OLD_SETTINGS if kind == "old" else NEW_SETTINGS),
                                encoding="utf-8")
    (app / "data" / "settings.json").write_text(json.dumps({"llm": {
        "backend": "codemaker", "model": "gpt-6.2-sol", "codemaker_bin": "C:/cm/codemaker.exe"}}), encoding="utf-8")
    script = check_script(tmp_path, 30)
    r = subprocess.run([sys.executable, "-I", str(script), str(app), "codemaker", "smoke"], capture_output=True,
                       timeout=60)
    out = r.stdout.decode("utf-8", "replace")
    assert r.returncode == 0, out + r.stderr.decode("utf-8", "replace")
    answer = json.loads([l for l in out.splitlines() if l.startswith("{")][-1])
    assert answer["errors"] == []
    logged = [json.loads(l) for l in (app / "calls.jsonl").read_text(encoding="utf-8").splitlines()]
    if kind == "old":  # its own model per role, none pinned; the verified CodeMaker path from the settings
        assert logged[0] == {"settings": "old", "backend": "codemaker", "models": {},
                             "codemaker_bin": "C:/cm/codemaker.exe"}
        assert logged[1:] == [{"call": "translate", "model": "gpt-old-t"}, {"call": "draft", "model": "gpt-old-d"}]
        assert answer["binary"] == "cm-old" and answer["model"] == "gpt-old-t / gpt-old-d"
    else:  # one model for every job: one call, with the model settings.json names
        assert logged[0] == {"settings": "new", "backend": "codemaker", "model": "gpt-6.2-sol",
                             "bins": {"codemaker": "C:/cm/codemaker.exe"}}
        assert logged[1:] == [{"call": "translate", "model": "gpt-6.2-sol"}]
        assert answer["binary"] == "cm-new" and answer["model"] == "gpt-6.2-sol"
