"""The AI backend: one call shape (system prompt, untrusted user text, JSON schema) over a command-line agent.

- codemaker: CodeMaker CLI (an opencode fork), `codemaker run --format json` with an agent whose tools are all off.
             CodeMaker has no schema flag, so the schema goes into the system prompt and the JSON is parsed from the
             reply text. Models are named without their provider here; the full provider/model id is looked up in
             `codemaker models`.

One model does every job (translation, drafts, summaries, questions about a conversation). Unless settings.json
names one (llm.model), it is the newest GPT "sol" model `codemaker models` lists, looked up again after a failed call,
so a model the service retires never breaks the app; with no such model, CodeMaker's own default is used.

Other backends can be added as a module named aibackend_<name>.py next to this file that defines BACKEND (see
Backend below); none ships with the app.

The model sees text, plus the image or PDF files a caller passes (what a KOL sent, already checked by kol-mail),
and can only answer with text. A CLI may add its own context to the user turn (reminder blocks); answers are scrubbed
of those tags, and callers that show model text as a translation must still check it (see looks_chinese).
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from contextvars import ContextVar
from pathlib import Path

try:
    import timing
except ImportError:  # defensive: a copy of this file used on its own (a test of the installer's AI check)
    timing = None

ROLES = ("translate", "draft")  # the purposes install.ps1's AI check tries
# summary: the conversation summaries; ask: questions about one conversation. All roles use the same model now.
EXTRA_ROLES = ("summary", "ask")
ALL_ROLES = ROLES + EXTRA_ROLES
DEFAULT_BACKEND = "codemaker"
EFFORTS = ("low", "medium", "high")  # how hard a call may think; given only where the CLI takes it (supports_effort)
_codemaker_ids: dict[str, str] = {}  # wanted model ("" = the newest sol) -> provider/model ("" = the CLI's default)
UNAVAILABLE_MARKERS = ("log in", "login", "/login", "limit", "credit", "overloaded", "authenticat", "quota",
                       "登录", "额度", "版本太旧")
OLD_CLI = re.compile(r"or newer is required|No context found for instance", re.IGNORECASE)  # the second: old CodeMaker
LOGGED_OUT = re.compile(r"authenticat|API Error: 401|oauth (access )?token|not logged in|\blog ?in\b|/login\b|"
                        r"unauthori[sz]ed", re.IGNORECASE)
# CodeMaker may run git in the background (plugins, skill repositories): it must fail quietly, never pop up a
# Git Credential Manager window in front of a colleague.
NO_GIT_PROMPTS = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
QUOTA = re.compile(r"quota|credit|rate limit|usage limit|overloaded|额度", re.IGNORECASE)
SPEND_LIMIT = re.compile(r"spend limit|hit your (?:usage|session|daily|weekly|monthly) limit", re.IGNORECASE)
# Context a CLI may inject into the user turn. A model that copies its input (a lazy "translation") copies these too.
INJECTED_TAG = re.compile(r"<(system-reminder|ip_reminder|user-prompt-submit-hook|env|context)\b[^>]*>.*?</\1>\s*",
                          re.DOTALL | re.IGNORECASE)
INJECTED_OPEN = re.compile(r"</?(system-reminder|ip_reminder|user-prompt-submit-hook)\b[^>]*>", re.IGNORECASE)


# Where each call's token counts go, one JSON line per call (app.py sets it to data/llm_usage.jsonl); None: nowhere.
USAGE_LOG: Path | None = None
USAGE_LOG_MAX = 5 * 1024 * 1024  # bytes; a longer log is moved to llm_usage.1.jsonl and started again
CALL_STARTED: ContextVar[float | None] = ContextVar("llm_call_started", default=None)  # perf_counter at complete()


def codemaker_usage(t: dict) -> dict:
    """input, cache write, cache read and output tokens of an opencode step_finish {"tokens": {...}}."""
    t = t if isinstance(t, dict) else {}
    cache = t.get("cache") if isinstance(t.get("cache"), dict) else {}
    out = {"input_tokens": t.get("input"), "cache_creation_input_tokens": cache.get("write"),
           "cache_read_input_tokens": cache.get("read"), "output_tokens": t.get("output")}
    return {k: v for k, v in out.items() if isinstance(v, (int, float))}


def log_usage(kind: str, backend: str, model: str, counts: dict) -> None:
    """One line of data/llm_usage.jsonl: counts only, never text. Bookkeeping: a failure here never fails the call."""
    if USAGE_LOG is None or not counts:
        return
    try:
        USAGE_LOG.parent.mkdir(parents=True, exist_ok=True)
        if USAGE_LOG.exists() and USAGE_LOG.stat().st_size > USAGE_LOG_MAX:
            os.replace(USAGE_LOG, USAGE_LOG.with_name(USAGE_LOG.stem + ".1" + USAGE_LOG.suffix))
        line = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "kind": kind, "backend": backend, "model": model, **counts}
        started = CALL_STARTED.get()
        if started is not None:  # how long the whole call took, process start included
            line["seconds"] = round(time.perf_counter() - started, 2)
        with open(USAGE_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:
        pass


class LLMError(Exception):
    """This particular call failed (bad output, timeout)."""


class LLMUnavailable(LLMError):
    """The backend itself cannot run right now (missing, logged out, out of quota)."""


# ---------------------------------------------------------------- backends

class Backend:
    """What a command-line agent has to offer. CodeMaker is built in; aibackend_<name>.py modules may add others."""
    name = ""
    label = ""
    login_hint = ""   # what to do when the CLI is logged out
    old_hint = ""     # what to do when the CLI is too old

    def find(self, configured: str = "") -> str | None:
        raise NotImplementedError

    async def supports_effort(self, binary: str) -> bool:
        return False

    async def call(self, binary: str, model: str, system_prompt: str, user_text: str, schema: dict, workdir: Path,
                   timeout: int, files: list[Path], kind: str, effort: str | None) -> dict:
        raise NotImplementedError

    def forget_model(self) -> None:
        """A call failed: a model looked up for it is looked up again next time."""


class CodeMaker(Backend):
    name = "codemaker"
    label = "CodeMaker"
    login_hint = "CodeMaker 没登录或登录已过期：打开 PowerShell 运行 codemaker auth login，然后在页面上点“重新检测 AI”"
    old_hint = ("CodeMaker 版本太旧：打开 PowerShell 运行 codemaker upgrade，更新好后在页面上点“重新检测 AI”"
                "（不行就按公司指引重装 CodeMaker）")

    def find(self, configured: str = "") -> str | None:
        return find_codemaker(configured)

    async def supports_effort(self, binary: str) -> bool:
        """--variant on `run`, where this CodeMaker version has it."""
        return binary not in _no_variant and "--variant" in await help_text(binary, "run")

    async def call(self, binary, model, system_prompt, user_text, schema, workdir, timeout, files, kind, effort):
        return await _codemaker_effort(binary, model, system_prompt, user_text, schema, workdir, timeout, files,
                                       kind=kind, variant=effort)

    def forget_model(self) -> None:
        _codemaker_ids.clear()


BACKENDS: dict[str, Backend] = {"codemaker": CodeMaker()}
BACKEND_ERRORS: dict[str, str] = {}  # backend module -> why it could not be loaded


def load_backends() -> None:
    """Add the backends of any aibackend_<name>.py next to this file (each defines BACKEND, a Backend)."""
    for path in sorted(Path(__file__).resolve().parent.glob("aibackend_*.py")):
        try:
            module = importlib.import_module(path.stem)
        except Exception as e:  # noqa: BLE001  a broken extra module never stops the built-in backend
            BACKEND_ERRORS[path.stem] = f"{type(e).__name__}: {e}"[:300]
            continue
        backend = getattr(module, "BACKEND", None)
        if isinstance(backend, Backend) and backend.name:
            BACKENDS.setdefault(backend.name, backend)


load_backends()


# ---------------------------------------------------------------- settings

class Settings:
    """Which backend and model to use. Values come from the caller's config; the environment can override them.
    model: one model for every job; empty = the backend's own choice. bins: backend name -> its command line path.
    models (settings files before 1.3 had one model per role) is ignored: an old pinned model is how a retired
    model broke translation."""

    def __init__(self, backend: str = DEFAULT_BACKEND, model: str = "", bins: dict | None = None,
                 workdir: Path | None = None, models: dict | None = None):
        wanted = os.environ.get("KOL_LLM_BACKEND", backend) or DEFAULT_BACKEND
        self.unknown = "" if wanted in BACKENDS else wanted  # settings name a backend this copy does not have
        self.backend = wanted if wanted in BACKENDS else DEFAULT_BACKEND
        self.model = (os.environ.get("KOL_LLM_MODEL", model) or "").strip()
        self.bins = {k: str(v or "") for k, v in (bins or {}).items()}
        if os.environ.get("KOL_AI_BIN"):
            self.bins[self.backend] = os.environ["KOL_AI_BIN"]
        self.workdir = workdir or Path(tempfile.gettempdir()) / "kol-mail-llm"

    @property
    def models(self) -> dict:
        """Role -> model, for callers that show it ("" = chosen automatically)."""
        return {role: self.model for role in ALL_ROLES}

    def impl(self) -> Backend:
        return BACKENDS[self.backend]

    def binary(self) -> str | None:
        return self.impl().find(self.bins.get(self.backend, ""))

    def label(self) -> str:
        return self.impl().label

    def model_label(self) -> str:
        return self.model or "自动（最新模型）"


def find_codemaker(configured: str = "") -> str | None:
    if configured and Path(configured).exists():
        return configured
    on_path = shutil.which("codemaker")
    if on_path:
        return on_path
    if sys.platform == "darwin":  # the official install script puts it here and adds it to ~/.zshrc only
        default = Path.home() / ".codemaker" / "bin" / "codemaker"
        return str(default) if default.exists() else None
    default = Path(os.environ.get("USERPROFILE", "")) / ".codemaker" / "bin" / "codemaker.exe"
    return str(default) if default.exists() else None


# ---------------------------------------------------------------- output handling

def scrub(value):
    """Remove CLI-injected reminder blocks from every string in a model answer."""
    if isinstance(value, str):
        return INJECTED_OPEN.sub("", INJECTED_TAG.sub("", value))
    if isinstance(value, list):
        return [scrub(v) for v in value]
    if isinstance(value, dict):
        return {k: scrub(v) for k, v in value.items()}
    return value


def had_injection(value) -> bool:
    text = json.dumps(value, ensure_ascii=False)
    return bool(INJECTED_OPEN.search(text))


CJK = re.compile(r"[㐀-䶿一-鿿]")
LATIN_WORD = re.compile(r"[A-Za-zÀ-ÿĀ-žА-я]{2,}")


def looks_chinese(text: str) -> bool:
    """True when the text reads as Chinese: links, names and the signature may stay in Latin script, but most of
    the words must be Chinese. Guards against a 'translation' that is the original copied back."""
    plain = re.sub(r"https?://\S+|\S+@\S+", " ", text or "")
    han = len(CJK.findall(plain))
    words = len(LATIN_WORD.findall(plain))
    return han >= 4 and han >= words


def parse_json_text(text: str) -> dict:
    """The JSON object in a free-text answer: a bare object, one in a ``` fence, or the outermost {...}."""
    text = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    candidates = [fence.group(1)] if fence else []
    candidates.append(text)
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        candidates.append(text[start:end + 1])
    for c in candidates:
        try:
            obj = json.loads(c)
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj
    raise LLMError("AI 没有按格式返回结果")


def check_required(obj: dict, schema: dict) -> dict:
    missing = [k for k in schema.get("required", []) if k not in obj]
    if missing:
        raise LLMError(f"AI 返回结果缺少字段：{', '.join(missing)}")
    return obj


def unavailable(message: str) -> bool:
    low = message.lower()
    return any(m in low for m in UNAVAILABLE_MARKERS)


def explain(message: str, backend: str) -> str:
    """The CLI's error with what to do about it in front, for the errors a colleague can fix themselves."""
    if not message:
        return message
    impl = BACKENDS.get(backend, BACKENDS[DEFAULT_BACKEND])
    if OLD_CLI.search(message):
        hint = impl.old_hint
    elif LOGGED_OUT.search(message):
        hint = impl.login_hint
    elif SPEND_LIMIT.search(message):
        hint = "AI 账号的用量到上限了：在账号的用量设置里调高上限，或者等它重置（重置时间见原始信息）"
    elif QUOTA.search(message):
        hint = "AI 额度用完或服务繁忙，稍后再试"
    else:
        return message
    return f"{hint}（原始信息：{message}）"


MODEL_ID = re.compile(r"[\w.-]+/[\w.:-]+")
SOL = re.compile(r"gpt-?(\d+(?:\.\d+)*)-?sol", re.IGNORECASE)


def _key(model: str) -> str:
    return re.sub(r"[\s_-]", "", model.lower())


def _ids(listing: str) -> list[str]:
    """The bare provider/model ids of a `codemaker models` listing, CodeMaker's own provider first."""
    ids = [line.strip() for line in listing.splitlines() if MODEL_ID.fullmatch(line.strip())]
    return sorted(ids, key=lambda i: "codemaker" not in i.split("/", 1)[0])


def match_models(listing: str, model: str) -> list[str]:
    """provider/model ids from `codemaker models` whose model part is `model`, ignoring case, spaces, dashes and
    underscores ("gpt6.1 sol" finds "openai/gpt-6.1-sol", but "gpt-5.6" never "gpt-56"); CodeMaker's own provider
    first. Lines that are not a bare provider/model id are not ids."""
    want = _key(model)
    return [i for i in _ids(listing) if _key(i.rsplit("/", 1)[1]) == want]


def newest_sol(listing: str) -> str | None:
    """The newest GPT "sol" model of a `codemaker models` listing (gpt-6.2-sol over gpt-6.1-sol), CodeMaker's own
    provider first among equals; None when it lists none."""
    best, best_version = None, None
    for i in _ids(listing):
        m = SOL.fullmatch(i.rsplit("/", 1)[1])
        if not m:
            continue
        version = tuple(int(x) for x in m.group(1).split("."))
        if best_version is None or version > best_version:
            best, best_version = i, version
    return best


# ---------------------------------------------------------------- the call

def _fail(message: str, backend: str):
    """Raise the CLI's error, explained; LLMUnavailable when the backend itself cannot run (logged out, too old)."""
    explained = explain(message, backend)
    raise (LLMUnavailable if unavailable(explained) else LLMError)(explained)


FILE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
              ".webp": "image/webp", ".pdf": "application/pdf"}


def file_type(path: Path) -> str:
    """The media type of a file the model may be shown; ValueError for anything else."""
    kind = FILE_TYPES.get(Path(path).suffix.lower())
    if not kind:
        raise ValueError(f"AI 只能看图片和 PDF：{Path(path).name}")
    return kind


_help: dict[tuple[str, ...], str] = {}  # (binary, *subcommand) -> its --help text, asked once per run of the app
_help_locks: dict[tuple[str, ...], asyncio.Lock] = {}
_no_variant: set[str] = set()          # CodeMaker binaries that refused --variant once


async def help_text(binary: str, *sub: str) -> str:
    """The CLI's own --help (asked once, then remembered; calls at the same moment share one probe): what it takes
    is read from there, never guessed from an error, since an error can look like a logout and stop the
    translations (LLMUnavailable). A probe that failed is not remembered: the next call asks again."""
    key = (binary, *sub)
    async with _help_locks.setdefault(key, asyncio.Lock()):
        if key not in _help:
            try:
                proc = await asyncio.create_subprocess_exec(binary, *sub, "--help", stdin=asyncio.subprocess.DEVNULL,
                                                            env={**os.environ, **NO_GIT_PROMPTS},
                                                            stdout=asyncio.subprocess.PIPE,
                                                            stderr=asyncio.subprocess.PIPE)
                out, err = await _communicate(proc, None, 60, "help")
            except (OSError, LLMError):
                return ""
            _help[key] = (out + err).decode("utf-8", "replace")
    return _help[key]


async def supports_effort(backend: str, binary: str) -> bool:
    return await BACKENDS[backend].supports_effort(binary)


async def complete(settings: Settings, system_prompt: str, user_text: str, schema: dict, role: str,
                   timeout: int, files: list[Path] | None = None, kind: str = "other",
                   effort: str | None = None) -> dict:
    """Run one call and return the JSON object the schema describes, scrubbed of injected reminder blocks.
    role: what the call is for (ALL_ROLES), in timings. files: images or PDFs shown to the model along with
    user_text. kind: what the call is for, in the usage log. effort: low, medium or high, for a CLI that takes it;
    otherwise the model's own default (nothing passed)."""
    if role not in ALL_ROLES:
        raise ValueError(role)
    if effort is not None and effort not in EFFORTS:
        raise ValueError(effort)
    files = [Path(f) for f in files or []]
    for f in files:
        file_type(f)
    if settings.unknown:
        why = BACKEND_ERRORS.get(f"aibackend_{settings.unknown}")
        raise LLMUnavailable(f"这个版本不支持 settings.json 里的 AI 后端 {settings.unknown}，请改成 {DEFAULT_BACKEND}"
                             + (f"（加载失败：{why}）" if why else ""))
    impl = settings.impl()
    binary = settings.binary()
    if not binary:
        raise LLMUnavailable(f"找不到 {settings.label()} 命令行")
    settings.workdir.mkdir(parents=True, exist_ok=True)
    token = CALL_STARTED.set(time.perf_counter())
    try:
        if effort and not await impl.supports_effort(binary):
            effort = None
        tag = f"{settings.backend}:{role}" + (f":{effort}" if effort else "")
        with timing.measure("llm", kind, tag=tag) if timing else contextlib.nullcontext():
            try:
                result = await impl.call(binary, settings.model, system_prompt, user_text, schema, settings.workdir,
                                         timeout, files, kind, effort)
            except LLMError:
                impl.forget_model()
                raise
            return check_required(scrub(result), schema)
    finally:
        CALL_STARTED.reset(token)


async def _communicate(proc, data: bytes | None, timeout: int, label: str) -> tuple[bytes, bytes]:
    try:
        return await asyncio.wait_for(proc.communicate(data), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        raise LLMError(f"{label} 超过 {timeout} 秒没有返回")
    except asyncio.CancelledError:
        proc.kill()
        raise


CODEMAKER_FORMAT = """

Answer with exactly one JSON object and nothing else (no prose, no code fence). It must follow this JSON Schema:
{schema}
"""


async def codemaker_model_id(binary: str, model: str) -> str:
    """CodeMaker wants provider/model. A name that already has a provider is used as it is. Otherwise `codemaker
    models` is asked (once, until a call fails): a named model that is listed, else the newest GPT sol model, else ""
    (no -m: CodeMaker's own default). A named model that is gone is never an error: retired models must not stop
    the translations."""
    if "/" in model:
        return model
    if model in _codemaker_ids:
        return _codemaker_ids[model]
    proc = await asyncio.create_subprocess_exec(binary, "models", stdin=asyncio.subprocess.DEVNULL,
                                                env={**os.environ, **NO_GIT_PROMPTS},
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    # None, not b"": stdin is not a pipe, and Python 3.11 writes even empty input to it ("'NoneType' object has no
    # attribute 'write'"), so this lookup, and with it every CodeMaker call, failed on 3.11
    out, err = await _communicate(proc, None, 120, "CodeMaker")
    listing = out.decode("utf-8", "replace")
    if not _ids(listing):  # nothing listed (a network hiccup): this call goes without -m, nothing is remembered
        msg = (err or b"").decode("utf-8", "replace").strip()[-200:]
        if unavailable(msg):
            raise LLMUnavailable(explain(msg, "codemaker"))
        return ""
    found = (match_models(listing, model) if model else []) or [newest_sol(listing) or ""]
    _codemaker_ids[model] = found[0]
    return found[0]


async def _codemaker_effort(binary: str, model: str, system_prompt: str, user_text: str, schema: dict,
                            workdir: Path, timeout: int, files: list[Path] | None = None, kind: str = "other",
                            variant: str | None = None) -> dict:
    """_codemaker with a reasoning variant. Whether a model has that variant, --help cannot say, and what a real
    CodeMaker answers when it has not is not known here: so a call with a variant that fails in any way runs once
    more without it, before its error can count as "the AI is unavailable". When that second run works, the variant
    was the trouble, and this CodeMaker gets none from here on; when it fails too, its own error is raised."""
    if not variant:
        return await _codemaker(binary, model, system_prompt, user_text, schema, workdir, timeout, files, kind=kind)
    try:
        return await _codemaker(binary, model, system_prompt, user_text, schema, workdir, timeout, files, kind=kind,
                                variant=variant)
    except LLMError:
        result = await _codemaker(binary, model, system_prompt, user_text, schema, workdir, timeout, files, kind=kind)
        _no_variant.add(binary)
        return result


async def _codemaker(binary: str, model: str, system_prompt: str, user_text: str, schema: dict, workdir: Path,
                     timeout: int, files: list[Path] | None = None, kind: str = "other",
                     variant: str | None = None) -> dict:
    model = await codemaker_model_id(binary, model)
    # The agent (system prompt, no tools) is defined in a codemaker.json of a fresh folder per call, so parallel
    # calls never share a prompt and nothing is left in a project folder. It replaces the default agent "build"
    # instead of being picked with --agent: CodeMaker before 0.4 (1.15.x) crashes on run --agent with
    # "No context found for instance", and colleagues do not always update CodeMaker.
    run_dir = workdir / f"cm-{secrets.token_hex(6)}"
    run_dir.mkdir(parents=True)
    agent = {
        "$schema": "https://opencode.ai/config.json",
        "default_agent": "build",  # even when the colleague's own config names another default
        "agent": {"build": {
            "mode": "primary",
            "description": "kol-mail text task, no tools",
            "prompt": system_prompt + CODEMAKER_FORMAT.format(schema=json.dumps(schema, ensure_ascii=False)),
            "tools": {"*": False},
            "permission": {"edit": "deny", "bash": "deny", "webfetch": "deny"},
        }},
    }
    (run_dir / "codemaker.json").write_text(json.dumps(agent, ensure_ascii=False), encoding="utf-8")
    session_id = None
    try:
        proc = await asyncio.create_subprocess_exec(
            binary, "run", "--pure", *(["-m", model] if model else []), *(["--variant", variant] if variant else []),
            "--format", "json", "--dir", str(run_dir),
            # --file=PATH, never "--file PATH": the option takes several values and would swallow a message.
            *[f"--file={Path(f).resolve()}" for f in files or []],
            cwd=str(run_dir), env={**os.environ, **NO_GIT_PROMPTS},
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        out, err = await _communicate(proc, user_text.encode("utf-8"), timeout, "CodeMaker")
        texts, errors = [], []
        for line in out.decode("utf-8", "replace").splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            session_id = session_id or event.get("sessionID")
            if event.get("type") == "text":
                texts.append(str((event.get("part") or {}).get("text") or ""))
            elif event.get("type") == "error":
                errors.append(json.dumps(event.get("error"), ensure_ascii=False))
            elif event.get("type") == "step_finish":
                tokens = (event.get("part") or {}).get("tokens")
                if isinstance(tokens, dict):
                    log_usage(kind, "codemaker", model or "default", codemaker_usage(tokens))
        if errors:
            _fail(f"CodeMaker 调用失败：{errors[0][:300]}", "codemaker")
        if not texts:
            detail = (err or b"").decode("utf-8", "replace").strip().splitlines()
            known = [line for line in detail if OLD_CLI.search(line)]  # a crash may end with a stack frame
            _fail((known or detail)[-1][:300] if detail else "CodeMaker 没有返回内容", "codemaker")
        return parse_json_text(texts[-1])
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)
        if session_id:  # CodeMaker keeps every session locally; mail text should not pile up there
            _forget(binary, session_id)


def _forget(binary: str, session_id: str):
    """Delete the session in a process of its own, never as a task of the event loop: the installer's AI check
    ends its asyncio.run right after the call, and cancelling a task that is starting or waiting for a subprocess
    hangs asyncio.run for good on Python 3.12 for Windows (seen on a colleague's PC)."""
    try:
        subprocess.Popen([binary, "session", "delete", session_id], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={**os.environ, **NO_GIT_PROMPTS},
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError:  # housekeeping only
        pass
