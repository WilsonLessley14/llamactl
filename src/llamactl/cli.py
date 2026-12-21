"""Command line: parse arguments, call the shell, print."""

import argparse
import os
import shlex
import subprocess
import sys
from pathlib import Path

from llamactl import core, shell
from llamactl.core import LlamactlError
from llamactl.shell import Paths


def confirm(question: str) -> bool:
    return input(f"{question} [y/N] ").strip().lower() == "y"


def cmd_models(paths: Paths, _) -> None:
    active = shell.load_profile(paths, shell.active_name(paths)).model
    for name, size in shell.models(paths):
        print(f"{'*' if name == active else ' '} {name}  {core.gb(size)}")


def cmd_pull(paths: Paths, args) -> None:
    print(f"ok: {shell.pull(paths, args.url)}")


def cmd_rm(paths: Paths, args) -> None:
    path = shell.require_model(paths, args.model)
    active = shell.active_name(paths)
    if shell.load_profile(paths, active).model == args.model:
        raise LlamactlError(f"the active profile '{active}' uses this model")
    if confirm(f"Delete {path} ({core.gb(path.stat().st_size)})?"):
        path.unlink()
        print("ok: deleted")


def cmd_profiles(paths: Paths, _) -> None:
    active = shell.active_name(paths)
    for name in shell.profile_names(paths):
        try:
            detail = shell.load_profile(paths, name).model
        except LlamactlError as e:
            detail = f"INVALID: {e}"
        print(f"{'*' if name == active else ' '} {name}  {detail}")


def cmd_new(paths: Paths, args) -> None:
    print(f"ok: {shell.new_profile(paths, args.name, args.source or shell.active_name(paths))}")


def cmd_use(paths: Paths, args) -> None:
    profile = shell.load_profile(paths, args.profile)
    shell.require_model(paths, profile.model)
    shell.set_active(paths, profile.name)
    print(f"ok: active profile is '{profile.name}' ({profile.model}); restart to apply")


def cmd_show(paths: Paths, args) -> None:
    profile = shell.load_profile(paths, args.profile or shell.active_name(paths))
    print(f"# {shell.profile_source(paths, profile.name)}")
    server = core.server_args(profile, str(paths.model(profile.model)), str(shell.DASHBOARD))
    print(shlex.join(["llama-server", *server]))


def cmd_serve(paths: Paths, _) -> None:
    shell.serve(paths)


def cmd_start(paths: Paths, _) -> None:
    if shell.server_pid() is not None:
        raise LlamactlError("already running (use: llamactl restart)")
    profile = shell.load_profile(paths, shell.active_name(paths))
    shell.require_model(paths, profile.model)
    # Keep pi's idea of the context window in step with the server's.
    if "llama-cpp" in shell.read_pi_models(paths).get("providers", {}):
        shell.write_pi_models(paths, profile)
    print(f"starting '{profile.name}' ({profile.model})...")
    shell.start()
    print(f"ok: ready at {core.BASE_URL}")


def cmd_stop(_: Paths, __) -> None:
    if shell.server_pid() is None:
        print("ok: not running")
        return
    shell.stop()
    print("ok: stopped")


def cmd_restart(paths: Paths, args) -> None:
    cmd_stop(paths, args)
    cmd_start(paths, args)


def cmd_status(paths: Paths, _) -> int:
    pid = shell.server_pid()
    profile = shell.load_profile(paths, shell.active_name(paths))
    print(f"profile: {profile.name} ({profile.model})")
    if pid is None:
        print("server:  stopped")
        return 1
    ready = shell.healthy()
    print(f"server:  {'ready' if ready else 'not ready'} (pid {pid})")
    wanted = core.server_args(profile, str(paths.model(profile.model)), str(shell.DASHBOARD))
    if not core.is_running_config(shell.process_command(pid), wanted):
        print("note:    running with different settings; restart to apply the profile")
    return 0 if ready else 1


def cmd_logs(paths: Paths, _) -> None:
    if not paths.log.exists():
        raise LlamactlError("no log yet; the server has not been started")
    os.execv("/usr/bin/tail", ["tail", "-n", "50", "-F", str(paths.log)])


def cmd_mem(_: Paths, __) -> None:
    pid = shell.server_pid()
    if pid is None:
        raise LlamactlError("the server is not running")
    # phys_footprint leaves out memory-mapped files, which is how llama-server
    # loads weights by default, so say so rather than under-report by ~30 GB.
    footprint = subprocess.run(
        ["/usr/bin/footprint", str(pid)], check=False, capture_output=True, text=True
    )
    pressure = subprocess.run(
        ["/usr/bin/memory_pressure"], check=False, capture_output=True, text=True
    )
    lines = [line for line in footprint.stdout.splitlines() if "footprint" in line.lower()]
    print("\n".join(line.strip() for line in lines[:3]) or footprint.stderr.strip())
    print("(excludes model weights when they are memory-mapped, the default)")
    print("\n".join(pressure.stdout.strip().splitlines()[-1:]))


def cmd_monitor(_: Paths, __) -> None:
    subprocess.run(["/usr/bin/open", f"{core.BASE_URL}/monitor.html"], check=True)


def cmd_setup_harness(paths: Paths, _) -> None:
    shell.write_pi_models(paths, shell.load_profile(paths, shell.active_name(paths)))
    print(f"ok: wrote {paths.pi_models}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="llamactl", description="Manage local LLM serving.")
    sub = parser.add_subparsers(required=True, metavar="COMMAND")

    def add(name, run, help):
        command = sub.add_parser(name, help=help, description=help)
        command.set_defaults(run=run)
        return command

    add("models", cmd_models, "list downloaded models (* = used by the active profile)")
    add("pull", cmd_pull, "download a model; resumes and verifies").add_argument("url")
    add("rm", cmd_rm, "delete a downloaded model").add_argument("model")

    add("profiles", cmd_profiles, "list profiles (* = active)")
    new = add("new", cmd_new, "create a profile by copying another")
    new.add_argument("name")
    new.add_argument("--from", dest="source", help="profile to copy (default: the active one)")
    add("use", cmd_use, "make a profile active").add_argument("profile")
    show = add("show", cmd_show, "print the llama-server command a profile produces")
    show.add_argument("profile", nargs="?")

    add("start", cmd_start, "start the server and wait until it is ready")
    add("stop", cmd_stop, "stop the server and wait until it is gone")
    add("restart", cmd_restart, "stop, then start with the active profile")
    add("status", cmd_status, "show the active profile and server state")
    add("logs", cmd_logs, "follow the server log")
    add("mem", cmd_mem, "show the server's memory use")
    add("monitor", cmd_monitor, "open the dashboard")
    add("setup-harness", cmd_setup_harness, "point pi at the local server")
    add("serve", cmd_serve, "run llama-server in place (used by launchd)")
    return parser


def main(argv: list[str] | None = None, paths: Paths | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.run(paths or Paths.for_home(Path.home()), args) or 0
    except LlamactlError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
