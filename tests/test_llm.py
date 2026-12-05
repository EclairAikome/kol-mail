"""Model choice per backend, and AI errors turned into something a marketing colleague can act on."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

import llm  # noqa: E402

LISTING = """openai/gpt-5.6-terra
codemaker/GPT-6.1-Sol
openai/gpt-6.1-sol
anthropic/claude-sonnet-4
"""


def test_codemaker_defaults_to_the_gpt_models():
    # summary (v1.2): Sonnet on Claude, the translate role's model on CodeMaker
    assert llm.Settings(backend="codemaker").models == {"translate": "gpt-5.6-terra", "draft": "gpt-6.1-sol",
                                                        "summary": "gpt-5.6-terra"}
    assert llm.Settings(backend="claude").models == {"translate": "claude-sonnet-5-5", "draft": "claude-opus-5-5",
                                                     "summary": "claude-sonnet-5-5"}


def test_model_names_match_loosely_and_prefer_codemakers_own_provider():
    assert llm.match_models(LISTING, "gpt6.1 sol") == ["codemaker/GPT-6.1-Sol", "openai/gpt-6.1-sol"]
    assert llm.match_models(LISTING, "gpt-5.6-terra") == ["openai/gpt-5.6-terra"]
    assert llm.match_models(LISTING, "gpt-6.1") == []  # a prefix is a different model, never a match
    assert llm.match_models(LISTING, "claude-opus-5-5") == []
    noisy = "anthropic/gpt-56-terra\n- openai/gpt-5.6-terra\nUsage: x/gpt-5.6-terra"
    assert llm.match_models(noisy, "gpt-5.6-terra") == []


def test_ordinary_errors_are_not_mistaken_for_a_logout():
    for raw in ("dialog input was empty", "catalog in use", "at cli.js:401:12", "the model parameter is invalid"):
        assert llm.explain(raw, "claude") == raw, raw


def test_an_old_codemaker_is_not_told_to_run_claude_update():
    msg = llm.explain("version 3.0 or newer is required", "codemaker")
    assert "CodeMaker" in msg and "claude update" not in msg


def test_logged_out_errors_say_how_to_log_in():
    msg = llm.explain("Failed to authenticate. API Error: 401 OAuth access token is invalid.", "claude")
    assert "claude" in msg and "/login" in msg and "401 OAuth" in msg
    assert llm.unavailable(msg)
    cm = llm.explain("Error: not logged in, run codemaker auth login", "codemaker")
    assert "codemaker auth login" in cm and llm.unavailable(cm)


def test_an_old_claude_code_is_told_to_update():
    raw = ("API Error: 400 Claude Code 2.1.152 does not support this model; version 2.1.280 or newer is required. "
           "Run 'claude update', or update the Claude desktop app, then try again.")
    msg = llm.explain(raw, "claude")
    assert msg.startswith("Claude Code 版本太旧") and "claude update" in msg
    assert llm.unavailable(msg)


def test_an_old_claude_code_counts_as_unavailable():
    import pytest
    with pytest.raises(llm.LLMUnavailable, match="版本太旧"):
        llm._fail("Claude Code 2.1.152 does not support this model; version 2.1.280 or newer is required.", "claude")
    with pytest.raises(llm.LLMError) as e:
        llm._fail("AI 没有按格式返回结果", "claude")
    assert not isinstance(e.value, llm.LLMUnavailable)


def test_a_spend_limit_says_to_raise_it_or_wait():
    # Claude Code on the owner's PC at 04:27 on 2026-10-28, while it drafted for the phone overnight
    raw = ("You've hit your monthly spend limit · raise it at https://claude.ai/settings/usage?from=cc_cli_limit_message"
           " · your session limit resets 7:10am (Asia/Singapore)")
    msg = llm.explain(raw, "claude")
    assert msg.startswith("AI 账号的用量到上限了") and raw in msg and "/login" not in msg
    assert llm.unavailable(msg)


def test_other_errors_pass_through_unchanged():
    assert llm.explain("AI 没有按格式返回结果", "claude") == "AI 没有按格式返回结果"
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
        result = await llm._codemaker("cm.exe", "gpt-5.6-terra", "SYSTEM", "ping", schema, tmp_path, 30)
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
        asyncio.run(llm._codemaker("cm.exe", "gpt-5.6-terra", "S", "ping", {"type": "object"}, tmp_path, 30))
    except llm.LLMError as e:
        assert "codemaker upgrade" in str(e)
    else:
        raise AssertionError("a crash must raise")


def _fake_claude(monkeypatch, out: bytes):
    class Proc:
        returncode = 0

        async def communicate(self, data):
            return out, b""

        def kill(self):
            pass

    async def fake_exec(*args, **kw):
        return Proc()

    monkeypatch.setattr(llm.asyncio, "create_subprocess_exec", fake_exec)


def test_every_call_is_timed_and_its_usage_line_says_how_long(tmp_path, monkeypatch):
    """Phase 0 of v1.2: each AI call's duration goes to timing.jsonl (kind, backend and role only) and to its
    llm_usage.jsonl line, so the drafting steps can be measured before and after."""
    import asyncio
    import json
    import timing
    monkeypatch.setattr(timing, "LOG", tmp_path / "timing.jsonl")
    monkeypatch.setattr(llm, "USAGE_LOG", tmp_path / "llm_usage.jsonl")
    answer = {"structured_output": {"ok": "secret text"}, "usage": {"input_tokens": 5, "output_tokens": 2}}
    _fake_claude(monkeypatch, json.dumps(answer).encode())
    settings = llm.Settings(backend="claude", claude_bin=__file__, workdir=tmp_path)
    schema = {"type": "object", "properties": {"ok": {"type": "string"}}, "required": ["ok"]}
    asyncio.run(llm.complete(settings, "S", "mail text", schema, "draft", 30, kind="draft"))
    [t] = [json.loads(x) for x in (tmp_path / "timing.jsonl").read_text(encoding="utf-8").splitlines()]
    assert t["kind"] == "llm" and t["name"] == "draft" and t["tag"] == "claude:draft" and t["ok"] is True
    assert "secret" not in json.dumps(t) and "mail" not in json.dumps(t)
    [u] = [json.loads(x) for x in (tmp_path / "llm_usage.jsonl").read_text(encoding="utf-8").splitlines()]
    assert isinstance(u["seconds"], float)


def test_a_failed_call_is_timed_as_failed(tmp_path, monkeypatch):
    import pytest
    import asyncio
    import json
    import timing
    monkeypatch.setattr(timing, "LOG", tmp_path / "timing.jsonl")
    _fake_claude(monkeypatch, b"not json")
    settings = llm.Settings(backend="claude", claude_bin=__file__, workdir=tmp_path)
    with pytest.raises(llm.LLMError):
        asyncio.run(llm.complete(settings, "S", "x", {"type": "object"}, "translate", 30, kind="translate"))
    [t] = [json.loads(x) for x in (tmp_path / "timing.jsonl").read_text(encoding="utf-8").splitlines()]
    assert t["ok"] is False and t["tag"] == "claude:translate"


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
CLAUDE_OK = b'{"structured_output": {"ok": "ok"}}'
CM_OK = b'{"type":"text","sessionID":"s1","part":{"text":"{\\"ok\\": \\"ok\\"}"}}\n'


def test_claude_gets_effort_only_when_its_help_lists_it(tmp_path, monkeypatch):
    import asyncio
    seen = _recording_exec(monkeypatch, b"  --effort <level>  Effort level", CLAUDE_OK)
    s = llm.Settings(backend="claude", claude_bin=__file__, workdir=tmp_path)
    asyncio.run(llm.complete(s, "S", "x", SCHEMA_OK, "summary", 30, effort="medium"))
    run = [a for a in seen if "--help" not in a][-1]
    assert run[run.index("--effort") + 1] == "medium" and run[run.index("--model") + 1] == "claude-sonnet-5-5"
    seen = _recording_exec(monkeypatch, b"usage: claude [options]", CLAUDE_OK)  # an older Claude Code
    asyncio.run(llm.complete(s, "S", "x", SCHEMA_OK, "summary", 30, effort="medium"))
    assert all("--effort" not in a for a in seen)
    seen = _recording_exec(monkeypatch, b"--effort", CLAUDE_OK)
    asyncio.run(llm.complete(s, "S", "x", SCHEMA_OK, "draft", 30))  # no effort asked: no --help either
    assert all("--help" not in a and "--effort" not in a for a in seen)


def test_codemaker_gets_a_variant_only_when_run_help_lists_it(tmp_path, monkeypatch):
    import asyncio
    monkeypatch.setattr(llm.subprocess, "Popen", lambda *a, **k: None)
    monkeypatch.setattr(llm, "_codemaker_ids", {"gpt-5.6-terra": "codemaker/gpt-5.6-terra"})
    s = llm.Settings(backend="codemaker", codemaker_bin=__file__, workdir=tmp_path)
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
    monkeypatch.setattr(llm, "_codemaker_ids", {"gpt-5.6-terra": "codemaker/gpt-5.6-terra"})
    s = llm.Settings(backend="codemaker", codemaker_bin=__file__, workdir=tmp_path)
    refusal = b'{"type":"error","error":{"message":"variant low is not available for this model"}}\n'
    seen = _recording_exec(monkeypatch, b"--variant", CM_OK, run_fail_with_variant=refusal)
    assert asyncio.run(llm.complete(s, "S", "x", SCHEMA_OK, "translate", 30, effort="low")) == {"ok": "ok"}
    runs = [a for a in seen if a[1:2] == ["run"] and "--help" not in a]
    assert ["--variant" in a for a in runs] == [True, False]
    asyncio.run(llm.complete(s, "S", "x", SCHEMA_OK, "translate", 30, effort="low"))
    assert "--variant" not in [a for a in seen if a[1:2] == ["run"] and "--help" not in a][-1]


def test_the_summary_role_needs_no_entry_in_an_older_settings_file():
    old = {"translate": "claude-sonnet-5-5", "draft": "claude-opus-5-5"}
    assert llm.Settings(backend="claude", models=old).models["summary"] == "claude-sonnet-5-5"
    cm = llm.Settings(backend="codemaker", models={"translate": "my-fast-model"})
    assert cm.models["summary"] == "my-fast-model"  # CodeMaker: the translate role's model
    assert llm.ROLES == ("translate", "draft")  # what the installer's AI check tries is unchanged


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
    assert asyncio.run(llm.help_text("claude")) == ""  # failed: not remembered

    async def both():
        return await asyncio.gather(llm.help_text("claude"), llm.help_text("claude"))
    assert asyncio.run(both()) == ["--effort", "--effort"]
    assert len(probes) == 2


def test_a_codemaker_error_that_has_nothing_to_do_with_the_variant_still_comes_through(tmp_path, monkeypatch):
    """Tried once more without the variant; failing again, the CLI's own error (a logout) is what the caller gets,
    and the variant is not turned off for it."""
    import asyncio
    monkeypatch.setattr(llm.subprocess, "Popen", lambda *a, **k: None)
    monkeypatch.setattr(llm, "_codemaker_ids", {"gpt-5.6-terra": "codemaker/gpt-5.6-terra"})
    s = llm.Settings(backend="codemaker", codemaker_bin=__file__, workdir=tmp_path)
    logout = b'{"type":"error","error":{"message":"not logged in, run codemaker auth login"}}\n'
    seen = _recording_exec(monkeypatch, b"--variant", logout)
    with pytest.raises(llm.LLMUnavailable):
        asyncio.run(llm.complete(s, "S", "x", SCHEMA_OK, "translate", 30, effort="low"))
    runs = [a for a in seen if a[1:2] == ["run"] and "--help" not in a]
    assert ["--variant" in a for a in runs] == [True, False] and not llm._no_variant
