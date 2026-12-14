"""Model choice, and AI errors turned into something a marketing colleague can act on."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

import llm  # noqa: E402

LISTING = """openai/gpt-5.6-terra
codemaker/GPT-6.1-Sol
openai/gpt-6.1-sol
vendor/other-model-4
"""


def test_model_names_match_loosely_and_prefer_codemakers_own_provider():
    assert llm.match_models(LISTING, "gpt6.1 sol") == ["codemaker/GPT-6.1-Sol", "openai/gpt-6.1-sol"]
    assert llm.match_models(LISTING, "gpt-5.6-terra") == ["openai/gpt-5.6-terra"]
    assert llm.match_models(LISTING, "gpt-6.1") == []  # a prefix is a different model, never a match
    assert llm.match_models(LISTING, "other-model") == []
    noisy = "vendor/gpt-56-terra\n- openai/gpt-5.6-terra\nUsage: x/gpt-5.6-terra"
    assert llm.match_models(noisy, "gpt-5.6-terra") == []


def test_ordinary_errors_are_not_mistaken_for_a_logout():
    for raw in ("dialog input was empty", "catalog in use", "at cli.js:401:12", "the model parameter is invalid"):
        assert llm.explain(raw, "codemaker") == raw, raw


def test_an_old_codemaker_is_told_to_upgrade_it():
    msg = llm.explain("version 3.0 or newer is required", "codemaker")
    assert "CodeMaker" in msg and "codemaker upgrade" in msg and llm.unavailable(msg)


def test_other_errors_pass_through_unchanged():
    assert llm.explain("AI 没有按格式返回结果", "codemaker") == "AI 没有按格式返回结果"
    assert llm.explain("", "codemaker") == ""


def test_codemaker_runs_without_the_agent_flag_and_with_tools_off(tmp_path, monkeypatch):
    """CodeMaker 1.15.x crashes on `run --agent` ("No context found for instance"): the no-tools agent replaces
    the default one instead, and git inside CodeMaker may never pop up a login window."""
    import asyncio
    import json
    seen = {}

    class Proc:
        returncode = 0

        async def communicate(self, data):
            seen["stdin"] = data
            return b'{"type":"text","sessionID":"s1","part":{"text":"{\\"ok\\": \\"ok\\"}"}}\n', b""

        def kill(self):
            pass

    async def fake_exec(*args, cwd=None, env=None, **kw):
        seen["args"], seen["env"] = list(args), env
        seen["config"] = json.loads((Path(cwd) / "codemaker.json").read_text(encoding="utf-8"))
        return Proc()

    async def model_id(binary, model):
        return "codemaker/" + model

    monkeypatch.setattr(llm.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(llm, "codemaker_model_id", model_id)
    monkeypatch.setattr(llm.subprocess, "Popen", lambda args, **kw: seen.setdefault("forget", (args, kw)))
    schema = {"type": "object", "properties": {"ok": {"type": "string"}}, "required": ["ok"]}

    async def call():
        result = await llm._codemaker("cm.exe", "gpt-6.2-sol", "SYSTEM", "ping", schema, tmp_path, 30)
        # Nothing may be left running in the loop: asyncio.run cancelling a task that waits on a subprocess
        # hangs for good on Python 3.12 for Windows, which froze the installer's AI check.
        seen["left"] = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        return result
    out = asyncio.run(call())
    assert seen["left"] == []
    forget_args, forget_kw = seen["forget"]
    assert forget_args == ["cm.exe", "session", "delete", "s1"]
    assert forget_kw["stdout"] == llm.subprocess.DEVNULL and forget_kw["env"]["GCM_INTERACTIVE"] == "never"
    assert out == {"ok": "ok"} and seen["stdin"] == b"ping"
    assert "--agent" not in seen["args"] and "--pure" in seen["args"]
    cfg = seen["config"]
    assert cfg["default_agent"] == "build" and list(cfg["agent"]) == ["build"]
    build = cfg["agent"]["build"]
    assert build["prompt"].startswith("SYSTEM") and build["tools"] == {"*": False}
    assert build["permission"] == {"edit": "deny", "bash": "deny", "webfetch": "deny"}
    assert seen["env"]["GIT_TERMINAL_PROMPT"] == "0" and seen["env"]["GCM_INTERACTIVE"] == "never"
    assert "PATH" in seen["env"] or "Path" in seen["env"]


def test_old_codemaker_crash_says_to_upgrade():
    msg = llm.explain("Error: Unexpected error\nNo context found for instance", "codemaker")
    assert "codemaker upgrade" in msg


def test_old_codemaker_crash_with_a_stack_trace_after_it_still_says_to_upgrade(tmp_path, monkeypatch):
    import asyncio

    class Proc:
        returncode = 1

        async def communicate(self, data):
            return b"", b"Error: Unexpected error\nNo context found for instance\n    at runLoop (B:/~BUN/root/x.js:25:2045)\n"

        def kill(self):
            pass

    async def fake_exec(*args, **kw):
        return Proc()

    async def model_id(binary, model):
        return "codemaker/" + model

    monkeypatch.setattr(llm.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(llm, "codemaker_model_id", model_id)
    try:
        asyncio.run(llm._codemaker("cm.exe", "gpt-6.2-sol", "S", "ping", {"type": "object"}, tmp_path, 30))
    except llm.LLMError as e:
        assert "codemaker upgrade" in str(e)
    else:
        raise AssertionError("a crash must raise")


def _recording_exec(monkeypatch, help_out: bytes, run_out: bytes, run_fail_with_variant: bytes | None = None):
    """create_subprocess_exec that answers --help with help_out and a run with run_out; returns the argv list."""
    seen = []

    class Proc:
        returncode = 0

        def __init__(self, out):
            self.out = out

        async def communicate(self, data):
            return self.out, b""

        def kill(self):
            pass

    async def fake_exec(*args, cwd=None, env=None, **kw):
        seen.append(list(args))
        if "--help" in args:
            return Proc(help_out)
        if run_fail_with_variant is not None and "--variant" in args:
            return Proc(run_fail_with_variant)
        return Proc(run_out)
    monkeypatch.setattr(llm.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(llm, "_help", {})
    monkeypatch.setattr(llm, "_no_variant", set())
    return seen


SCHEMA_OK = {"type": "object", "properties": {"ok": {"type": "string"}}, "required": ["ok"]}
CM_OK = b'{"type":"text","sessionID":"s1","part":{"text":"{\\"ok\\": \\"ok\\"}"}}\n'


def test_codemaker_gets_a_variant_only_when_run_help_lists_it(tmp_path, monkeypatch):
    import asyncio
    monkeypatch.setattr(llm.subprocess, "Popen", lambda *a, **k: None)
    monkeypatch.setattr(llm, "_codemaker_ids", {"": "codemaker/gpt-6.2-sol"})
    s = llm.Settings(backend="codemaker", bins={"codemaker": __file__}, workdir=tmp_path)
    seen = _recording_exec(monkeypatch, b"  --variant  model variant", CM_OK)
    assert asyncio.run(llm.complete(s, "S", "x", SCHEMA_OK, "translate", 30, effort="low")) == {"ok": "ok"}
    run = [a for a in seen if a[1:2] == ["run"] and "--help" not in a][-1]
    assert run[run.index("--variant") + 1] == "low"
    seen = _recording_exec(monkeypatch, b"  --model  the model", CM_OK)  # a CodeMaker without variants
    asyncio.run(llm.complete(s, "S", "x", SCHEMA_OK, "translate", 30, effort="low"))
    assert all("--variant" not in a for a in seen)


def test_a_codemaker_model_without_that_variant_runs_again_without_it(tmp_path, monkeypatch):
    import asyncio
    monkeypatch.setattr(llm.subprocess, "Popen", lambda *a, **k: None)
    monkeypatch.setattr(llm, "_codemaker_ids", {"": "codemaker/gpt-6.2-sol"})
    s = llm.Settings(backend="codemaker", bins={"codemaker": __file__}, workdir=tmp_path)
    refusal = b'{"type":"error","error":{"message":"variant low is not available for this model"}}\n'
    seen = _recording_exec(monkeypatch, b"--variant", CM_OK, run_fail_with_variant=refusal)
    assert asyncio.run(llm.complete(s, "S", "x", SCHEMA_OK, "translate", 30, effort="low")) == {"ok": "ok"}
    runs = [a for a in seen if a[1:2] == ["run"] and "--help" not in a]
    assert ["--variant" in a for a in runs] == [True, False]
    asyncio.run(llm.complete(s, "S", "x", SCHEMA_OK, "translate", 30, effort="low"))
    assert "--variant" not in [a for a in seen if a[1:2] == ["run"] and "--help" not in a][-1]


def test_a_failed_help_probe_is_asked_again_and_simultaneous_calls_share_one(tmp_path, monkeypatch):
    import asyncio
    probes = []

    class Proc:
        returncode = 0

        def __init__(self, out):
            self.out = out

        async def communicate(self, data):
            await asyncio.sleep(0.01)
            return self.out, b""

        def kill(self):
            pass

    async def fake_exec(*args, **kw):
        probes.append(args)
        if len(probes) == 1:
            raise OSError("busy")
        return Proc(b"--effort")
    monkeypatch.setattr(llm.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(llm, "_help", {})
    monkeypatch.setattr(llm, "_help_locks", {})
    assert asyncio.run(llm.help_text("cli")) == ""  # failed: not remembered

    async def both():
        return await asyncio.gather(llm.help_text("cli"), llm.help_text("cli"))
    assert asyncio.run(both()) == ["--effort", "--effort"]
    assert len(probes) == 2


def test_a_codemaker_error_that_has_nothing_to_do_with_the_variant_still_comes_through(tmp_path, monkeypatch):
    """Tried once more without the variant; failing again, the CLI's own error (a logout) is what the caller gets,
    and the variant is not turned off for it."""
    import asyncio
    monkeypatch.setattr(llm.subprocess, "Popen", lambda *a, **k: None)
    monkeypatch.setattr(llm, "_codemaker_ids", {"": "codemaker/gpt-6.2-sol"})
    s = llm.Settings(backend="codemaker", bins={"codemaker": __file__}, workdir=tmp_path)
    logout = b'{"type":"error","error":{"message":"not logged in, run codemaker auth login"}}\n'
    seen = _recording_exec(monkeypatch, b"--variant", logout)
    with pytest.raises(llm.LLMUnavailable):
        asyncio.run(llm.complete(s, "S", "x", SCHEMA_OK, "translate", 30, effort="low"))
    runs = [a for a in seen if a[1:2] == ["run"] and "--help" not in a]
    assert ["--variant" in a for a in runs] == [True, False] and not llm._no_variant


def test_one_model_does_every_job_and_old_per_role_models_are_ignored():
    """1.3: translation and drafting use the same model; a pinned per-role model of an older settings.json (the
    installer pinned gpt-5.6-terra, which CodeMaker retired) no longer counts."""
    s = llm.Settings(backend="codemaker", models={"translate": "gpt-5.6-terra", "draft": "gpt-6.1-sol"})
    assert s.model == "" and set(s.models.values()) == {""}
    assert set(s.models) == set(llm.ALL_ROLES) and "ask" in llm.ALL_ROLES
    assert llm.Settings(backend="codemaker", model="gpt-6.2-sol").models["translate"] == "gpt-6.2-sol"
    assert llm.ROLES == ("translate", "draft")  # what the installer's AI check tries is unchanged


def test_the_newest_sol_model_is_picked():
    listing = ("vendor-x/gpt-6.1-terra\nopenai/gpt-6.2-sol\ncodemaker/gpt-6.2-sol\ncodemaker/gpt-6.10-sol\n"
               "codemaker/gpt-5.9-sol\nvendor/deepseek-flash\n")
    assert llm.newest_sol(listing) == "codemaker/gpt-6.10-sol"
    assert llm.newest_sol("openai/gpt-6.2-sol\ncodemaker/gpt-6.2-sol\n") == "codemaker/gpt-6.2-sol"
    assert llm.newest_sol("vendor/deepseek-flash\n") is None


def _models_exec(monkeypatch, listing: bytes, calls: list):
    class Proc:
        returncode = 0

        async def communicate(self, data):
            return listing, b""

        def kill(self):
            pass

    async def fake_exec(*args, **kw):
        calls.append(list(args))
        return Proc()
    monkeypatch.setattr(llm.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(llm, "_codemaker_ids", {})


def test_a_retired_or_missing_model_falls_back_instead_of_failing():
    """A named model that CodeMaker no longer lists is not an error: the newest sol model answers instead, and with
    no sol model at all the call goes without -m (CodeMaker's own default)."""
    import asyncio
    mp = pytest.MonkeyPatch()
    try:
        calls = []
        _models_exec(mp, b"codemaker/gpt-6.1-terra\ncodemaker/gpt-6.2-sol\n", calls)
        assert asyncio.run(llm.codemaker_model_id("cm", "gpt-5.6-terra")) == "codemaker/gpt-6.2-sol"
        assert asyncio.run(llm.codemaker_model_id("cm", "")) == "codemaker/gpt-6.2-sol"
        assert asyncio.run(llm.codemaker_model_id("cm", "gpt-6.1-terra")) == "codemaker/gpt-6.1-terra"
        assert asyncio.run(llm.codemaker_model_id("cm", "")) == "codemaker/gpt-6.2-sol" and len(calls) == 3  # cached
        _models_exec(mp, b"codemaker/deepseek-flash\n", calls)
        assert asyncio.run(llm.codemaker_model_id("cm", "")) == ""
        _models_exec(mp, b"", calls)  # an empty listing (a network hiccup) is used once and never remembered
        assert asyncio.run(llm.codemaker_model_id("cm", "")) == "" and llm._codemaker_ids == {}
    finally:
        mp.undo()


def test_no_model_flag_when_codemaker_lists_no_sol_model(tmp_path, monkeypatch):
    import asyncio
    monkeypatch.setattr(llm.subprocess, "Popen", lambda *a, **k: None)
    monkeypatch.setattr(llm, "_codemaker_ids", {"": ""})
    s = llm.Settings(backend="codemaker", bins={"codemaker": __file__}, workdir=tmp_path)
    seen = _recording_exec(monkeypatch, b"", CM_OK)
    assert asyncio.run(llm.complete(s, "S", "x", SCHEMA_OK, "ask", 30)) == {"ok": "ok"}
    run = [a for a in seen if a[1:2] == ["run"]][-1]
    assert "-m" not in run


def test_a_failed_call_looks_the_model_up_again(tmp_path, monkeypatch):
    """The model that answered yesterday may be retired today: after a failed call the next one asks
    `codemaker models` again instead of keeping the old id until a restart."""
    import asyncio
    monkeypatch.setattr(llm.subprocess, "Popen", lambda *a, **k: None)
    monkeypatch.setattr(llm, "_codemaker_ids", {"": "codemaker/gpt-6.1-sol"})
    s = llm.Settings(backend="codemaker", bins={"codemaker": __file__}, workdir=tmp_path)
    _recording_exec(monkeypatch, b"", b"")  # no text at all: what a retired model gave
    with pytest.raises(llm.LLMError, match="没有返回内容"):
        asyncio.run(llm.complete(s, "S", "x", SCHEMA_OK, "translate", 30))
    assert llm._codemaker_ids == {}


def test_an_unknown_backend_in_settings_is_reported_not_a_crash(tmp_path):
    import asyncio
    s = llm.Settings(backend="no-such-backend", workdir=tmp_path)
    assert s.backend == "codemaker" and s.unknown == "no-such-backend"
    with pytest.raises(llm.LLMUnavailable, match="no-such-backend"):
        asyncio.run(llm.complete(s, "S", "x", SCHEMA_OK, "translate", 30))
