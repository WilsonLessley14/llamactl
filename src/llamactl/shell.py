"""All I/O: files, curl, launchd and HTTP. Decisions belong in core."""

import hashlib
import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from llamactl import core
from llamactl.core import LlamactlError, Profile

LABEL = "local.llama-server"
PACKAGE = Path(__file__).parent
DASHBOARD = PACKAGE / "dashboard"
SHIPPED_PROFILES = PACKAGE / "profiles"

MLX_PROJECT = """\
[project]
name = "llamactl-mlx"
version = "0"
requires-python = ">=3.12"
dependencies = ["mlx-lm"]
"""


@dataclass(frozen=True)
class Paths:
    config: Path
    models: Path
    log: Path
    pi_models: Path
    mlx_venv: Path

    @classmethod
    def for_home(cls, home: Path) -> "Paths":
        return cls(
            config=home / ".config/llamactl",
            models=home / "Library/Application Support/llama-cpp/models",
            log=home / "Library/Logs/llamactl/server.log",
            pi_models=home / ".pi/agent/models.json",
            mlx_venv=home / "Library/Application Support/llama-cpp/mlx-venv",
        )

    def model(self, name: str, engine: str = "llama.cpp") -> Path:
        """A .gguf file for llama.cpp, a folder for MLX."""
        core.check_name("model", name)
        return self.models / (name if engine == "mlx" else f"{name}.gguf")

    def profile(self, name: str) -> Path:
        return self.config / "profiles" / f"{core.check_name('profile', name)}.toml"


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    tmp.replace(path)


# --- profiles ---------------------------------------------------------------


def profile_source(paths: Paths, name: str) -> Path:
    """The user's profile, else the one shipped with llamactl."""
    for path in (paths.profile(name), SHIPPED_PROFILES / f"{name}.toml"):
        if path.is_file():
            return path
    raise LlamactlError(f"no profile '{name}' (see: llamactl profiles)")


def load_profile(paths: Paths, name: str) -> Profile:
    return core.parse_profile(name, profile_source(paths, name).read_text())


def profile_names(paths: Paths) -> list[str]:
    folders = (SHIPPED_PROFILES, paths.config / "profiles")
    return sorted({p.stem for folder in folders for p in folder.glob("*.toml")})


def active_name(paths: Paths) -> str:
    try:
        return (paths.config / "active").read_text().strip() or core.DEFAULT_PROFILE
    except FileNotFoundError:
        return core.DEFAULT_PROFILE


def set_active(paths: Paths, name: str) -> None:
    write_atomic(paths.config / "active", name + "\n")


def new_profile(paths: Paths, name: str, source: str) -> Path:
    target = paths.profile(name)
    if target.exists():
        raise LlamactlError(f"profile already exists: {target}")
    write_atomic(target, profile_source(paths, source).read_text())
    return target


# --- models -----------------------------------------------------------------


def models(paths: Paths) -> list[tuple[str, int]]:
    files = [(p.stem, p.stat().st_size) for p in paths.models.glob("*.gguf")]
    folders = [
        (p.parent.name, sum(f.stat().st_size for f in p.parent.glob("*.safetensors")))
        for p in paths.models.glob("*/config.json")
        if p.parent.suffix != ".part"
    ]
    return sorted(files + folders)


def find_model(paths: Paths, name: str) -> Path:
    for engine in core.ENGINES:
        if (path := paths.model(name, engine)).exists():
            return path
    raise LlamactlError(f"no model '{name}' (see: llamactl models)")


def require_model(paths: Paths, profile: Profile) -> Path:
    path = paths.model(profile.model, profile.engine)
    if not path.exists():
        raise LlamactlError(f"model '{profile.model}' is not downloaded (expected {path})")
    return path


def delete_model(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink()


def sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def pull(paths: Paths, source: str) -> Path:
    return pull_repo(paths, source) if core.is_hf_repo(source) else pull_gguf(paths, source)


def pull_repo(paths: Paths, repo: str) -> Path:
    """Download an MLX model, which is a whole Hugging Face repo."""
    target = paths.model(repo.split("/")[1], "mlx")
    if target.exists():
        raise LlamactlError(f"already downloaded: {target}")
    part = target.with_name(target.name + ".part")
    result = subprocess.run(
        [mlx_program(paths, "hf"), "download", repo, "--local-dir", str(part)],
        check=False,
    )
    if result.returncode != 0:
        raise LlamactlError("download failed; run the same command again to resume")
    if not (part / "config.json").is_file() or not any(part.glob("*.safetensors")):
        raise LlamactlError(f"{repo} is not an MLX model; the files are in {part}")
    part.rename(target)
    return target


def pull_gguf(paths: Paths, url: str) -> Path:
    """Download to NAME.gguf.part, verify, then move into place."""
    target = paths.model(core.model_name_from_url(url))
    if target.exists():
        raise LlamactlError(f"already downloaded: {target}")
    paths.models.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    have = part.stat().st_size if part.exists() else 0

    # Not following redirects: the Hugging Face checksum is on the redirect.
    head = subprocess.run(
        ["curl", "--fail", "--silent", "--show-error", "--head", url],
        check=False,
        capture_output=True,
        text=True,
    )
    if head.returncode != 0:
        raise LlamactlError(f"cannot reach {url}: {head.stderr.strip()}")
    remote = core.parse_remote_file(head.stdout)

    if remote.size is not None:
        core.check_disk_space(remote.size - have, shutil.disk_usage(paths.models).free)
    if remote.size is None or have != remote.size:
        fetch = subprocess.run(
            ["curl", "--fail", "--location", "--progress-bar",
             "--continue-at", "-", "--output", str(part), url],
            check=False,
        )  # fmt: skip
        if fetch.returncode != 0:
            raise LlamactlError("download failed; run the same command again to resume")

    print("verifying..." if remote.sha256 else "warning: no published checksum to verify against")
    with part.open("rb") as f:
        is_gguf = f.read(4) == b"GGUF"
    digest = sha256(part) if is_gguf and remote.sha256 else None
    try:
        core.check_download(is_gguf, part.stat().st_size, digest, remote)
    except LlamactlError as e:
        part.unlink()  # resuming from bad data can never succeed
        raise LlamactlError(f"{e}; deleted it") from e
    part.rename(target)
    return target


# --- pi ---------------------------------------------------------------------


def read_pi_models(paths: Paths) -> dict:
    try:
        return json.loads(paths.pi_models.read_text())
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError as e:
        raise LlamactlError(f"{paths.pi_models} is not valid JSON: {e}") from e


def write_pi_models(paths: Paths, profile: Profile) -> None:
    # Replaces the file itself, so an old symlink into /nix/store is fine.
    merged = core.merge_pi_models(read_pi_models(paths), core.context_window(profile.flags))
    write_atomic(paths.pi_models, json.dumps(merged, indent=2) + "\n")


# --- MLX runtime ------------------------------------------------------------
# From PyPI through uv: nixpkgs builds MLX without Metal, so without the GPU.


def mlx_program(paths: Paths, name: str) -> str:
    program = paths.mlx_venv / "bin" / name
    if not program.exists():
        raise LlamactlError("MLX is not installed (run: llamactl mlx-update)")
    return str(program)


def mlx_update(paths: Paths) -> str:
    """Install or upgrade MLX. The previous lock is kept as uv.lock.prev."""
    project = paths.config / "mlx"
    project.mkdir(parents=True, exist_ok=True)
    (project / "pyproject.toml").write_text(MLX_PROJECT)
    lock = project / "uv.lock"
    if lock.exists():
        shutil.copy2(lock, project / "uv.lock.prev")
    env = {
        **os.environ,
        "UV_PROJECT_ENVIRONMENT": str(paths.mlx_venv),
        # A Nix Python could be garbage collected from under the environment.
        "UV_PYTHON_PREFERENCE": "only-managed",
    }
    for command in (["lock", "--upgrade"], ["sync", "--frozen"]):
        if subprocess.run(["uv", *command], cwd=project, env=env, check=False).returncode != 0:
            raise LlamactlError(f"uv {command[0]} failed")
    return mlx_version(paths)


def mlx_version(paths: Paths) -> str:
    code = (
        "from importlib.metadata import version as v; print('mlx-lm', v('mlx-lm'), 'mlx', v('mlx'))"
    )
    result = subprocess.run(
        [mlx_program(paths, "python"), "-c", code], check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


# --- server -----------------------------------------------------------------


def server_program(paths: Paths, engine: str) -> str:
    name = core.ENGINES[engine]
    program = mlx_program(paths, name) if engine == "mlx" else shutil.which(name)
    if program is None:
        raise LlamactlError(f"{name} is not on PATH")
    return program


def running_version(paths: Paths, engine: str, pid: int) -> str:
    """Asks the running program itself: PATH may already hold a newer one."""
    if engine == "mlx":
        return mlx_version(paths)
    result = subprocess.run(
        [core.program_of(process_command(pid)), "--version"],
        check=False,
        capture_output=True,
        text=True,
    )
    lines = (result.stdout + result.stderr).splitlines()
    version = next((line for line in lines if line.startswith("version:")), "version: unknown")
    return f"llama.cpp {version.removeprefix('version: ')}"


def expected_args(paths: Paths, profile: Profile) -> list[str]:
    return core.server_args(profile, str(require_model(paths, profile)), str(DASHBOARD))


def serve(paths: Paths) -> None:
    """Become the profile's server. launchd runs this, so output goes to our own log."""
    paths.log.parent.mkdir(parents=True, exist_ok=True)
    if paths.log.exists():
        paths.log.replace(paths.log.with_name("server.prev.log"))
    fd = os.open(paths.log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    os.dup2(fd, 1)
    os.dup2(fd, 2)
    profile = load_profile(paths, active_name(paths))
    program = server_program(paths, profile.engine)
    args = expected_args(paths, profile)
    os.execv(program, [program, *args])


def launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["/bin/launchctl", *args], check=False, capture_output=True, text=True)


def server_pid() -> int | None:
    result = launchctl("list", LABEL)
    if result.returncode != 0:
        raise LlamactlError(f"launchd job {LABEL} is not installed (run darwin-rebuild switch)")
    return core.parse_launchd_pid(result.stdout)


def process_command(pid: int) -> str:
    result = subprocess.run(
        ["/bin/ps", "-ww", "-o", "command=", "-p", str(pid)],
        check=False,
        capture_output=True,
        text=True,
    )
    return result.stdout


def healthy() -> bool:
    try:
        with urllib.request.urlopen(f"{core.BASE_URL}/health", timeout=2) as response:
            return response.status == 200
    except (urllib.error.URLError, OSError):
        return False  # also covers 503 while the model loads


def chat(request: dict, timeout: float = 120) -> dict:
    http = urllib.request.Request(
        f"{core.BASE_URL}/v1/chat/completions",
        json.dumps(request).encode(),
        {"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(http, timeout=timeout) as response:
            return json.load(response)
    except (OSError, ValueError) as e:
        raise LlamactlError(f"request failed: {e}") from e


def start(timeout: float = 300) -> None:
    result = launchctl("kickstart", f"gui/{os.getuid()}/{LABEL}")
    if result.returncode != 0:
        raise LlamactlError(f"launchd could not start the server: {result.stderr.strip()}")
    began, seen = time.monotonic(), False
    while (elapsed := time.monotonic() - began) < timeout:
        running = server_pid() is not None
        if running and healthy():
            return
        # launchd may hold back a restart for ~10 s, so allow for a late start.
        if not running and (seen or elapsed > 20):
            raise LlamactlError("the server exited while starting (see: llamactl logs)")
        seen = seen or running
        time.sleep(0.5)
    raise LlamactlError(f"not ready after {timeout:.0f}s (see: llamactl logs)")


def stop(timeout: float = 30) -> None:
    launchctl("kill", "SIGTERM", f"gui/{os.getuid()}/{LABEL}")
    deadline = time.monotonic() + timeout
    while server_pid() is not None:
        if time.monotonic() > deadline:
            raise LlamactlError(f"the server did not stop within {timeout:.0f}s")
        time.sleep(0.2)
