"""Benchmark llamactl profiles. See bench/README.md."""

import argparse
import csv
import hashlib
import json
import platform
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from bench import results, tasks
from llamactl import core, shell

CSV = Path(__file__).parent / "results.csv"
# Model-written code runs without network access and cannot write files.
SANDBOX = "(version 1)(allow default)(deny network*)(deny file-write*)"


def ask(task: tasks.Task) -> results.Reply:
    body = json.dumps(results.request_body(task, core.MODEL_ID)).encode()
    request = urllib.request.Request(
        f"{core.BASE_URL}/v1/chat/completions", body, {"Content-Type": "application/json"}
    )
    began = time.monotonic()
    with urllib.request.urlopen(request, timeout=1200) as response:
        return results.read_stream((time.monotonic() - began, line) for line in response)


def judge(task: tasks.Task, reply: results.Reply) -> tuple[bool, str]:
    if reply.finish_reason == "length":
        return False, "hit the token limit"
    try:
        program = task.check(reply.answer)
    except tasks.Rejected as error:
        return False, str(error)
    return run_check(program) if program else (True, "")


def run_check(program: str) -> tuple[bool, str]:
    with tempfile.TemporaryDirectory() as folder:
        try:
            result = subprocess.run(
                ["/usr/bin/sandbox-exec", "-p", SANDBOX, sys.executable, "-I", "-c", program],
                cwd=folder, timeout=20, check=False, capture_output=True, text=True,
            )  # fmt: skip
        except subprocess.TimeoutExpired:
            return False, "code did not finish"
    lines = result.stderr.strip().splitlines()
    return result.returncode == 0, lines[-1][:200] if result.returncode and lines else ""


def output(*command: str) -> str:
    return subprocess.run(command, check=False, capture_output=True, text=True).stdout.strip()


def append(row: dict) -> None:
    new = not CSV.exists()
    with CSV.open("a", newline="") as f:
        writer = csv.DictWriter(f, results.COLUMNS, lineterminator="\n")
        if new:
            writer.writeheader()
        writer.writerow(row)


def restart(paths: shell.Paths, profile: core.Profile) -> None:
    if shell.server_pid() is not None:
        shell.stop()
    shell.set_active(paths, profile.name)
    shell.start()
    # Checks the setup and gets one-off warm-up work out of the way.
    core.verify_tool_reply(shell.chat(core.tool_check_request()))


def run(args: argparse.Namespace) -> None:
    paths = shell.Paths.for_home(Path.home())
    profiles = [shell.load_profile(paths, name) for name in args.profiles]
    for profile in profiles:
        shell.require_model(paths, profile)
    chosen = [t for t in tasks.all_tasks() if not args.tasks or t.name in args.tasks]

    previous, was_running = shell.active_name(paths), shell.server_pid() is not None
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    machine = {
        "run_id": run_id,
        "bench_version": tasks.VERSION,
        "chip": output("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"),
        "macos": platform.mac_ver()[0],
    }
    try:
        # Alternating profiles spreads heat and background work across all of
        # them. Restarting stops n-gram and prompt caches carrying over.
        for round_number in range(1, args.rounds + 1):
            for profile in profiles:
                restart(paths, profile)
                pid = shell.server_pid()
                setup = machine | {
                    "round": round_number,
                    "profile": profile.name,
                    "model": profile.model,
                    "engine": profile.engine,
                    "engine_version": shell.running_version(paths, profile.engine, pid),
                    "flags": results.portable_flags(profile.flags, str(Path.home())),
                    "power": "AC"
                    if "AC Power" in output("/usr/bin/pmset", "-g", "batt")
                    else "battery",
                }
                for task in chosen:
                    if task.rounds is None or round_number <= task.rounds:
                        measure(setup, task, pid)
    finally:
        shell.set_active(paths, previous)
        if shell.server_pid() is not None:
            shell.stop()
        if was_running:
            shell.start()


def measure(setup: dict, task: tasks.Task, pid: int) -> None:
    row = setup | {"task": task.name, "started_at": datetime.now().isoformat(timespec="seconds")}
    try:
        reply = ask(task)
        passed, note = judge(task, reply)
        digest = hashlib.sha256(reply.raw.encode()).hexdigest()[:12]
        row |= results.measurements(reply) | {"output_sha": digest}
    except (OSError, ValueError, KeyError) as error:
        passed, note = False, f"request failed: {error}"[:200]
    row |= {
        "passed": "yes" if passed else "no",
        "note": note,
        "footprint_gb": results.parse_footprint_gb(output("/usr/bin/footprint", str(pid))),
    }
    append(row)
    print(
        f"round {row['round']} {row['profile']:<16} {task.name:<9} "
        f"{row.get('output_tok_s', '-')!s:>6} tok/s {row.get('total_s', '-')!s:>7}s "
        f"{'ok' if passed else 'FAILED: ' + note}",
        flush=True,
    )


def summarize(args: argparse.Namespace) -> None:
    with CSV.open(newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return
    run_id = args.run_id or rows[-1]["run_id"]
    print(f"run {run_id}, median of rounds\n")
    print(results.summary([row for row in rows if row["run_id"] == run_id]))


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m bench", description=__doc__)
    sub = parser.add_subparsers(required=True, metavar="COMMAND")
    command = sub.add_parser("run", help="benchmark profiles and append to results.csv")
    command.add_argument("profiles", nargs="+")
    command.add_argument("--rounds", type=int, default=3)
    command.add_argument("--tasks", nargs="+", choices=[t.name for t in tasks.all_tasks()])
    command.set_defaults(run=run)
    command = sub.add_parser("summary", help="show a run as a table (default: the latest)")
    command.add_argument("run_id", nargs="?")
    command.set_defaults(run=summarize)
    args = parser.parse_args()
    try:
        args.run(args)
    except core.LlamactlError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


raise SystemExit(main())
