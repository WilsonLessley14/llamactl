"""Every decision llamactl makes, as pure functions. No I/O in this module."""

import json
import re
import tomllib
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

HOST = "127.0.0.1"
PORT = 8080
BASE_URL = f"http://{HOST}:{PORT}"
DEFAULT_PROFILE = "default"
# mlx_lm.server only serves its own model under this name; llama-server takes any.
MODEL_ID = "default_model"

# Engine name -> server program.
ENGINES = {"llama.cpp": "llama-server", "mlx": "mlx_lm.server"}

# Flags llamactl sets itself; a profile setting them would break start/status.
RESERVED_FLAGS = frozenset({"model", "host", "port", "metrics", "slots", "path"})

type FlagValue = bool | int | float | str


class LlamactlError(Exception):
    """A problem to show the user as one line, without a traceback."""


@dataclass(frozen=True)
class Profile:
    name: str
    model: str
    flags: dict[str, FlagValue]
    engine: str = "llama.cpp"


@dataclass(frozen=True)
class RemoteFile:
    size: int | None
    sha256: str | None


def check_name(kind: str, name: str) -> str:
    """Names become file names, so they must not be able to leave their folder."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name):
        raise LlamactlError(f"invalid {kind} name: {name!r}")
    return name


def parse_profile(name: str, text: str) -> Profile:
    def fail(why: str) -> LlamactlError:
        return LlamactlError(f"profile '{name}': {why}")

    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise fail(str(e)) from e
    if unknown := sorted(data.keys() - {"engine", "model", "flags"}):
        raise fail(f"unknown keys: {', '.join(unknown)} (server flags go under [flags])")

    model = data.get("model")
    if not isinstance(model, str):
        raise fail("'model' must be set to a model name")
    check_name("model", model)

    engine = data.get("engine", "llama.cpp")
    if engine not in ENGINES:
        raise fail(f"'engine' must be one of: {', '.join(ENGINES)}")

    flags = data.get("flags", {})
    if not isinstance(flags, dict):
        raise fail("'flags' must be a table")
    for flag, value in flags.items():
        if not re.fullmatch(r"[a-z][a-z0-9-]+", flag):
            raise fail(f"flag '{flag}' must be a long server flag without dashes in front")
        if flag in RESERVED_FLAGS:
            raise fail(f"flag '{flag}' is set by llamactl")
        if not isinstance(value, (bool, int, float, str)):
            raise fail(f"flag '{flag}' must be a string, number or boolean")
    return Profile(name, model, flags, engine)


def render_flags(flags: dict[str, FlagValue]) -> list[str]:
    args: list[str] = []
    for flag, value in flags.items():
        if value is True:
            args.append(f"--{flag}")
        elif value is False:
            args.append(f"--no-{flag}")
        else:
            args += [f"--{flag}", str(value)]
    return args


def server_args(profile: Profile, model_path: str, dashboard: str) -> list[str]:
    """Arguments for the profile's server, without the program itself."""
    if profile.engine == "mlx":
        address = ["--host", HOST, "--port", str(PORT)]
        return ["--model", model_path, *address, *render_flags(profile.flags)]
    return [
        "--model", model_path,
        "--host", HOST,
        "--port", str(PORT),
        "--metrics",
        "--slots",
        "--path", dashboard,
        *render_flags(profile.flags),
    ]  # fmt: skip


def context_window(flags: dict[str, FlagValue]) -> int | None:
    """Largest context one request can use, or None if the model decides."""
    ctx, parallel = flags.get("ctx-size"), flags.get("parallel", 1)
    if not isinstance(ctx, int) or ctx <= 0:
        return None
    if isinstance(parallel, int) and parallel > 1 and flags.get("kv-unified") is not True:
        return ctx // parallel
    return ctx


def model_name_from_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise LlamactlError(f"not an http(s) URL: {url}")
    filename = unquote(parts.path).rsplit("/", 1)[-1]
    if "/blob/" in parts.path:
        raise LlamactlError("that is a web page link; use the /resolve/ link instead of /blob/")
    if not filename.endswith(".gguf"):
        raise LlamactlError(f"URL does not end in a .gguf file: {url}")
    name = filename.removesuffix(".gguf")
    if re.search(r"-\d{5}-of-\d{5}$", name):
        raise LlamactlError("models split over several files are not supported")
    return check_name("model", name)


def is_hf_repo(source: str) -> bool:
    return re.fullmatch(r"[A-Za-z0-9][\w.-]*/[A-Za-z0-9][\w.-]*", source) is not None


def parse_remote_file(headers: str) -> RemoteFile:
    """Hugging Face sends the real file's size and SHA-256 on its redirect."""
    size = re.search(r"^x-linked-size:\s*(\d+)\s*$", headers, re.IGNORECASE | re.MULTILINE)
    sha = re.search(
        r'^x-linked-etag:\s*"?([0-9a-f]{64})"?\s*$', headers, re.IGNORECASE | re.MULTILINE
    )
    return RemoteFile(int(size[1]) if size else None, sha[1].lower() if sha else None)


def check_disk_space(needed: int, free: int) -> None:
    if needed > free:
        raise LlamactlError(f"not enough disk space: need {gb(needed)}, have {gb(free)}")


def check_download(is_gguf: bool, size: int, sha256: str | None, remote: RemoteFile) -> None:
    if not is_gguf:
        raise LlamactlError("downloaded file is not a GGUF model")
    if remote.size is not None and size != remote.size:
        raise LlamactlError(f"downloaded {size} bytes, expected {remote.size}")
    if remote.sha256 is not None and sha256 != remote.sha256:
        raise LlamactlError("downloaded file does not match the published SHA-256")


# pi's thinking levels, sent per request as chat template kwargs. Qwen3.8's
# template takes reasoning_effort low|medium|xhigh; Qwen3.6's ignores it and
# reads only enable_thinking ("off" turns thinking off on both).
PI_THINKING = {
    "reasoning": True,
    "thinkingLevelMap": {
        "minimal": "low", "low": "low", "medium": "medium",
        "high": "xhigh", "xhigh": "xhigh", "max": None,
    },
    "compat": {
        "thinkingFormat": "chat-template",
        "chatTemplateKwargs": {
            "enable_thinking": {"$var": "thinking.enabled"},
            "reasoning_effort": {"$var": "thinking.effort", "omitWhenOff": True},
        },
    },
}  # fmt: skip


def merge_pi_models(existing: dict, ctx: int | None) -> dict:
    """Set our provider in pi's models.json, leaving other providers alone."""
    model: dict = {"id": MODEL_ID, "name": "local", **PI_THINKING}
    if ctx is not None:
        model["contextWindow"] = ctx
    provider = {
        "baseUrl": f"{BASE_URL}/v1",
        "api": "openai-completions",
        "apiKey": "none",
        "models": [model],
    }
    return {**existing, "providers": {**existing.get("providers", {}), "llama-cpp": provider}}


def tool_check_request() -> dict:
    """A small request that a working setup answers with one specific tool call."""
    path = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}
    return {
        "model": MODEL_ID,
        "max_tokens": 200,
        "temperature": 0,
        "chat_template_kwargs": {"enable_thinking": False},
        "messages": [{"role": "user", "content": "Read the file flake.nix"}],
        "tools": [
            {
                "type": "function",
                "function": {"name": "read", "description": "Read a file", "parameters": path},
            }
        ],
    }


def verify_tool_reply(reply: dict) -> None:
    try:
        call = reply["choices"][0]["message"]["tool_calls"][0]["function"]
        ok = call["name"] == "read" and json.loads(call["arguments"])["path"] == "flake.nix"
    except (KeyError, IndexError, TypeError, ValueError):
        ok = False
    if not ok:
        raise LlamactlError(
            f"the model did not return a usable tool call: {json.dumps(reply)[:500]}"
        )


def parse_launchd_pid(output: str) -> int | None:
    match = re.search(r'"PID" = (\d+);', output)
    return int(match[1]) if match else None


def is_running_config(command: str, args: list[str]) -> bool:
    """Whether a process's command line (from ps) was started with these args."""
    return command.strip().endswith(" " + " ".join(args))


def program_of(command: str) -> str:
    """The program in a llama-server command line, which starts with --model."""
    return command.strip().split(" --model ", 1)[0]


def gb(size: int) -> str:
    return f"{size / 1e9:.1f} GB"
